"""Filename-only inventory and narrowly scoped file selection."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

from .storage import ID, Json, Refusal, need, safe, stamp

HISTORY = "thread_history_1.sqlite"
STATE = "state_5.sqlite"
DBS = (STATE, HISTORY, "turn_metadata_1.sqlite")
SUFFIXES = ("", "-wal", "-shm", "-journal")
DATABASE_FILES = {n + s for n in DBS for s in SUFFIXES} | {"session_index.jsonl"}
SEGMENT = re.compile(
    r"sessions/\d{4}/\d\d/\d\d/rollout-\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d-("
    + ID
    + r")(?:_("
    + ID
    + r"))?\.jsonl(?:\.zst)?"
)
# Exact client markers only. Every segment and the state row must match.
VERSIONS = {
    "0.163.0-alpha.10.2",
    "0.163.0-alpha.11.2",
    "0.173.0-alpha.4.1",
    "0.178.0-alpha.5",
    "0.180.0-alpha.5",
    "0.180.0-alpha.5.1",
}


def key_for(name: str, thread: str) -> str:
    match = SEGMENT.fullmatch(name)
    if not match or match[1] != thread:
        raise Refusal("Segment outside the selected session.")
    return match[2] or thread


def segments(files: Json) -> list[str]:
    return sorted(n for n in files if SEGMENT.fullmatch(n))


def _raise(error: OSError) -> None:
    raise error


def inventory(home: Path) -> tuple[dict[str, list[str]], list[str]]:
    sessions = safe(home / "sessions")
    need(sessions.is_dir(), "Missing sessions directory. Pass the parent directory as --home.")
    groups: dict[str, list[str]] = defaultdict(list)
    unknown = []
    for folder, directories, files in sessions.walk(on_error=_raise):
        safe(folder)
        for d in directories:
            safe(folder / d)
        for f in files:
            # No stat or content read for unrelated files. Selected files are
            # validated by stamp() before any use.
            path = folder / f
            if not f.lower().startswith("rollout-"):
                continue
            rel = path.relative_to(home).as_posix()
            match = SEGMENT.fullmatch(rel)
            if match:
                groups[match[1]].append(rel)
            else:
                unknown.append(rel)
    return groups, unknown


def listing(home: Path, ids: bool) -> Json:
    groups, unknown = inventory(home)
    result = []
    for thread, names in sorted(groups.items()):
        result.append(
            {
                "session": thread if ids else thread[:8] + "…" + thread[-4:],
                "segments": len(names),
                "compressed": sum(n.endswith(".zst") for n in names),
                "disk_bytes": sum(stamp(home / n)[0] for n in names),
            }
        )
    return {"sessions": result, "unrecognized_files": len(unknown)}


def discover(home: Path, thread: str, *, files_only: bool = False) -> Json:
    need(re.fullmatch(ID, thread), "Supply the complete lowercase session UUID.")
    groups, unknown = inventory(home)
    names = groups.get(thread, [])
    need(names, "No matching session. Use list --show-ids for local selection.")
    keys = {key_for(n, thread) for n in names}
    need(len(keys) == len(names), "Duplicate segment identity or overlapping compression variants.")
    need(
        not any(key in name.lower() for key in keys for name in unknown),
        "Unrecognized file for this session.",
    )
    need(
        all(
            key_for(n, t) not in keys for t, others in groups.items() if t != thread for n in others
        ),
        "A segment identity is shared with another session.",
    )
    paths = sorted(names)
    if not files_only:
        for path in home.iterdir():
            if (
                re.match(r"^(?:state|thread_history|turn_metadata)(?:_|\.)", path.name, re.I)
                and ".sqlite" in path.name.lower()
            ):
                need(path.name in DATABASE_FILES, "Unsupported database file or version.")
        paths += sorted(n for n in DATABASE_FILES if safe(home / n).exists())
        need({HISTORY, STATE} <= set(paths), "Required paginated indexes are missing.")
        for db in DBS:
            need(
                db in paths or not any(db + s in paths for s in SUFFIXES),
                "Orphaned database sidecar.",
            )
    return {n: stamp(home / n) for n in paths}
