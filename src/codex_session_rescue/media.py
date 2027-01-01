"""Conservative, typed transformations. Never scan or replace message text."""

from __future__ import annotations

import re
from collections import Counter
from enum import StrEnum

from .storage import Json, Refusal, need, pack

type Counts = Counter[str]


class Policy(StrEnum):
    TOOLS = "tools"
    USER = "include-user"


OUTPUT = {"function_call_output", "custom_tool_call_output"}
INLINE = {"input_audio": "audio", "input_image": "image"}
LOCAL = {"localImage", "local_image", "local_audio", "localAudio", "image", "audio"}
DATA = re.compile(r"data:(image|audio)/[a-zA-Z0-9.+-]+;base64,([a-zA-Z0-9+/]+={0,2})")
PLACEHOLDER = "[media omitted]"


def category(item: Json) -> str:
    if item["type"] in OUTPUT:
        return "tool"
    if item["type"] == "message" and item.get("role") == "user":
        return "user"
    return "other"


def parts(item: Json) -> list[Json]:
    if item["type"] in OUTPUT:
        value = item.get("output")
    elif item["type"] == "message":
        value = item.get("content")
    else:
        return []
    return value if isinstance(value, list) else []


def recognized(part: Json) -> bool:
    medium = INLINE.get(part.get("type", ""))
    if medium is None:
        return False
    field = medium + "_url"
    url = part.get(field)
    if not isinstance(url, str):
        return False
    match = DATA.fullmatch(url)
    return bool(match and match[1] == medium)


def inventory(item: Json, metadata: Json | None = None) -> Counts:
    stats: Counts = Counter(items=1, item_bytes=len(pack(item)))
    owner = category(item)
    for part in parts(item):
        if recognized(part):
            key = owner + "_" + INLINE[part["type"]]
            stats[key] += 1
            stats[owner + "_media_bytes"] += len(pack(part))
        elif part.get("type") in INLINE:
            stats["unclassified_media"] += 1
    if metadata:
        stats["transcripts"] += sum(bool(s) for s in metadata.get("inline_audio_transcripts") or [])
    return stats


def strip_item(item: Json, metadata: Json | None, policy: Policy, counts: Counts) -> None:
    owner = category(item)
    if owner == "other" or (owner == "user" and policy != Policy.USER):
        return
    original = parts(item)
    if not any(p.get("type") in INLINE for p in original):
        return
    kept: list[Json] = []
    tr = (metadata or {}).get("inline_audio_transcripts")
    need(
        tr is None or (isinstance(tr, list) and all(isinstance(s, str) for s in tr)),
        "Unsupported transcript format.",
    )
    pos = 0
    for part in original:
        medium = INLINE.get(part.get("type", ""))
        if not medium:
            kept.append(part)
            continue
        need(
            recognized(part)
            and set(part) <= {"type", medium + "_url", "detail"}
            and part.get("detail") in (None, "auto", "low", "high", "original"),
            "Unrecognized media fields or external URL. Refusing to discard data.",
        )
        counts[owner + "_" + medium] += 1
        if medium == "audio":
            if tr:
                need(pos < len(tr), "Audio and transcript counts differ.")
                if tr[pos]:
                    need(
                        owner == "tool",
                        "A user audio transcript would change the original message text.",
                    )
                    kept.append({"type": "input_text", "text": "[Audio transcript] " + tr[pos]})
                    counts["transcripts_preserved"] += 1
            pos += 1
    need(not tr or len(tr) == pos, "Audio and transcript counts differ.")
    if pos and metadata is not None:
        need(
            isinstance(metadata.get("tool_audio_budget_applied", False), bool),
            "Unsupported audio budget metadata.",
        )
        metadata.pop("inline_audio_transcripts", None)
        metadata.pop("tool_audio_budget_applied", None)
    if not kept:
        need(owner == "tool", "An attachment-only user message cannot be safely rewritten.")
        kept.append({"type": "input_text", "text": PLACEHOLDER})
        counts["tool_placeholders"] += 1
    item["output" if owner == "tool" else "content"] = kept


def strip_view(item: Json, policy: Policy, counts: Counts) -> None:
    if policy != Policy.USER or item["type"] not in ("UserMessage", "userMessage"):
        return
    kept = []
    for part in item["content"]:
        if part["type"] not in LOCAL:
            need(part["type"] not in INLINE, "Unsupported attachment in the user view.")
            kept.append(part)
            continue
        need(
            set(part) <= {"type", "path", "url", "detail"}
            and len({"path", "url"} & set(part)) == 1
            and any(isinstance(part.get(k), str) for k in ("path", "url"))
            and part.get("detail") in (None, "auto", "low", "high", "original"),
            "Unsupported attachment metadata.",
        )
        counts["attachment_refs"] += 1
    need(kept or not item["content"], "Attachment-only user view cannot be rewritten.")
    item["content"] = kept


def history(kind: str, payload: Json) -> list[tuple[Json, Json | None]]:
    if kind == "response_item":
        return [(payload, None)]
    if kind != "compacted":
        return []
    items = payload.get("replacement_history")
    meta = payload.get("replacement_history_metadata")
    if not isinstance(items, list) or not isinstance(meta, list):
        raise Refusal("Missing compaction snapshot metadata.")
    need(
        len(items) == len(meta) and all(isinstance(m, dict) or m is None for m in meta),
        "Inconsistent compaction snapshot metadata.",
    )
    return list(zip(items, meta, strict=True))


def strip_record(kind: str, payload: Json, policy: Policy, counts: Counts) -> None:
    if kind == "event_msg" and policy == Policy.USER:
        if payload["type"] in ("item_completed", "item_started"):
            strip_view(payload["item"], policy, counts)
        if payload["type"] == "user_message":
            need(
                not any(
                    payload.get(k)
                    for k in ("images", "local_images", "localImages", "audio", "attachments")
                ),
                "Legacy user-message attachments are unsupported. Use tools policy.",
            )
    for item, meta in history(kind, payload):
        strip_item(item, meta, policy, counts)
