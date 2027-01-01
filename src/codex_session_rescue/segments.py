"""Join by history_base, index decoded byte boundaries and replay the linked prefixes."""

from __future__ import annotations

import io
import json
import re
import shutil
import uuid
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import zstandard as zstd

from . import media
from .discovery import VERSIONS, key_for
from .storage import ID, Json, Refusal, checksum, digest, need, pack, parse, reserve, safe

type Paths = dict[str, Path]
type Event = tuple[str, str | None, str | None, str | None, str | None]

# Keep the writer's vocabulary closed. An in-memory estimate can also use
# structurally compatible 0.x paginated histories and verified metadata.
WRITE_RECORDS = frozenset(
    {
        "session_meta",
        "response_item",
        "event_msg",
        "turn_context",
        "compacted",
        "world_state",
        "token_usage_record",
    }
)
READ_VERSION = re.compile(r"0\.[0-9]+\.[0-9]+(?:-alpha(?:\.[0-9]+)+)?")


def _frames(stream: BinaryIO) -> Iterator[bytes]:
    """Decode complete frames even when a record straddles a frame boundary."""
    obj = zstd.ZstdDecompressor().decompressobj()
    while chunk := stream.read(8192):
        while chunk:
            if obj.eof:
                obj = zstd.ZstdDecompressor().decompressobj()
            yield obj.decompress(chunk)
            chunk = obj.unused_data if obj.eof else b""
    need(obj.eof, "Incomplete Zstandard frame.")


def _decoded_lines(stream: BinaryIO) -> Iterator[bytes]:
    pending = bytearray()
    for block in _frames(stream):
        start = 0
        while (end := block.find(b"\n", start)) >= 0:
            pending.extend(block[start : end + 1])
            yield bytes(pending)
            pending.clear()
            start = end + 1
        pending.extend(block[start:])
    if pending:
        yield bytes(pending)


@contextmanager
def _lines(path: Path) -> Iterator[Iterator[bytes]]:
    # The plugin reads compressed files in place. The CLI also passes plain
    # scratch copies here for its independent before/after validation.
    with path.open("rb") as stream:
        yield _decoded_lines(stream) if path.suffix == ".zst" else iter(stream)


def decode(src: Path, tmp: Path) -> Path:
    if not src.name.endswith(".zst"):
        return src
    dest = tmp / uuid.uuid4().hex
    with src.open("rb") as stream, dest.open("xb") as out:
        check_at = 0
        for data in _frames(stream):
            if out.tell() + len(data) >= check_at:
                reserve(tmp, len(data))
                check_at = out.tell() + 64 * 1024**2
            out.write(data)
    return dest


def encode(src: Path, tmp: Path) -> Path:
    dest = tmp / (uuid.uuid4().hex + ".zst")
    with src.open("rb") as stream, dest.open("xb") as out:
        compressor = zstd.ZstdCompressor(level=3, write_checksum=True)
        with compressor.stream_writer(out, size=src.stat().st_size, closefd=False) as writer:
            shutil.copyfileobj(stream, writer, 2**20)
    check = decode(dest, tmp)
    need(checksum(src) == checksum(check), "Compression round-trip mismatch.")
    check.unlink()
    return dest


def unpack(root: Path, names: list[str], tmp: Path) -> Paths:
    return {n: decode(safe(root / n, file=True), tmp) for n in names}


@dataclass
class Layout:
    name: str
    key: str
    start: int
    offsets: list[int] = field(default_factory=lambda: [0])
    events: dict[int, Event] = field(default_factory=dict)
    signatures: list[str] = field(default_factory=list)
    cut: int = 0
    write_blockers: set[str] = field(default_factory=set)
    preview_blocker: str | None = None
    inherited_end: int | None = None
    parent_thread: str | None = None
    extensions: dict[int, tuple[str, str]] = field(default_factory=dict)
    inline_images: dict[int, tuple[tuple[int, str], ...]] = field(default_factory=dict)

    @property
    def size(self) -> int:
        return self.offsets[-1]


def text_id(item: Json) -> str:
    if "content" in item:
        texts = [p["text"] for p in item["content"] if "text" in p]
    else:
        texts = [item["text"]]
    return digest(pack([item.get("phase"), texts]))


def item_digest(item: Json) -> str:
    """Compare complete projection JSON independently of object key order."""
    return digest(
        json.dumps(
            item, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode()
    )


def record(row: Json, lay: Layout, i: int) -> None:
    p = row["payload"]
    kind = row["type"]
    identity: list[object] = [
        kind,
        row.get("timestamp"),
        p.get("type"),
        p.get("id"),
        p.get("turn_id"),
    ]
    if kind == "event_msg":
        item = p.get("item") or {}
        tag = item.get("type")
        info = (
            text_id(item)
            if tag in ("UserMessage", "AgentMessage", "userMessage", "agentMessage")
            else None
        )
        event = (p["type"], p.get("turn_id"), item.get("id"), tag, info)
        lay.events[i] = event
        identity.append(event)
        if tag in ("UserMessage", "userMessage") and p["type"] == "item_completed":
            if refs := media.inline_image_refs(item):
                lay.inline_images[i] = refs
        if tag == "Extension":
            projected = {"image_gen.generation": "imageGeneration", "web.search": "webSearch"}.get(
                item.get("kind", "")
            )
            if projected:
                cached = dict(item, type=projected)
                del cached["kind"]
                lay.extensions[i] = (projected, item_digest(cached))
                identity.append(lay.extensions[i])
    if kind == "inter_agent_communication_metadata":
        identity.append(p)
    if kind == "compacted":
        identity.append(p.get("retained_context"))
    for msg, _ in media.history(kind, p):
        identity.extend([msg["type"], msg.get("call_id"), msg.get("id")])
        if msg["type"] == "message":
            identity.extend(
                [
                    msg["role"],
                    msg.get("phase"),
                    [z for z in msg["content"] if z.get("type") not in media.INLINE],
                ]
            )
    lay.signatures.append(digest(pack(identity)))


def _inherited_parent(header: Json, thread: str) -> str | None:
    """Recognize a self-contained child with an embedded snapshot of its parent."""
    parent = header.get("parent_thread_id")
    start = header.get("subagent_history_start_ordinal")
    if (
        isinstance(parent, str)
        and re.fullmatch(ID, parent)
        and parent != thread
        and header.get("id") == thread
        and header.get("session_id") == header.get("forked_from_id") == parent
        and header.get("history_mode") == "paginated"
        and not header.get("forked_from")
        and header.get("history_base") is None
        and type(start) is int
        and start >= 2
    ):
        return parent
    return None


def _embedded_parent(kind: str, payload: Json, parent: str) -> None:
    need(
        kind == "session_meta"
        and payload.get("id") == parent
        and payload.get("session_id") == parent
        and payload.get("history_mode") == "paginated"
        and payload.get("history_base") is None
        and not payload.get("forked_from_id")
        and not payload.get("forked_from")
        and not payload.get("parent_thread_id")
        and payload.get("subagent_history_start_ordinal") is None,
        "Invalid embedded parent header.",
    )


def external_header(path: Path, keys: set[str]) -> tuple[Json, str, bool]:
    """Read only bounded metadata, including the copied header of a related subagent."""

    def record_header(stream: BinaryIO) -> tuple[Json, str]:
        line = stream.readline(4 * 1024 * 1024)
        if not line.endswith(b"\n"):
            raise ValueError
        row = parse(line)
        if row["type"] != "session_meta" or not isinstance(row["payload"], dict):
            raise ValueError
        return row["payload"], digest(line)

    try:
        with path.open("rb", buffering=0) as raw:
            reader = (
                zstd.ZstdDecompressor().stream_reader(raw, read_across_frames=True, read_size=8192)
                if path.suffix.lower() == ".zst"
                else raw
            )
            with io.BufferedReader(reader) as stream:
                head, signature = record_header(stream)
                parent = _inherited_parent(head, head["id"])
                if parent is not None and parent in keys:
                    copied, extra = record_header(stream)
                    _embedded_parent("session_meta", copied, parent)
                    need(
                        head.get("cli_version") in VERSIONS
                        and copied.get("cli_version") in VERSIONS,
                        "Unverified copied history.",
                    )
                    return head, signature + extra, True
                return head, signature, False
    except (ValueError, TypeError, KeyError, Refusal, OSError, RecursionError, zstd.ZstdError):
        raise Refusal(
            "Cannot verify an external rollout header. Keep the store unchanged."
        ) from None


def _read_header(lay: Layout, header: Json) -> None:
    version = header.get("cli_version")
    if not isinstance(version, str) or not READ_VERSION.fullmatch(version):
        lay.preview_blocker = "client_version"
    if not isinstance(version, str) or version not in VERSIONS:
        lay.write_blockers.add("client_version")
    if header.get("history_mode") != "paginated" or not header.get("session_id"):
        lay.preview_blocker = "storage_mode"
    if header.get("forked_from_id") or header.get("forked_from"):
        if lay.inherited_end is None:
            lay.preview_blocker = "fork_layout"
    elif header.get("parent_thread_id") or header.get("subagent_history_start_ordinal") is not None:
        lay.preview_blocker = "fork_layout"


def _known_record(kind: str, payload: Json) -> bool:
    return kind in WRITE_RECORDS or (
        kind == "inter_agent_communication_metadata"
        and isinstance(payload, dict)
        and set(payload) == {"trigger_turn"}
        and type(payload["trigger_turn"]) is bool
    )


def chain(paths: Paths, thread: str, strict: bool) -> list[str]:
    links: dict[str | None, str] = {}
    for name, path in paths.items():
        with _lines(path) as lines:
            head = parse(next(lines, b""))
        p = head["payload"]
        key = key_for(name, thread)
        inherited = len(paths) == 1 and key == thread and _inherited_parent(p, thread) is not None
        need(
            head["type"] == "session_meta"
            and p["id"] == thread
            and (p.get("session_id", thread) in {thread, key} or inherited),
            "Header and segment identities differ.",
        )
        if strict:
            need(
                p.get("history_mode") == "paginated"
                and (p.get("session_id") in {thread, key} or inherited)
                and p.get("cli_version") in VERSIONS,
                "Unsupported client version or storage mode.",
            )
            need(
                inherited
                or not (
                    p.get("forked_from_id")
                    or p.get("forked_from")
                    or p.get("parent_thread_id")
                    or p.get("subagent_history_start_ordinal") is not None
                ),
                "Forked histories cannot be modified.",
            )
        link = p.get("history_base")
        parent = link["thread_id"] if link is not None else None
        need(parent not in links, "Multiple children or multiple roots. Cannot choose a branch.")
        links[parent] = name
    ordered = []
    k = None
    while k in links:
        name = links.pop(k)
        ordered.append(name)
        k = key_for(name, thread)
    need(
        not links and ordered and key_for(ordered[0], thread) == thread,
        "Missing root or broken segment chain.",
    )
    return ordered


def read(
    paths: Paths, thread: str, *, strict: bool = True, cleaned: media.Policy | None = None
) -> list[Layout]:
    layouts: list[Layout] = []
    for name in chain(paths, thread, strict):
        lay = Layout(name, key_for(name, thread), 0)
        parent_id = None
        with _lines(paths[name]) as stream:
            for i, line in enumerate(stream):
                need(line.endswith(b"\n"), f"Unfinished record at local line {i + 1}.")
                obj = parse(line)
                kind = obj["type"]
                payload = obj["payload"]
                if i == 0:
                    if len(paths) == 1 and lay.key == thread:
                        parent_id = _inherited_parent(payload, thread)
                    if parent_id is not None:
                        lay.parent_thread = parent_id
                        lay.inherited_end = payload["subagent_history_start_ordinal"]
                    _read_header(lay, payload)
                if i == 1 and parent_id is not None:
                    # The parent is data inside this same file. Never open a
                    # different thread or follow a pointer to a parent rollout.
                    _embedded_parent(kind, payload, parent_id)
                    _read_header(lay, payload)
                else:
                    need((i == 0) == (kind == "session_meta"), "Unexpected header location.")
                if strict and kind == "session_meta":
                    need(
                        not lay.write_blockers and not lay.preview_blocker,
                        "Unsupported client version or storage mode.",
                    )
                if not _known_record(kind, payload):
                    need(not strict, "Unknown top-level rollout record.")
                    lay.preview_blocker = "record_type"
                if i == 0 and layouts:
                    base = obj["payload"]["history_base"]
                    parent = layouts[-1]
                    lay.start = base["end_ordinal_exclusive"]
                    cut = lay.start - parent.start
                    need(
                        type(lay.start) is int
                        and 0 < cut < len(parent.offsets)
                        and parent.offsets[cut] == base["end_byte_offset"],
                        "Parent ordinal and decoded byte offset disagree.",
                    )
                    parent.cut = cut
                elif i == 0:
                    need(obj["payload"].get("history_base") is None, "Invalid root reference.")
                if cleaned:
                    probe: media.Counts = Counter()
                    media.strip_record(kind, obj["payload"], cleaned, probe)
                    need(not probe, "Eligible media remains after transformation.")
                record(obj, lay, i)
                lay.offsets.append(lay.offsets[-1] + len(line))
        if lay.inherited_end is not None:
            boundary = lay.events.get(lay.inherited_end)
            need(
                boundary and boundary[0] == "thread_settings_applied",
                "Invalid inherited history boundary.",
            )
        lay.cut = len(lay.signatures)
        layouts.append(lay)
    return layouts


def same_history(left: list[Layout], right: list[Layout]) -> None:
    need(
        len(left) == len(right)
        and all(
            (a.key, a.start, a.cut, a.parent_thread, a.inherited_end, a.signatures)
            == (b.key, b.start, b.cut, b.parent_thread, b.inherited_end, b.signatures)
            for a, b in zip(left, right, strict=True)
        ),
        "Changed message text, retained context, identity or ordering.",
    )


def analyze(paths: Paths, layouts: list[Layout], *, preview: media.Policy | None = None) -> Json:
    """Replay a linked history and optionally simulate media removal on parsed rows."""
    changes: media.Counts = Counter()
    after: media.Counts = Counter()
    record_delta = 0
    physical: media.Counts = Counter()
    active: media.Counts = Counter()
    rows = []
    linked_bytes = 0
    resets = 0
    messages = 0
    for lay in layouts:
        rows.append(
            {
                "ordinal_start": lay.start,
                "records": len(lay.signatures),
                "linked_records": lay.cut,
                "decoded_bytes": lay.size,
                "compressed": lay.name.endswith(".zst"),
            }
        )
        linked_bytes += lay.offsets[lay.cut]
        messages += sum(i < lay.cut and e[4] is not None for i, e in lay.events.items())
        with _lines(paths[lay.name]) as stream:
            for i, line in enumerate(stream):
                row = parse(line)
                kind, p = row["type"], row["payload"]
                if i < lay.cut and kind == "compacted":
                    resets += 1
                    active.clear()
                    after.clear()
                for item, meta in media.history(kind, p):
                    metrics = media.inventory(item, meta)
                    physical.update(metrics)
                    if i < lay.cut:
                        active.update(metrics)
                if preview is not None:
                    count = changes.total()
                    media.strip_record(kind, p, preview, changes)
                    if changes.total() != count:
                        record_delta += len(line) - len(pack(row)) - 1
                    if i < lay.cut:
                        for item, meta in media.history(kind, p):
                            after.update(media.inventory(item, meta))
    result: Json = {
        "segments": rows,
        "decoded_bytes": sum(a.size for a in layouts),
        "linked_bytes": linked_bytes,
        "linked_message_events": messages,
        "compaction_resets": resets,
        "stored_items": dict(physical),
        "active_estimate": dict(active),
    }
    if preview is not None:
        result.update(
            changes=dict(changes), active_after=dict(after), decoded_record_savings=record_delta
        )
    return result


def rewrite(
    paths: Paths, old: list[Layout], tmp: Path, thread: str, policy: media.Policy | None
) -> tuple[Paths, list[Layout], media.Counts]:
    """With no policy, repair only child pointers after prefix restoration."""
    result = {}
    counts: media.Counts = Counter()
    previous: list[int] = []
    previous_cut = 0
    for lay in old:
        path = tmp / uuid.uuid4().hex
        offsets = [0]
        with paths[lay.name].open("rb") as inp, path.open("xb") as out:
            for i, data in enumerate(inp):
                if policy or i == 0:
                    row = parse(data)
                    p = row["payload"]
                    changed = False
                    if i == 0 and previous:
                        base = p["history_base"]
                        end = previous[previous_cut]
                        changed = base["end_byte_offset"] != end
                        base["end_byte_offset"] = end
                    if policy:
                        before = counts.total()
                        media.strip_record(row["type"], p, policy, counts)
                        changed |= counts.total() != before
                    if changed:
                        data = pack(row) + b"\n"
                out.write(data)
                offsets.append(out.tell())
        previous = offsets
        previous_cut = lay.cut
        result[lay.name] = path
    layouts = read(result, thread, cleaned=policy)
    same_history(old, layouts)
    return result, layouts, counts
