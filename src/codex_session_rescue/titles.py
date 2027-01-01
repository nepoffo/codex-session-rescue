"""Optional list labels from local indexes only. Never derive a title from a rollout."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path

from . import discovery, storage

_MAX_TITLE = 64
_ID = re.compile(storage.ID, re.IGNORECASE)
# Avoid returning obvious paths, URLs and embedded data. Names and other private
# wording may remain. Privacy mode skips lookup entirely.
_SENSITIVE = re.compile(
    r"(?i)(?:[a-z]:[\\/]|\\\\|(?:^|[\s(\[\"'：])(?:~?/|\.{1,2}[\\/])|"
    r"https?://|file://|data:(?:image|audio)/|sk-[\w-]{12,}|[A-Za-z0-9+/]{48,})"
)


def _label(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = "".join(
        " " if unicodedata.category(char) in {"Cc", "Cf", "Cs"} else char for char in value[:512]
    )
    text = " ".join(text.split())
    text = _ID.sub("[id]", text)
    if match := _SENSITIVE.search(text):
        text = text[: match.start()].rstrip() + " …"
    text = text.strip()
    if not text or text == "…":
        return None
    return text[: _MAX_TITLE - 1] + "…" if len(text) > _MAX_TITLE else text


def _index(path: Path, ids: set[str]) -> dict[str, str | None]:
    """The last complete name record wins, including a deliberately cleared title."""
    labels = {}
    initial = storage.stamp(path)
    with path.open("rb") as stream:
        for line in stream:
            try:
                record = storage.parse(line)
            except (ValueError, storage.Refusal, RecursionError):
                continue
            if not isinstance(record, dict):
                continue
            thread = record.get("id")
            if isinstance(thread, str) and thread in ids and "thread_name" in record:
                labels[thread] = _label(record["thread_name"])
    return labels if storage.stamp(path) == initial else {}


def _state(path: Path, ids: set[str]) -> dict[str, str | None]:
    """Read only checkpointed titles, without creating or updating SQLite sidecars."""
    initial = storage.stamp(path)
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        if not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='threads'"
        ).fetchone():
            return {}
        placeholders = ",".join("?" for _ in ids)
        rows = db.execute(
            f"SELECT id,substr(title,1,512) FROM threads WHERE id IN ({placeholders}) AND typeof(title)='text'",
            tuple(ids),
        )
        labels = {key: _label(title) for key, title in rows if key in ids}
    return labels if storage.stamp(path) == initial else {}


def lookup(home: Path, ids: set[str]) -> dict[str, str | None]:
    """Return only requested page labels. Missing or unsafe metadata is optional."""
    labels: dict[str, str | None] = {}
    if not ids:
        return labels
    try:
        labels.update(_index(home / "session_index.jsonl", ids))
    except (OSError, storage.Refusal):
        pass
    missing = ids - labels.keys()
    if missing:
        try:
            labels.update(_state(home / discovery.STATE, missing))
        except (OSError, storage.Refusal, sqlite3.Error, UnicodeError):
            pass
    return labels
