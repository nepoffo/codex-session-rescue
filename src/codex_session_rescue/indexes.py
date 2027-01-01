"""Validate projection identities and build reversible, per-row SQLite patches."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

from .discovery import HISTORY, ROLLOUT, STATE, VERSIONS, external_rollouts
from .media import Counts, Policy, inline_image_refs, strip_view
from .segments import Layout, external_header, item_digest, same_history, text_id
from .storage import ID, Json, Refusal, copy_file, digest, need, pack, parse, safe

type Changes = list[list[Any]]
type Restore = dict[tuple[str, str, str], tuple[str, str]]

TABLES = {
    "thread_turns": ("turn_id", ("rollout_byte_offset", "rollout_end_byte_offset")),
    "thread_items": ("item_id", ("item_json",)),
    "thread_history_projection_state": (
        "",
        ("next_rollout_byte_offset", "items_revision_byte_offset"),
    ),
}
PROJECTION = "thread_history_projection_state"


def connect(path: Path) -> sqlite3.Connection:
    safe(path, file=True)
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=1)
    db.execute("PRAGMA temp_store=MEMORY")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=FULL")
    return db


def check(db: sqlite3.Connection) -> None:
    need(
        db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "Database integrity check failed."
    )


def clone(raw: Path, tmp: Path, name: str) -> Path:
    # SQLite may modify a file on open. Rebuild SHM only in a disposable copy.
    for suffix in ("", "-wal", "-journal"):
        file = raw / (name + suffix)
        if file.exists():
            copy_file(file, tmp / file.name)
    path = tmp / name
    wal = tmp / (name + "-wal")
    wal_size = wal.stat().st_size if wal.exists() else 0
    with closing(connect(path)) as db:
        check(db)
        if wal_size:
            page = db.execute("PRAGMA page_size").fetchone()[0]
            busy, frames, done = db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            need(
                not busy
                and frames == done
                and frames >= 0
                and 32 + frames * (page + 24) == wal_size,
                "Partial, stale or unreadable WAL. Close the client cleanly first.",
            )
        need(
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0,
            "Cannot checkpoint the database copy.",
        )
    return path


def _registered_paths(home: Path, layout: Layout) -> set[Path]:
    # Codex may register the logical .jsonl path after compressing the file.
    # Discovery independently rejects duplicate physical copies for one key.
    path = home / layout.name
    if path.suffix == ".zst":
        plain = path.with_suffix("")
        need(not safe(plain).exists(), "Ambiguous compressed and plain rollout.")
        return {path, plain}
    return {path, path.with_suffix(".jsonl.zst")}


DEPENDENCY = "Another history depends on this session. Keep the parent and its forks unchanged."
UNKNOWN = "Cannot verify external history dependencies. Keep all session files and backups."


def _reference(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(ID, value):
        raise Refusal(UNKNOWN)
    return value


def _restores_boundary(header: Json, targets: dict[str, Layout]) -> bool:
    """Recovery alone may put back the exact decoded boundary used by an ordinary fork."""
    base = header.get("history_base")
    if not isinstance(base, dict) or base.get("thread_id") not in targets:
        return False
    layout = targets[base["thread_id"]]
    end = base.get("end_ordinal_exclusive")
    offset = base.get("end_byte_offset")
    fork_end = header.get("forked_from_ordinal_exclusive", end)
    return (
        set(base) == {"thread_id", "end_ordinal_exclusive", "end_byte_offset"}
        and header.get("session_id") == header["id"]
        and header.get("forked_from_id") in (next(iter(targets)), layout.key)
        and header.get("history_mode") == "paginated"
        and header.get("cli_version") in VERSIONS
        and all(
            header.get(k) is None
            for k in ("parent_thread_id", "forked_from", "subagent_history_start_ordinal")
        )
        and type(end) is int
        and type(fork_end) is int
        and fork_end == end
        and type(offset) is int
        and 0 < end - layout.start < len(layout.offsets)
        and layout.offsets[end - layout.start] == offset
    )


def dependency_digest(
    home: Path,
    layouts: list[Layout],
    db: sqlite3.Connection | None = None,
    *,
    recover: bool = False,
) -> str:
    """Check all other heads against the cloned state, then pin them for publication."""
    targets = {layout.key: layout for layout in layouts}
    keys = set(targets)
    selected = {layout.name for layout in layouts}
    signatures = []
    seen: dict[Path, str] = {}
    verified: dict[str, str] = {}
    for path in external_rollouts(home, selected):
        head, signature, copied = external_header(path, keys)
        signatures.append((path.relative_to(home).as_posix(), signature))
        if db is None:  # Only comparing against the already verified digest.
            continue
        child = _reference(head["id"])
        if child is None or child in keys:
            raise Refusal(UNKNOWN)
        match = ROLLOUT.fullmatch(path.name)
        need(not match or (match[1] == child and match[2] not in keys), UNKNOWN)
        logical = path.with_suffix("") if path.suffix.lower() == ".zst" else path
        need(logical not in seen, UNKNOWN)
        seen[logical] = child
        base = head.get("history_base")
        if base is not None:
            need(isinstance(base, dict) and base.get("thread_id") is not None, UNKNOWN)
        refs = {
            _reference(head.get(k))
            for k in ("forked_from_id", "forked_from", "parent_thread_id", "session_id")
        }
        if base is not None:
            refs.add(_reference(base["thread_id"]))
        if not keys.intersection(refs):
            continue
        if copied:
            parent = head["parent_thread_id"]
            need(parent == layouts[0].key and match and not match[2], UNKNOWN)
            need(
                db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='thread_spawn_edges'"
                ).fetchone(),
                UNKNOWN,
            )
            child_state = db.execute(
                "SELECT rollout_path,history_mode,cli_version FROM threads WHERE id=?", (child,)
            ).fetchone()
            need(
                child_state
                and child_state[1] == "paginated"
                and child_state[2] in VERSIONS
                and Path(child_state[0].removeprefix("\\\\?\\")) in (path, logical),
                UNKNOWN,
            )
            edges = db.execute(
                "SELECT parent_thread_id FROM thread_spawn_edges WHERE child_thread_id=?", (child,)
            ).fetchall()
            need(edges == [(parent,)], UNKNOWN)
        else:
            need(recover and _restores_boundary(head, targets), DEPENDENCY)
        verified[child] = head["forked_from_id"]
    if db is not None:
        for other, rollout in db.execute(
            "SELECT id,rollout_path FROM threads WHERE id<>?", (layouts[0].key,)
        ):
            if rollout:
                registered = Path(rollout.removeprefix("\\\\?\\"))
                if registered.suffix.lower() == ".zst":
                    registered = registered.with_suffix("")
                need(seen.get(registered) == other, UNKNOWN)
        fields = {row[1] for row in db.execute("PRAGMA table_info(threads)")}
        for field in ("forked_from_id", "attached_thread_parent_id"):
            if field not in fields:
                continue
            for child, source in db.execute(
                f"SELECT id,{field} FROM threads WHERE {field} IS NOT NULL"
            ):
                _reference(source)
                need(
                    (source not in keys or verified.get(child) == source)
                    and (
                        child not in keys
                        or (
                            field == "forked_from_id"
                            and child == layouts[0].key
                            and source == layouts[0].parent_thread
                        )
                    ),
                    DEPENDENCY,
                )
    return digest(pack(signatures))


def validate_state(db: sqlite3.Connection, home: Path, layouts: list[Layout]) -> None:
    thread = layouts[0].key
    parent = layouts[0].parent_thread
    state = db.execute(
        "SELECT rollout_path,history_mode,archived,cli_version FROM threads WHERE id=?", (thread,)
    ).fetchall()
    need(
        len(state) == 1 and state[0][1:3] == ("paginated", 0) and state[0][3] in VERSIONS,
        "Session is absent, archived, or has an unsupported mode or version.",
    )
    path = Path(state[0][0].removeprefix("\\\\?\\"))
    active = home / layouts[-1].name
    need(
        path == active or (active.suffix == ".zst" and path == active.with_suffix("")),
        "Active segment does not match the state index.",
    )
    keys = {lay.key for lay in layouts}
    targets = {p for lay in layouts for p in _registered_paths(home, lay)}
    for other, rollout in db.execute("SELECT id,rollout_path FROM threads WHERE id<>?", (thread,)):
        need(
            other not in keys
            and (not rollout or Path(rollout.removeprefix("\\\\?\\")) not in targets),
            "Another thread owns a selected segment.",
        )
    if parent:
        need(
            len(layouts) == 1 and parent not in keys and layouts[0].inherited_end is not None,
            "Child layout is not self-contained.",
        )
        need(
            db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='thread_spawn_edges'"
            ).fetchone(),
            "Missing child relationship index.",
        )
        edges = db.execute(
            "SELECT parent_thread_id FROM thread_spawn_edges WHERE child_thread_id=?", (thread,)
        ).fetchall()
        need(
            edges == [(parent,)]
            and db.execute("SELECT count(*) FROM threads WHERE id=?", (parent,)).fetchone() == (1,),
            "Child relationship does not match the copied parent header.",
        )


def inspect(
    home: Path, raw: Path, tmp: Path, layouts: list[Layout], *, recover: bool = False
) -> tuple[Path, str]:
    with closing(connect(clone(raw, tmp, STATE))) as db:
        validate_state(db, home, layouts)
        dependencies = dependency_digest(home, layouts, db, recover=recover)
    return clone(raw, tmp, HISTORY), dependencies


DELETE_TRIGGER = """CREATE TRIGGER thread_realtime_items_projection_cleanup
AFTER DELETE ON thread_history_projection_state BEGIN DELETE FROM thread_realtime_items
WHERE thread_id = OLD.thread_id; END"""


def schema(db: sqlite3.Connection) -> None:
    for (sql,) in db.execute("SELECT sql FROM sqlite_master WHERE type='trigger'"):
        need(
            " ".join(sql.split()) == " ".join(DELETE_TRIGGER.split()),
            "Unexpected trigger in the projection database.",
        )
    for table, (field, cols) in TABLES.items():
        info = db.execute(f"PRAGMA table_xinfo({table})").fetchall()
        primary = {row[1]: row[5] for row in info if row[5]}
        expected = {"thread_id": 1}
        if field:
            expected[field] = 2
        if table == "thread_items" and "turn_id" in primary:
            expected = {"thread_id": 1, "turn_id": 2, "item_id": 3}
        need(
            primary == expected
            and set(cols) <= {row[1] for row in info}
            and not any(
                row[6] or ("offset" in row[1].lower() and row[1] not in cols) for row in info
            ),
            "Unsupported projection schema.",
        )
        sql = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        need(
            sql and "COLLATE" not in sql[0].upper() and "VIRTUAL TABLE" not in sql[0].upper(),
            "Unexpected collation or projection table.",
        )


def rows(db: sqlite3.Connection, key: str, table: str, fields: str) -> list[tuple[Any, ...]]:
    order = "turn_id,item_id" if table == "thread_items" else TABLES[table][0] or "thread_id"
    return db.execute(
        f"SELECT {fields} FROM {table} WHERE thread_id=? ORDER BY {order}", (key,)
    ).fetchall()


def identify(
    db: sqlite3.Connection, layouts: list[Layout], *, compare_images: bool = False
) -> None:
    schema(db)
    for lay in layouts:
        key, start = lay.key, lay.start
        pro = rows(
            db,
            key,
            PROJECTION,
            "next_rollout_byte_offset,next_rollout_ordinal,items_revision_byte_offset",
        )
        turns = rows(
            db,
            key,
            "thread_turns",
            "turn_id,rollout_ordinal,rollout_byte_offset,rollout_end_ordinal,rollout_end_byte_offset",
        )
        items = rows(db, key, "thread_items", "turn_id,item_id,rollout_ordinal,item_type,item_json")
        need(len(pro) == 1, "Missing or duplicate projection row.")
        off, ordinal, rev = pro[0]
        need(
            type(ordinal) is int
            and 0 <= ordinal - start < len(lay.offsets)
            and lay.offsets[ordinal - start] == off
            and (rev is None or rev in lay.offsets),
            "Projection position does not match the decoded segment.",
        )
        if lay.inherited_end is not None:
            need(
                ordinal >= lay.inherited_end
                and all(lo >= lay.inherited_end for _, lo, *_ in turns)
                and all(n >= lay.inherited_end for _, _, n, *_ in items),
                "Child projection unexpectedly indexes inherited parent records.",
            )
        for tid, lo, byte, hi, end in turns:
            pos = lo - start
            need(
                pos in lay.events
                and lay.events[pos][:2] == ("task_started", tid)
                and lay.offsets[pos] == byte
                and (hi is None) == (end is None),
                "Invalid turn start.",
            )
            if hi is not None:
                need(
                    lo <= hi < start + len(lay.signatures) and lay.offsets[hi - start + 1] == end,
                    "Invalid turn end.",
                )
        for tid, item_id, n, kind, body in items:
            event = lay.events.get(n - start)
            if not event or event[:3] != ("item_completed", tid, item_id):
                raise Refusal("Item and rollout position differ.")
            obj = parse(body)
            if event[3] == "Extension":
                need(
                    lay.extensions.get(n - start) == (kind, item_digest(obj)),
                    "Extension data or projected item type mismatch.",
                )
                continue
            need(
                obj["id"] == item_id
                and obj["type"] == kind
                and event[3]
                and event[3].casefold() == kind.casefold(),
                "Item identity or type mismatch.",
            )
            if kind in ("agentMessage", "userMessage", "UserMessage", "AgentMessage"):
                need(event[4] == text_id(obj), "Message text differs from the projection.")
            if compare_images and kind in ("userMessage", "UserMessage"):
                need(
                    lay.inline_images.get(n - start, ()) == inline_image_refs(obj),
                    "Inline images differ from the projection.",
                )


def patches(
    db: sqlite3.Connection,
    before: list[Layout],
    after: list[Layout],
    policy: Policy | None,
    restore: Restore,
    counts: Counts,
) -> Changes:
    # Inline image matching gates removal only. Rollback still requires the
    # exact saved prefixes and item JSON in the restoration plan.
    identify(db, before, compare_images=policy == Policy.USER)
    same_history(before, after)
    changes: Changes = []
    required = set(restore)
    for a, b in zip(before, after, strict=True):
        offsets = dict(zip(a.offsets, b.offsets, strict=True))
        for table, (field, cols) in TABLES.items():
            fields = "turn_id,item_id" if table == "thread_items" else field or "NULL"
            for record in rows(db, a.key, table, ",".join([fields, *cols])):
                k, *prior = record
                revised: list[Any]
                if table == "thread_items":
                    k = [k, prior.pop(0)]
                    if policy is not None:
                        obj = parse(prior[0])
                        removed: Counts = Counter()
                        strip_view(obj, policy, removed)
                        if not removed:
                            continue
                        counts["index_attachment_refs"] += removed.total()
                        revised = [pack(obj).decode()]
                    else:
                        pair = (a.key, *k)
                        if pair not in restore:
                            continue
                        required.remove(pair)
                        expected, original = restore[pair]
                        need(
                            pack(parse(expected)) == pack(parse(prior[0])),
                            "Cached attachment changed since cleanup.",
                        )
                        revised = [original]
                else:
                    revised = [offsets[x] if x is not None else None for x in prior]
                if prior != revised:
                    changes.append([a.key, table, k, prior, revised])
    need(not required, "An item needed for rollback is missing.")
    return changes


def apply_rows(
    db: sqlite3.Connection,
    changes: Changes,
    layouts: list[Layout],
    *,
    reverse: bool = False,
    verify_only: bool = False,
) -> None:
    schema(db)
    allowed = {lay.key for lay in layouts}
    for key, table, ref, before, after in changes:
        need(key in allowed and table in TABLES, "Patch outside the target projection.")
        field, cols = TABLES[table]
        need(len(cols) == len(before) == len(after), "Invalid row patch.")
        if table == "thread_items":
            need(
                isinstance(ref, list) and len(ref) == 2 and all(isinstance(v, str) for v in ref),
                "Invalid item locator.",
            )
            where = "thread_id=? AND turn_id=? AND item_id=?"
            params = (key, *ref)
        else:
            where = "thread_id=?" + (f" AND {field}=?" if field else "")
            params = (key, ref) if field else (key,)
        prior, desired = (after, before) if reverse else (before, after)
        got = db.execute(f"SELECT {','.join(cols)} FROM {table} WHERE {where}", params).fetchall()
        need(len(got) == 1, "Expected a single projection row.")
        if (reverse or verify_only) and list(got[0]) == desired:
            continue
        need(not verify_only and list(got[0]) == prior, "Projection changed since planning.")
        count = db.total_changes
        result = db.execute(
            f"UPDATE {table} SET {','.join(f + '=?' for f in cols)} WHERE {where}",
            (*desired, *params),
        )
        need(
            result.rowcount == 1 and db.total_changes == count + 1,
            "Unexpected projection side effects.",
        )
    identify(db, layouts)


def rehearse(path: Path, changes: Changes, layouts: list[Layout], reverse: bool = False) -> None:
    with closing(connect(path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            apply_rows(db, changes, layouts, reverse=reverse)
        check(db)
        apply_rows(db, changes, layouts, reverse=reverse, verify_only=True)
