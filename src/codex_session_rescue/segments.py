"""Join by history_base, index decoded byte boundaries and replay the linked prefixes."""

from __future__ import annotations

import shutil
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import zstandard as zstd

from . import media
from .discovery import VERSIONS, key_for
from .storage import Json, checksum, digest, need, pack, parse, reserve, safe

type Paths = dict[str, Path]
type Event = tuple[str, str | None, str | None, str | None, str | None]


def decode(src: Path, tmp: Path) -> Path:
    if not src.name.endswith(".zst"):
        return src
    dest = tmp / uuid.uuid4().hex
    with src.open("rb") as stream, dest.open("xb") as out:
        # A valid LF at the end of a partial frame does not imply a clean EOF.
        obj = zstd.ZstdDecompressor().decompressobj()
        check_at = 0
        while chunk := stream.read(8192):
            while chunk:
                if obj.eof:
                    obj = zstd.ZstdDecompressor().decompressobj()
                data = obj.decompress(chunk)
                if out.tell() + len(data) >= check_at:
                    reserve(tmp, len(data))
                    check_at = out.tell() + 64 * 1024**2
                out.write(data)
                chunk = obj.unused_data if obj.eof else b""
        need(obj.eof, "Incomplete Zstandard frame.")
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

    @property
    def size(self) -> int:
        return self.offsets[-1]


def text_id(item: Json) -> str:
    if "content" in item:
        texts = [p["text"] for p in item["content"] if "text" in p]
    else:
        texts = [item["text"]]
    return digest(pack([item.get("phase"), texts]))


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


def chain(paths: Paths, thread: str, strict: bool) -> list[str]:
    links: dict[str | None, str] = {}
    for name, path in paths.items():
        with path.open("rb") as f:
            head = parse(f.readline())
        p = head["payload"]
        key = key_for(name, thread)
        need(
            head["type"] == "session_meta"
            and p["id"] == thread
            and p.get("session_id", thread) in {thread, key},
            "Header and segment identities differ.",
        )
        if strict:
            need(
                p.get("history_mode") == "paginated"
                and p.get("session_id") in {thread, key}
                and p.get("cli_version") in VERSIONS,
                "Unsupported client version or storage mode.",
            )
            need(
                not p.get("forked_from_id") and not p.get("forked_from"),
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
        with paths[name].open("rb") as stream:
            for i, line in enumerate(stream):
                need(line.endswith(b"\n"), f"Unfinished record at local line {i + 1}.")
                obj = parse(line)
                kind = obj["type"]
                need((i == 0) == (kind == "session_meta"), "Unexpected header location.")
                if strict:
                    need(
                        kind
                        in {
                            "session_meta",
                            "response_item",
                            "event_msg",
                            "turn_context",
                            "compacted",
                            "world_state",
                            "token_usage_record",
                        },
                        "Unknown top-level rollout record.",
                    )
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
                lay.offsets.append(stream.tell())
        lay.cut = len(lay.signatures)
        layouts.append(lay)
    return layouts


def same_history(left: list[Layout], right: list[Layout]) -> None:
    need(
        len(left) == len(right)
        and all(
            (a.key, a.start, a.cut, a.signatures) == (b.key, b.start, b.cut, b.signatures)
            for a, b in zip(left, right, strict=True)
        ),
        "Changed message text, retained context, identity or ordering.",
    )


def analyze(paths: Paths, layouts: list[Layout]) -> Json:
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
        with paths[lay.name].open("rb") as stream:
            for i, line in enumerate(stream):
                row = parse(line)
                kind, p = row["type"], row["payload"]
                if i < lay.cut and kind == "compacted":
                    resets += 1
                    active.clear()
                for item, meta in media.history(kind, p):
                    metrics = media.inventory(item, meta)
                    physical.update(metrics)
                    if i < lay.cut:
                        active.update(metrics)
    return {
        "segments": rows,
        "decoded_bytes": sum(a.size for a in layouts),
        "linked_bytes": linked_bytes,
        "linked_message_events": messages,
        "compaction_resets": resets,
        "stored_items": dict(physical),
        "active_estimate": dict(active),
    }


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
