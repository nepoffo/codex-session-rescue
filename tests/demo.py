"""A disposable paginated store and an offline demonstration using synthetic data."""

from __future__ import annotations

import base64
import json
import sqlite3
import tempfile
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

import zstandard

type Row = dict[str, Any]
STATE = "state_5.sqlite"
HISTORY = "thread_history_1.sqlite"
VERSIONS = ("0.180.0-alpha.5", "0.180.0-alpha.5.1")
TRANSCRIPT = "A tone, then silence.\n转写样本 🎶"
TEXT = 'A line about sample.png, code "input_image", e\u0301 and 中文 🤖\r\nSecond line.'
TRIGGER = """CREATE TRIGGER thread_realtime_items_projection_cleanup
AFTER DELETE ON thread_history_projection_state
BEGIN
    DELETE FROM thread_realtime_items WHERE thread_id = OLD.thread_id;
END;"""
SCHEMA = (
    """
CREATE TABLE thread_turns(
  thread_id TEXT,turn_id TEXT,rollout_ordinal INTEGER,status TEXT,error_json TEXT,
  started_at INTEGER,completed_at INTEGER,duration_ms INTEGER,first_user_item_id TEXT,
  final_agent_item_id TEXT,rollout_byte_offset INTEGER,rollout_end_ordinal INTEGER,
  rollout_end_byte_offset INTEGER,root_turn_id TEXT,client_turn_id TEXT,
  PRIMARY KEY(thread_id,turn_id));
CREATE TABLE thread_items(
  thread_id TEXT,turn_id TEXT,item_id TEXT,rollout_ordinal INTEGER,created_at_ms INTEGER,
  item_json TEXT,item_type TEXT,updated_at_ordinal INTEGER,started_at_ms INTEGER,
  completed_at_ms INTEGER,PRIMARY KEY(thread_id,turn_id,item_id));
CREATE TABLE thread_history_projection_state(
  thread_id TEXT PRIMARY KEY,next_rollout_byte_offset INTEGER,next_rollout_ordinal INTEGER,
  items_revision TEXT,items_revision_byte_offset INTEGER);
CREATE TABLE thread_realtime_items(thread_id TEXT, body TEXT);
"""
    + TRIGGER
)


def encode(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def uid() -> str:
    return str(uuid.uuid4())


def image() -> Row:
    return {
        "type": "input_image",
        "image_url": "data:image/png;base64," + base64.b64encode(bytes(range(256)) * 16).decode(),
        "detail": "original",
    }


def audio() -> Row:
    return {
        "type": "input_audio",
        "audio_url": "data:audio/mpeg;base64," + base64.b64encode(bytes(range(256)) * 32).decode(),
    }


def decode(path: Path) -> bytes:
    if path.suffix == ".zst":
        with zstandard.ZstdDecompressor().stream_reader(path.read_bytes()) as reader:
            return reader.read()
    return path.read_bytes()


class Fixture:
    def __init__(
        self,
        home: Path,
        *,
        compressed: bool = True,
        simple: bool = False,
        two_keys: bool = False,
        shared_id: bool = True,
    ) -> None:
        home.mkdir(mode=0o700)
        self.home = home
        self.thread, self.other = uid(), uid()
        self.paths: list[Path] = []
        self.keys: list[str] = []
        self.shared_id = shared_id
        with closing(sqlite3.connect(home / STATE)) as db, db:
            db.execute("""CREATE TABLE threads(id TEXT PRIMARY KEY,rollout_path TEXT,archived INTEGER,
                       history_mode TEXT,title TEXT,cli_version TEXT,cwd TEXT,updated_at INTEGER)""")
        with closing(sqlite3.connect(home / HISTORY)) as db, db:
            db.executescript(
                SCHEMA.replace(
                    "PRIMARY KEY(thread_id,turn_id,item_id)", "PRIMARY KEY(thread_id,item_id)"
                )
                if two_keys
                else SCHEMA
            )
        self.two_keys = two_keys
        self.rotate()
        self.append(1)
        if not simple:
            link = self.reference()
            self.append(2)
            if compressed:
                root = self.paths[0]
                dest = root.with_suffix(".jsonl.zst")
                data = root.read_bytes()
                pos = len(data) // 2
                compressor = zstandard.ZstdCompressor(write_checksum=True)
                dest.write_bytes(compressor.compress(data[:pos]) + compressor.compress(data[pos:]))
                root.unlink()
                self.paths[0] = dest
            self.rotate(link)
            self.append(3, media=False)
            self.rotate()
            self.append(4)
        self.unrelated = self.header(self.other, self.other, None, 0)
        self.register(self.other, self.unrelated)
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            size = self.unrelated.stat().st_size
            db.execute(
                "INSERT INTO thread_history_projection_state VALUES(?,?,?,?,?)",
                (self.other, size, 1, "other", size),
            )
            db.execute("INSERT INTO thread_realtime_items VALUES(?,?)", (self.other, "unchanged"))

    def header(self, thread: str, key: str, base: Row | None, part: int) -> Path:
        day = f"{part + 1:02d}"
        stem = f"rollout-2030-01-{day}T01-00-00-{thread}"
        suffix = "" if key == thread else "_" + key
        path = self.home / "sessions" / "2030" / "01" / day / (stem + suffix + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: Row = {
            "id": thread,
            "session_id": thread if self.shared_id else key,
            "cli_version": VERSIONS[part % 2],
            "history_mode": "paginated",
            "source": "synthetic",
        }
        if base:
            payload["history_base"] = base
        with path.open("xb") as f:
            f.write((encode({"type": "session_meta", "payload": payload}) + "\n").encode())
        return path

    def register(self, thread: str, path: Path) -> None:
        with closing(sqlite3.connect(self.home / STATE)) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO threads VALUES (?,?,?,?,?,?,?,?)",
                (thread, str(path), 0, "paginated", "Synthetic", VERSIONS[1], "sandbox", 0),
            )

    def reference(self) -> Row:
        with closing(sqlite3.connect(self.home / HISTORY)) as db:
            off, end = db.execute(
                "SELECT next_rollout_byte_offset,next_rollout_ordinal FROM "
                "thread_history_projection_state WHERE thread_id=?",
                (self.keys[-1],),
            ).fetchone()
        return {"thread_id": self.keys[-1], "end_ordinal_exclusive": end, "end_byte_offset": off}

    def rotate(self, base: Row | None = None) -> None:
        link = base or (self.reference() if self.keys else None)
        key = self.thread if not self.keys else uid()
        path = self.header(self.thread, key, link, len(self.keys))
        size = path.stat().st_size
        start = link["end_ordinal_exclusive"] if link else 0
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute(
                "INSERT INTO thread_history_projection_state VALUES(?,?,?,?,?)",
                (key, size, start + 1, "revision", size),
            )
        self.paths.append(path)
        self.keys.append(key)
        self.register(self.thread, path)

    def append(self, number: int, media: bool = True) -> None:
        path, key = self.paths[-1], self.keys[-1]
        if path.suffix != ".jsonl" or path.is_symlink():
            raise ValueError("Expected an uncompressed synthetic segment")
        turn = uid()
        first = self.reference()["end_ordinal_exclusive"]
        offset = path.stat().st_size
        lines: list[bytes] = []
        items: list[tuple[Any, ...]] = []
        history: list[Row] = []
        text = TEXT + str(number)
        user = f"user-{number}" if self.two_keys else "user"
        agent = f"agent-{number}" if self.two_keys else "agent"

        def emit(kind: str, payload: Row) -> int:
            n = first + len(lines)
            row = {"timestamp": "2030-01-01T00:00:00Z", "type": kind, "payload": payload}
            data = json.dumps(row) if kind in ("world_state", "token_usage_record") else encode(row)
            lines.append((data + "\n").encode())
            if kind == "response_item":
                history.append(payload)
            return n

        def item(tag: str, item_id: str, raw: Row, cache: Row) -> None:
            raw.update(type=tag, id=item_id)
            cache.update(type=tag[0].lower() + tag[1:], id=item_id)
            n = emit("event_msg", dict(type="item_completed", turn_id=turn, item=raw))
            items.append((key, turn, item_id, n, 0, encode(cache), cache["type"], n, 0, 0))

        emit("event_msg", dict(type="task_started", turn_id=turn))
        emit("turn_context", dict(turn_id=turn))
        emit("world_state", dict(sequence=number, sample="read only"))
        parts = [{"type": "input_text", "text": text}]
        view = [{"type": "text", "text": text}]
        cached = list(view)
        if media:
            parts.append(image())
            view.append({"type": "local_image", "path": "sample.png"})
            cached.append({"type": "localImage", "path": "sample.png"})
        emit("response_item", dict(type="message", id=user, role="user", content=parts))
        item("UserMessage", user, dict(content=view), dict(content=cached, complete=True))
        if media:
            emit(
                "response_item",
                dict(type="custom_tool_call", name="sample", call_id=uid(), input="{}"),
            )
            emit(
                "response_item",
                dict(
                    type="custom_tool_call_output",
                    call_id=history[-1]["call_id"],
                    output=[{"type": "input_text", "text": "start"}, audio(), image(), audio()],
                ),
            )
            emit(
                "response_item", dict(type="function_call_output", call_id=uid(), output=[image()])
            )
            item(
                "CommandExecution",
                uid(),
                dict(aggregated_output="A" * 1024),
                dict(aggregatedOutput="A" * 1024),
            )
            meta: list[Row] = [{} for _ in history]
            meta[-2] = {
                "inline_audio_transcripts": [TRANSCRIPT, ""],
                "tool_audio_budget_applied": True,
            }
            emit(
                "compacted",
                dict(
                    replacement_history=history,
                    replacement_history_metadata=meta,
                    retained_context={"user_messages": [{"text": text}]},
                ),
            )
        emit(
            "response_item",
            dict(
                type="message",
                role="assistant",
                id=agent,
                phase="final_answer",
                content=[{"type": "output_text", "text": "Ready."}],
            ),
        )
        item(
            "AgentMessage",
            agent,
            dict(phase="final_answer", content=[{"type": "text", "text": "Ready."}]),
            dict(phase="final_answer", text="Ready."),
        )
        emit("token_usage_record", dict(usage=number))
        end = emit("event_msg", dict(type="task_complete", turn_id=turn))
        data = b"".join(lines)
        stop = offset + len(data)
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute(
                "INSERT INTO thread_turns VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    turn,
                    first,
                    "completed",
                    None,
                    0,
                    0,
                    0,
                    user,
                    agent,
                    offset,
                    end,
                    stop,
                    turn,
                    None,
                ),
            )
            db.executemany("INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?,?,?)", items)
            db.execute(
                "UPDATE thread_history_projection_state SET next_rollout_byte_offset=?,"
                "next_rollout_ordinal=?,items_revision_byte_offset=? WHERE thread_id=?",
                (stop, end + 1, stop, key),
            )
            with path.open("ab") as f:
                f.write(data)


def demo() -> None:
    from codex_session_rescue.cli import main

    with tempfile.TemporaryDirectory(prefix="rescue-demo-") as tmp:
        home = Path(tmp).resolve() / "sample"
        sample = Fixture(home)
        for args in (
            ["list"],
            ["diagnose", sample.thread],
            ["plan", sample.thread, "--vault", str(home.parent / "vault")],
        ):
            result = main([*args, "--home", str(home)])
            if result:
                raise SystemExit(result)


if __name__ == "__main__":
    demo()
