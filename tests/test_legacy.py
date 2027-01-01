"""Offline, end-to-end maintenance of older compressed paginated stores."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import demo
import zstandard
from demo import HISTORY, STATE, Fixture, decode, image, uid
from test_rescue import observe, simulate

from codex_session_rescue import maintenance, storage
from codex_session_rescue.media import Policy
from codex_session_rescue.storage import Json, Refusal, pack, parse


class LegacyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="old-"))).resolve()
        self.home = self.root / "data"
        self.vault = self.root / "vault"
        self.enterContext(simulate())

    def run_action(self, action: str, policy: Policy = Policy.TOOLS, depth: int = 1) -> Json:
        args = (self.home, self.thread, self.vault, action)
        report = maintenance.run(*args, policy=policy, depth=depth)
        return maintenance.run(
            *args, policy=policy, depth=depth, confirmation=report["confirmation"]
        )

    def test_mixed_versions_then_append_and_reverse_two_batches(self) -> None:
        with patch.object(demo, "VERSIONS", ("0.173.0-alpha.4.1", "0.178.0-alpha.5")):
            sample = Fixture(self.home)
        self.thread = sample.thread
        original = observe(self.home)
        self.run_action("clean")
        sample.append(7)
        self.run_action("clean", Policy.USER)
        sample.append(8)
        tail = sample.paths[-1]
        later = tail.read_bytes().splitlines()[-14:]
        self.run_action("rollback", depth=2)
        self.assertEqual(sample.paths[0].read_bytes(), original[0][sample.paths[0].name])
        self.assertTrue(tail.read_bytes().startswith(original[0][tail.name]))
        self.assertEqual(tail.read_bytes().splitlines()[-14:], later)
        self.assertIn("confirmation", maintenance.run(self.home, self.thread, self.vault, "clean"))

    def legacy(self, child: bool) -> None:
        sample = Fixture(self.home, simple=True)
        self.thread = sample.other
        self.parent = sample.paths[0]
        logical = sample.unrelated
        self.path = logical.with_suffix(".jsonl.zst")
        logical.unlink()
        self.version = "0.163.0-alpha.11.2" if child else "0.163.0-alpha.10.2"
        header: Json = dict(
            id=self.thread,
            history_mode="paginated",
            cli_version=self.version,
            session_id=sample.thread if child else self.thread,
        )
        records: list[Json] = []

        def emit(kind: str, **fields: object) -> None:
            records.append({"type": kind, "payload": fields})

        def tool() -> None:
            emit("response_item", type="function_call_output", call_id=uid(), output=[image()])

        if child:
            header.update(
                parent_thread_id=sample.thread,
                forked_from_id=sample.thread,
                subagent_history_start_ordinal=3,
            )
        emit("session_meta", **header)
        if child:
            emit(
                "session_meta",
                id=sample.thread,
                session_id=sample.thread,
                history_mode="paginated",
                cli_version="0.163.0-alpha.10.2",
            )
            tool()
            emit("event_msg", type="thread_settings_applied")
        tid = uid()
        start = len(records)
        emit("event_msg", type="task_started", turn_id=tid)
        emit(
            "response_item",
            type="message",
            role="user",
            content=[dict(type="input_text", text="keep"), image()],
        )
        tool()
        emit("inter_agent_communication_metadata", trigger_turn=True)
        items = []
        extensions: list[tuple[str, str, Json]] = [
            ("web.search", "webSearch", {"action": {"type": "search"}, "results": []}),
            (
                "image_gen.generation",
                "imageGeneration",
                {"status": "completed", "result": "unchanged"},
            ),
        ]
        for kind, tag, data in extensions:
            iid = uid()
            n = len(records)
            emit(
                "event_msg",
                type="item_completed",
                turn_id=tid,
                item=dict(type="Extension", id=iid, kind=kind, **data),
            )
            body = pack(dict(id=iid, type=tag, **data)).decode()
            items.append((self.thread, tid, iid, n, 0, body, tag, n, 0, 0))
        emit("event_msg", type="task_complete", turn_id=tid)
        lines = [pack(r) + b"\n" for r in records]
        raw = b"".join(lines)
        self.path.write_bytes(zstandard.ZstdCompressor(write_checksum=True).compress(raw))
        with closing(sqlite3.connect(self.home / STATE)) as db, db:
            db.execute("UPDATE threads SET cli_version=? WHERE id=?", (self.version, self.thread))
            db.execute(
                "CREATE TABLE thread_spawn_edges(parent_thread_id TEXT,child_thread_id TEXT,status TEXT)"
            )
            if child:
                db.execute(
                    "INSERT INTO thread_spawn_edges VALUES(?,?,?)",
                    (sample.thread, self.thread, "closed"),
                )
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute(
                "INSERT INTO thread_turns VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self.thread,
                    tid,
                    start,
                    "completed",
                    None,
                    0,
                    0,
                    0,
                    None,
                    None,
                    len(b"".join(lines[:start])),
                    len(lines) - 1,
                    len(raw),
                    tid,
                    None,
                ),
            )
            db.executemany("INSERT INTO thread_items VALUES(?,?,?,?,?,?,?,?,?,?)", items)
            db.execute(
                "UPDATE thread_history_projection_state SET next_rollout_ordinal=?,"
                "next_rollout_byte_offset=?,items_revision_byte_offset=? WHERE thread_id=?",
                (len(lines), len(raw), len(raw), self.thread),
            )

    def roundtrip(self, child: bool) -> None:
        self.legacy(child)
        before = observe(self.home)
        parent = self.parent.read_bytes()
        original = decode(self.path)
        for policy in (Policy.TOOLS, Policy.USER):
            result = self.run_action("clean", policy)
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["changes"]["tool_image"], 2 if child else 1)
            self.assertEqual(self.parent.read_bytes(), parent)
            data = decode(self.path)
            self.assertEqual(data.count(b"data:image/"), int(policy == Policy.TOOLS))
            for old, new in zip(original.splitlines(), data.splitlines(), strict=True):
                if parse(old)["type"] != "response_item":
                    self.assertEqual(old, new)
            after = observe(self.home)
            for table, rows in after[1].items():
                self.assertEqual(
                    [r for r in rows if r[0] != self.thread],
                    [r for r in before[1][table] if r[0] != self.thread],
                )
            self.run_action("rollback")
            self.assertEqual(observe(self.home), before)

    def test_compressed_root(self) -> None:
        self.roundtrip(False)

    def test_child_only_changes_local_copy(self) -> None:
        self.roundtrip(True)

    def test_verified_child_copy_does_not_block_parent(self) -> None:
        self.legacy(True)
        parent = parse(self.parent.read_bytes().splitlines()[0])["payload"]["id"]
        child = self.path.read_bytes()
        self.thread = parent
        self.run_action("clean")
        self.assertEqual(self.path.read_bytes(), child)
        self.run_action("rollback")
        self.assertEqual(self.path.read_bytes(), child)
        with closing(sqlite3.connect(self.home / STATE)) as db, db:
            db.execute("DELETE FROM thread_spawn_edges")
        with self.assertRaises(Refusal):
            maintenance.run(self.home, parent, self.vault, "clean")

    def test_child_recovery(self) -> None:
        self.legacy(True)
        before = observe(self.home)
        replace = storage.replace

        def interrupt(src: Path, dest: Path) -> None:
            replace(src, dest)
            if dest == self.path:
                raise OSError("simulated")

        with (
            patch.object(storage, "replace", interrupt),
            self.assertRaisesRegex(Refusal, "interrupted"),
        ):
            self.run_action("clean")
        self.run_action("recover")
        self.assertEqual(observe(self.home), before)

    def test_conflicts_stop_before_writing(self) -> None:
        self.legacy(True)
        for sql in (
            "UPDATE thread_spawn_edges SET parent_thread_id='unknown'",
            "UPDATE threads SET rollout_path='wrong' WHERE id=?",
            "UPDATE threads SET cli_version='9.9.9' WHERE id=?",
            "UPDATE threads SET rollout_path=(SELECT rollout_path FROM threads WHERE id=?) WHERE id<>?",
        ):
            with closing(sqlite3.connect(self.home / STATE)) as db, db:
                saved = (self.home / STATE).read_bytes()
                db.execute(sql, (self.thread,) * sql.count("?"))
            with self.assertRaises(Refusal):
                self.run_action("clean")
            (self.home / STATE).write_bytes(saved)
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute(
                "UPDATE thread_items SET item_json=replace(item_json,'unchanged','modified') WHERE thread_id=?",
                (self.thread,),
            )
        with self.assertRaisesRegex(Refusal, "Extension data"):
            self.run_action("clean")
        self.assertFalse(self.vault.exists())
