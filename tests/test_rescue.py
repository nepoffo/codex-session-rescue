"""Offline tests. Only the synthetic fixtures bypass the live process guard."""

from __future__ import annotations

import argparse
import base64
import json
import os
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from collections import Counter
from contextlib import closing, nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

import zstandard
from demo import HISTORY, STATE, TEXT, TRANSCRIPT, Fixture, decode, uid

from codex_session_rescue import cli, indexes, maintenance, media, segments, storage, vault
from codex_session_rescue.media import Policy
from codex_session_rescue.storage import Json, Refusal


def observe(home: Path) -> tuple[dict[str, bytes], dict[str, list[tuple[Any, ...]]]]:
    files = {p.name: p.read_bytes() for p in (home / "sessions").rglob("*.jsonl*")}
    with closing(sqlite3.connect(home / HISTORY)) as db:
        tables = {
            t: db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
            for t in (*indexes.TABLES, "thread_realtime_items")
        }
    return files, tables


def contents(root: Path) -> dict[str, tuple[int, bytes]]:
    return {
        p.relative_to(root).as_posix(): (p.stat().st_mtime_ns, p.read_bytes())
        for p in root.rglob("*")
        if p.is_file()
    }


def simulate() -> Any:
    return (
        patch.multiple(storage, offline=lambda: None, MUTEX_NAME="Local\\RescueTest-" + uid())
        if os.name == "nt"
        else patch.multiple(storage, offline=lambda: None, exclusive=nullcontext)
    )


class StoreTest(unittest.TestCase):
    def setUp(self) -> None:
        td = tempfile.TemporaryDirectory(prefix="测-")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        self.home, self.vault = self.root / "home", self.root / "vault"
        self.fixture = Fixture(self.home)
        self.thread = self.fixture.thread
        self.active = self.fixture.paths[-1]
        self.initial = observe(self.home)
        self.enterContext(simulate())

    def plan(self, action: str = "clean", policy: Policy = Policy.TOOLS, depth: int = 1) -> Json:
        return maintenance.run(
            self.home, self.thread, self.vault, action, policy=policy, depth=depth
        )

    def execute(self, action: str = "clean", policy: Policy = Policy.TOOLS, depth: int = 1) -> Json:
        report = self.plan(action, policy, depth)
        return maintenance.run(
            self.home,
            self.thread,
            self.vault,
            action,
            policy=policy,
            depth=depth,
            confirmation=report["confirmation"],
        )

    def invoke(self, *args: str) -> tuple[int, str]:
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            result = cli.main([*args, "--home", str(self.home)])
        return result, out.getvalue()

    def test_cli_privacy_no_implicit_writes(self) -> None:
        before = contents(self.root)
        for args in (
            ("list",),
            ("diagnose", self.thread),
            ("plan", self.thread, "--vault", str(self.vault)),
            ("batches", self.thread, "--vault", str(self.vault)),
        ):
            for extra in (("--json",), ()):
                code, text = self.invoke(*args, *extra)
                self.assertEqual(code, 0, text)
                for word in (
                    self.thread,
                    self.fixture.other,
                    str(self.home),
                    TRANSCRIPT,
                    "Ready.",
                    "sample.png",
                ):
                    self.assertNotIn(word, text)
                if extra:
                    json.loads(text)
                elif args[0] == "plan":
                    self.assertIn("KiB", text)
                    self.assertIn("--confirm", text)
        self.assertIn(self.thread, self.invoke("list", "--show-ids")[1])
        self.assertEqual(contents(self.root), before)
        self.assertFalse(self.vault.exists())

    def test_cli_confirmation_and_rollback(self) -> None:
        args = [self.thread, "--vault", str(self.vault), "--json"]
        code = json.loads(self.invoke("plan", *args)[1])["confirmation"]
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            cli.main(["apply", *args, "--home", str(self.home)])
        self.assertEqual(
            self.invoke("apply", *args, "--policy", "include-user", "--confirm", code)[0], 1
        )
        self.assertEqual(self.invoke("apply", *args, "--confirm", code)[0], 0)
        undo = json.loads(self.invoke("rollback", *args)[1])["confirmation"]
        self.assertEqual(self.invoke("rollback", *args, "--confirm", undo)[0], 0)
        self.assertEqual(observe(self.home), self.initial)

    def test_linked_replay_and_cut(self) -> None:
        report = maintenance.diagnose(self.home, self.thread)
        self.assertEqual(report["compaction_resets"], 2)
        self.assertLess(report["linked_bytes"], report["decoded_bytes"])
        self.assertEqual(report["stored_items"]["tool_audio"], 12)
        self.assertEqual(report["active_estimate"]["tool_audio"], 2)
        self.assertEqual(report["linked_message_events"], 6)
        self.assertLess(report["disk_bytes"], report["decoded_bytes"])

    def test_tools_keep_user_and_opaque_bytes(self) -> None:
        before = [decode(p) for p in self.fixture.paths]
        report = self.execute()
        self.assertGreater(report["saved_bytes"], 0)
        self.assertEqual(report["changes"]["transcripts_preserved"], 3)
        self.assertEqual(report["active_after"]["user_image"], 1)
        after = [decode(p) for p in self.fixture.paths]
        for a, b in zip(before, after, strict=True):
            for source, dest in zip(a.splitlines(), b.splitlines(), strict=True):
                original = json.loads(source)
                if (
                    original["type"] not in ("session_meta", "compacted", "response_item")
                    or original["payload"].get("type") == "message"
                ):
                    self.assertTrue(source == dest)
        records = [json.loads(line) for data in after for line in data.splitlines()]
        compacted = [r["payload"] for r in records if r["type"] == "compacted"]
        for row in compacted:
            output = row["replacement_history"][-2]["output"]
            self.assertEqual(
                [p["text"] for p in output], ["start", "[Audio transcript] " + TRANSCRIPT]
            )
            self.assertTrue(row["retained_context"]["user_messages"][0]["text"].startswith(TEXT))
        self.assertEqual(self.initial[1]["thread_items"], observe(self.home)[1]["thread_items"])
        self.assertEqual(self.plan()["status"], "no changes")
        self.execute("rollback")
        self.assertEqual(observe(self.home), self.initial)

    def test_user_attachments_repeated_ids_and_unrelated(self) -> None:
        raw_state = (self.home / STATE).read_bytes()
        self.execute(policy=Policy.USER)
        files, tables = observe(self.home)
        self.assertEqual(
            files[self.fixture.unrelated.name], self.initial[0][self.fixture.unrelated.name]
        )
        for table, rows in tables.items():
            self.assertEqual(
                [r for r in rows if r[0] == self.fixture.other],
                [r for r in self.initial[1][table] if r[0] == self.fixture.other],
            )
        for path in self.fixture.paths:
            data = decode(path)
            for sample in (b"data:image/", b"data:audio/", b"local_image"):
                self.assertNotIn(sample, data)
        users = [r for r in tables["thread_items"] if r[0] == self.thread and r[2] == "user"]
        self.assertEqual(len(users), 2)
        self.assertTrue(all("localImage" not in r[5] for r in users))
        self.assertEqual((self.home / STATE).read_bytes(), raw_state)
        self.execute("rollback")
        self.assertEqual(observe(self.home), self.initial)

    def test_plain_single_two_key_index(self) -> None:
        home = self.root / "single"
        fixture = Fixture(home, simple=True, two_keys=True, shared_id=False)
        original = observe(home)
        for op in ("clean", "rollback"):
            opts = (home, fixture.thread, self.vault, op)
            code = maintenance.run(*opts, policy=Policy.USER)["confirmation"]
            maintenance.run(*opts, policy=Policy.USER, confirmation=code)
        self.assertEqual(observe(home), original)

    def test_new_segment_and_per_segment_header_id(self) -> None:
        self.fixture.shared_id = False
        self.execute()
        self.fixture.rotate()
        self.fixture.append(9)
        child = self.fixture.paths[-1]
        data = child.read_bytes().splitlines()[1:]
        self.execute("rollback")
        header = json.loads(child.read_bytes().splitlines()[0])["payload"]
        self.assertEqual(header["history_base"]["end_byte_offset"], self.active.stat().st_size)
        self.assertEqual(data, child.read_bytes().splitlines()[1:])
        self.assertEqual(self.active.read_bytes(), self.initial[0][self.active.name])
        self.plan()

    def test_combined_undo_preserves_later_records(self) -> None:
        self.execute()
        self.fixture.append(5)
        self.execute(policy=Policy.USER)
        self.fixture.append(6)
        self.assertEqual(
            len(vault.batches(self.vault, self.home, self.thread)["verified_batches"]), 2
        )
        newest = self.active.read_bytes().splitlines()[-14:]
        self.execute("rollback", depth=2)
        self.assertTrue(self.active.read_bytes().startswith(self.initial[0][self.active.name]))
        self.assertEqual(self.active.read_bytes().splitlines()[-14:], newest)
        self.assertEqual(decode(self.active).count(b"data:audio/"), 12)
        self.plan()

    def test_stepwise_undo_keeps_new_media_and_unrelated_db_edits(self) -> None:
        self.execute(policy=Policy.USER)
        self.fixture.append(7)
        first = observe(self.home)
        self.execute()
        self.execute("rollback")
        self.assertEqual(observe(self.home), first)
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute(
                "UPDATE thread_realtime_items SET body='later' WHERE thread_id=?",
                (self.fixture.other,),
            )
        self.execute("rollback")
        self.assertTrue(self.active.read_bytes().startswith(self.initial[0][self.active.name]))
        self.assertEqual(
            observe(self.home)[1]["thread_realtime_items"], [(self.fixture.other, "later")]
        )

    def test_recompression_after_cleanup(self) -> None:
        self.execute()
        compressed = self.active.with_suffix(".jsonl.zst")
        compressed.write_bytes(zstandard.ZstdCompressor().compress(self.active.read_bytes()))
        self.active.unlink()
        self.fixture.register(self.thread, compressed)
        self.execute("rollback")
        self.assertEqual(decode(compressed), self.initial[0][self.active.name])

    def test_wal_copy_and_rehearsal(self) -> None:
        path = self.home / HISTORY
        wal = path.with_name(HISTORY + "-wal")
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("UPDATE thread_turns SET rollout_byte_offset=rollout_byte_offset+1")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            stale = path.read_bytes()
            db.execute("UPDATE thread_turns SET rollout_byte_offset=rollout_byte_offset-1")
            log = wal.read_bytes()
        path.write_bytes(stale)
        wal.write_bytes(log)
        before = contents(self.home)
        self.plan()
        self.assertEqual(contents(self.home), before)
        self.execute()
        self.assertEqual(next(self.vault.glob("batch-*/raw/*-wal")).read_bytes(), log)
        self.execute("rollback")
        self.assertEqual(observe(self.home), self.initial)

    def test_bad_wal_fails_closed(self) -> None:
        (self.home / (HISTORY + "-wal")).write_bytes(b"incomplete")
        with self.assertRaises((Refusal, sqlite3.Error)):
            self.plan()

    def test_manifest_plan_and_ledger_corruption(self) -> None:
        self.execute()
        before = contents(self.home)
        paths = [
            next(self.vault.glob("batch-*/raw/sessions/*/*/*/*.zst")),
            next(self.vault.glob("batch-*/plan.json")),
            next(self.vault.glob("batch-*/manifest.json")),
            self.vault / "ledger.json",
        ]
        for file in paths:
            data = file.read_bytes()
            file.write_bytes(data.replace(b"clean", b"broken") if b"clean" in data else b"{}")
            with self.assertRaises((Refusal, KeyError, ValueError)):
                self.plan("rollback")
            file.write_bytes(data)
        self.assertEqual(contents(self.home), before)

    def test_busy_mid_swap_then_recover(self) -> None:
        def busy() -> None:
            p = self.fixture.paths[0]
            if p.read_bytes() != self.initial[0][p.name]:
                raise Refusal("Simulated concurrent client.")

        with patch.object(storage, "offline", busy), self.assertRaisesRegex(Refusal, "interrupted"):
            self.execute()
        with self.assertRaises(Refusal):
            self.plan()
        self.execute("recover")
        self.assertEqual(observe(self.home), self.initial)

    def test_reject_nonappend_edit(self) -> None:
        self.execute()
        self.active.write_bytes(self.active.read_bytes().replace(b"synthetic", b"different"))
        with self.assertRaisesRegex(Refusal, "prefix"):
            self.plan("rollback")

    @staticmethod
    def png_url(green: int = 0) -> str:
        def chunk(kind: bytes, data: bytes) -> bytes:
            return (
                struct.pack(">I", len(data))
                + kind
                + data
                + struct.pack(">I", zlib.crc32(kind + data))
            )

        png = (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes([0, 10, green, 30])))
            + chunk(b"IEND", b"")
        )
        return "data:image/png;base64," + base64.b64encode(png).decode()

    def mixed_images(self, detail: str = "high", *, mismatched: bool = False) -> None:
        """Add an inline image beside a local one in the single-turn active segment."""
        rows = [json.loads(line) for line in self.active.read_bytes().splitlines()]
        rows[0]["payload"]["cli_version"] = "0.180.0-alpha.5.1"
        url = self.png_url()
        tail = {"type": "text", "text": "after"}
        for row in rows:
            payload = row["payload"]
            if row["type"] == "event_msg" and payload.get("item", {}).get("type") == "UserMessage":
                payload["item"]["content"].extend(
                    [dict(type="image", image_url=url, detail=detail), tail]
                )
            for response, _ in media.history(row["type"], payload):
                if response.get("role") == "user":
                    if detail != "low":
                        response["content"].append(
                            dict(type="input_image", image_url=url, detail=detail)
                        )
                    response["content"].append(dict(type="input_text", text="after"))
        lines = [storage.pack(row) + b"\n" for row in rows]
        self.active.write_bytes(b"".join(lines))
        key = self.fixture.keys[-1]
        end = self.active.stat().st_size
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            row = db.execute(
                "SELECT item_json FROM thread_items WHERE thread_id=? AND item_type='userMessage'",
                (key,),
            ).fetchone()
            obj = json.loads(row[0])
            obj["content"].extend(
                [
                    dict(type="image", url=self.png_url(5) if mismatched else url, detail=detail),
                    tail,
                ]
            )
            db.execute(
                "UPDATE thread_items SET item_json=? WHERE thread_id=? AND item_type='userMessage'",
                (storage.pack(obj).decode(), key),
            )
            db.execute(
                "UPDATE thread_turns SET rollout_byte_offset=?,rollout_end_byte_offset=? WHERE thread_id=?",
                (len(lines[0]), end, key),
            )
            db.execute(
                "UPDATE thread_history_projection_state SET next_rollout_byte_offset=?,items_revision_byte_offset=? WHERE thread_id=?",
                (end, end, key),
            )

    def test_mixed_inline_media_round_trip(self) -> None:
        self.mixed_images()
        before = observe(self.home)
        key = self.fixture.keys[-1]

        def user_view() -> Json:
            return json.loads(
                next(
                    r[5]
                    for r in observe(self.home)[1]["thread_items"]
                    if r[0] == key and r[6] == "userMessage"
                )
            )

        original = user_view()
        tools = self.execute()
        self.assertNotIn("user_image", tools["changes"])
        self.assertEqual(user_view(), original)
        self.assertIn(self.png_url().encode(), self.active.read_bytes())
        self.execute("rollback")
        self.assertEqual(observe(self.home), before)
        unchanged = contents(self.home)
        plan = self.plan(policy=Policy.USER)
        self.assertEqual(contents(self.home), unchanged)
        self.assertEqual(
            plan["changes"]["attachment_refs"], plan["changes"]["index_attachment_refs"]
        )
        self.execute(policy=Policy.USER)
        self.assertNotIn(b"data:image/", self.active.read_bytes())
        texts = [p for p in original["content"] if p["type"] == "text"]
        self.assertEqual(user_view()["content"], texts)
        event = next(
            json.loads(line)["payload"]["item"]
            for line in self.active.read_bytes().splitlines()
            if b'"UserMessage"' in line
        )
        self.assertEqual(event["content"], texts)
        self.execute("rollback")
        self.assertEqual(observe(self.home), before)

    def test_display_only_low_image(self) -> None:
        self.mixed_images(detail="low")
        before = observe(self.home)
        report = self.execute(policy=Policy.USER)
        self.assertEqual(report["changes"]["attachment_refs"], 4)
        self.assertEqual(report["changes"]["index_attachment_refs"], 4)
        self.assertEqual(report["changes"]["user_image"], 6)
        self.assertNotIn(b"image_url", self.active.read_bytes())
        self.execute("rollback")
        self.assertEqual(observe(self.home), before)

    def test_disagreeing_inline_images_refuse_before_write(self) -> None:
        self.mixed_images(mismatched=True)
        before = contents(self.home)
        with self.assertRaisesRegex(Refusal, "Inline images differ"):
            self.plan(policy=Policy.USER)
        self.assertEqual(contents(self.home), before)
        self.assertFalse(self.vault.exists())
        original = observe(self.home)
        self.execute(policy=Policy.TOOLS)
        self.execute("rollback")
        self.assertEqual(observe(self.home), original)

    def test_legacy_text_only_user_event(self) -> None:
        for tag in ("UserMessage", "userMessage"):
            item: Json = {"id": "msg", "type": tag, "text": "old text"}
            layout = segments.Layout("sample", "sample", 0)
            segments.record(
                {
                    "type": "event_msg",
                    "payload": {"type": "item_completed", "item": item, "turn_id": "turn"},
                },
                layout,
                0,
            )
            self.assertEqual(layout.events[0][4], segments.text_id({"text": "old text"}))
            self.assertFalse(layout.inline_images)
            media.strip_view(item, Policy.USER, Counter())
            self.assertEqual(item, {"id": "msg", "type": tag, "text": "old text"})
            for invalid in ({"text": 5}, {"content": None}, {"text": "x", "images": ["unknown"]}):
                with self.assertRaises(Refusal):
                    media.strip_view({"type": tag, **invalid}, Policy.USER, Counter())

    def test_inline_view_shapes_and_corruption(self) -> None:
        url = self.png_url()
        text = {"type": "text", "text": "unchanged"}
        inline = {"type": "image", "image_url": url}
        for extra in (
            {},
            {"detail": None},
            {"detail": "auto"},
            {"detail": "original"},
            {"detail": "high"},
            {"detail": "low"},
        ):
            for locator in ("image_url", "url"):
                part = {"type": "image", locator: url, **extra}
                msg = {
                    "type": "UserMessage" if locator == "image_url" else "userMessage",
                    "content": [text, part],
                }
                counts: media.Counts = Counter()
                media.strip_view(msg, Policy.USER, counts)
                self.assertEqual(msg["content"], [text])
                self.assertEqual(counts["attachment_refs"], 1)
        malformed: list[Json] = [
            dict(inline, path="sample.png"),
            dict(inline, url=url),
            dict(inline, caption="keep"),
            dict(inline, detail="unknown"),
            dict(inline, detail=0),
            dict(inline, type="local_image"),
            dict(inline, type="audio"),
            dict(inline, image_url=None),
            dict(inline, image_url=""),
            dict(inline, image_url="external"),
            dict(inline, image_url="data:audio/wav;base64,AAAA"),
            dict(inline, image_url="data:image/png;base64,not+valid"),
            dict(inline, image_url=url[:-4]),
            dict(inline, image_url=url[:-8] + "AAAAAAAA"),
            {"type": "image", "url": "data:image/png;base64,AAAA"},
        ]
        for part in malformed:
            msg = {"type": "UserMessage", "content": [text, part]}
            with self.assertRaises(Refusal):
                media.strip_view(msg, Policy.USER, Counter())
            self.assertEqual(msg["content"], [text, part])
        with self.assertRaisesRegex(Refusal, "Attachment-only"):
            media.strip_view({"type": "UserMessage", "content": [inline]}, Policy.USER, Counter())

    def test_start_copy_and_legacy_attachment_refusal(self) -> None:
        started: Json = {
            "type": "item_started",
            "item": {
                "type": "UserMessage",
                "content": [
                    {"type": "text", "text": "x"},
                    {"type": "local_image", "path": "sample.png"},
                ],
            },
        }
        counts: media.Counts = Counter()
        media.strip_record("event_msg", started, Policy.USER, counts)
        self.assertEqual(started["item"]["content"], [{"type": "text", "text": "x"}])
        legacy = {"type": "user_message", "images": ["sample"]}
        media.strip_record("event_msg", legacy, Policy.TOOLS, counts)
        with self.assertRaises(Refusal):
            media.strip_record("event_msg", legacy, Policy.USER, counts)

    def test_index_bool_to_number_edit_blocks_rollback(self) -> None:
        self.execute(policy=Policy.USER)
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute(
                "UPDATE thread_items SET item_json=replace(item_json,?,?) WHERE thread_id=?",
                ('"complete":true', '"complete":1', self.thread),
            )
        with self.assertRaisesRegex(Refusal, "Cached attachment"):
            self.plan("rollback")

    def test_new_sidecars_and_snapshot_immutability(self) -> None:
        (self.home / "session_index.jsonl").write_bytes(b"{}\n")
        (self.home / "turn_metadata_1.sqlite").write_bytes(b"opaque")
        self.execute()
        raw = next(self.vault.glob("batch-*/raw"))
        before = contents(raw)
        self.execute("rollback")
        self.assertEqual(contents(raw), before)
        self.assertEqual((raw / "turn_metadata_1.sqlite").read_bytes(), b"opaque")
        self.assertEqual(
            (raw / "session_index.jsonl").read_bytes(),
            (self.home / "session_index.jsonl").read_bytes(),
        )

    def test_unrecognized_attachment_or_transcript_is_not_discarded(self) -> None:
        for part in (
            {"type": "input_image", "image_url": "external"},
            {"type": "input_audio", "audio_url": "data:audio/mpeg;base64,AAAA", "text": "keep"},
        ):
            with self.assertRaises(Refusal):
                media.strip_item(
                    {"type": "function_call_output", "output": [part]},
                    None,
                    Policy.TOOLS,
                    Counter(),
                )

    def test_recovery_retry_after_incomplete_stage(self) -> None:
        real_copy = storage.copy_file

        def partial(src: Path, dest: Path) -> None:
            if self.home in dest.parents and dest.suffix == ".tmp":
                dest.write_bytes(b"incomplete")
                raise OSError("partial copy")
            real_copy(src, dest)

        with (
            patch.object(storage, "copy_file", partial),
            self.assertRaisesRegex(Refusal, "interrupted"),
        ):
            self.execute()
        self.assertFalse(list(self.home.rglob("*.tmp")))
        self.execute("recover")
        self.assertEqual(observe(self.home), self.initial)

    def test_bad_trigger_and_offset(self) -> None:
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute("CREATE TRIGGER unexpected AFTER UPDATE ON thread_items BEGIN SELECT 1; END")
        with self.assertRaisesRegex(Refusal, "trigger"):
            self.plan()
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute("DROP TRIGGER unexpected")
            db.execute(
                "UPDATE thread_turns SET rollout_byte_offset=rollout_byte_offset+1 WHERE thread_id=?",
                (self.fixture.keys[1],),
            )
        with self.assertRaisesRegex(Refusal, "turn start"):
            self.plan()

    def test_unknown_version_and_unknown_record(self) -> None:
        data = self.active.read_bytes()
        for old, new in (
            (b"0.180.0-alpha.5", b"9.999.0-alpha.9"),
            (b"world_state", b"other_state"),
        ):
            self.active.write_bytes(data.replace(old, new))
            with self.assertRaises(Refusal):
                self.plan()
        self.active.write_bytes(data)
        (self.home / "state_99.sqlite").touch()
        with self.assertRaises(Refusal):
            self.plan()

    def test_truncation_duplicate_key_mismatched_transcript(self) -> None:
        data = self.active.read_bytes()
        for bad in (
            data[:-1],
            data.replace(b'"source":', b'"source":1,"source":'),
            data.replace(b'"inline_audio_transcripts":[', b'"inline_audio_transcripts":["extra",'),
        ):
            self.active.write_bytes(bad)
            with self.assertRaises(Refusal):
                self.plan()
        self.active.write_bytes(data)
        root = self.fixture.paths[0]
        root.write_bytes(root.read_bytes()[:-1])
        with self.assertRaises((Refusal, zstandard.ZstdError)):
            self.plan()

    def test_duplicate_fork_or_segment_key_collision(self) -> None:
        root = self.fixture.paths[0]
        duplicate = root.with_suffix("")
        duplicate.write_bytes(decode(root))
        with self.assertRaises(Refusal):
            self.plan()
        duplicate.unlink()
        self.fixture.header(self.thread, uid(), self.fixture.reference(), 5)
        self.fixture.header(self.thread, uid(), self.fixture.reference(), 6)
        with self.assertRaisesRegex(Refusal, "Multiple children"):
            self.plan()

    def fork_header(self, **references: object) -> bytes:
        other = self.fixture.other
        header = dict(
            id=other,
            session_id=other,
            history_mode="paginated",
            cli_version="0.180.0-alpha.5.1",
            **references,
        )
        return storage.pack(dict(type="session_meta", payload=header)) + b"\n"

    def test_external_fork_without_sql_column_blocks_both_policies(self) -> None:
        link = self.fixture.reference()
        child = self.fixture.unrelated
        child.write_bytes(
            self.fork_header(
                forked_from_id=self.thread,
                history_base=link,
                forked_from_ordinal_exclusive=link["end_ordinal_exclusive"],
            )
        )
        before = contents(self.home)
        for policy in Policy:
            with self.subTest(policy=policy), self.assertRaisesRegex(Refusal, "depends"):
                self.plan(policy=policy)
        status, message = self.invoke("plan", self.thread, "--vault", str(self.vault), "--json")
        self.assertEqual(status, 1)
        for secret in (self.thread, self.fixture.other, str(child), "confirmation"):
            self.assertNotIn(secret, message)
        self.assertFalse(self.vault.exists())
        self.assertEqual(before, contents(self.home))
        self.assertIn("stored_items", maintenance.diagnose(self.home, self.thread))

    def test_external_segment_and_archived_compressed_fork(self) -> None:
        archive = self.home / "archived_sessions"
        archive.mkdir()
        other = self.fixture.other
        segment = self.fixture.header(other, uid(), None, 7)
        raw = self.fork_header(
            history_base={
                "thread_id": self.fixture.keys[1],
                "end_byte_offset": 5,
                "end_ordinal_exclusive": 9,
            }
        )
        segment.write_bytes(raw)
        with self.assertRaisesRegex(Refusal, "depends"):
            self.plan()
        segment.unlink()
        compressed = archive / (segment.name + ".zst")
        z = zstandard.ZstdCompressor()
        compressed.write_bytes(z.compress(raw[:15]) + z.compress(raw[15:]))
        with self.assertRaisesRegex(Refusal, "depends"):
            self.plan()
        compressed.write_bytes(z.compress(self.fork_header() + b"not a JSON body\n"))
        self.assertIn("confirmation", self.plan())
        compressed.write_bytes(b"incomplete")
        with self.assertRaisesRegex(Refusal, "header"):
            self.plan()

    def test_flat_archived_attached_fork_uses_earlier_cut(self) -> None:
        link = self.fixture.reference()
        self.fixture.append(5)
        self.assertLess(link["end_byte_offset"], self.fixture.reference()["end_byte_offset"])
        child = self.fixture.unrelated
        archive = self.home / "archived_sessions" / child.name
        archive.parent.mkdir()
        child.rename(archive)
        with closing(sqlite3.connect(self.home / STATE)) as db, db:
            db.execute("ALTER TABLE threads ADD COLUMN attached_thread_parent_id TEXT")
            db.execute(
                "UPDATE threads SET archived=1,rollout_path=?,attached_thread_parent_id=? WHERE id=?",
                (str(archive), self.thread, self.fixture.other),
            )
        with self.assertRaisesRegex(Refusal, "depends"):
            self.plan()
        archive.write_bytes(
            self.fork_header(
                forked_from_id=self.thread,
                attached_thread=True,
                history_base=link,
                forked_from_ordinal_exclusive=link["end_ordinal_exclusive"],
            )
        )
        with self.assertRaisesRegex(Refusal, "depends"):
            self.plan()

    def test_malformed_or_legacy_dependency_is_not_ignored(self) -> None:
        cases: list[Json] = [
            dict(forked_from_id=self.thread),
            dict(forked_from=self.fixture.keys[-1]),
            dict(history_base={"thread_id": self.thread}),
            dict(history_base={"unknown": self.thread}),
            dict(forked_from_id=[self.thread]),
        ]
        for refs in cases:
            self.fixture.unrelated.write_bytes(self.fork_header(**refs))
            with self.assertRaises(Refusal):
                self.plan()

    def test_new_fork_between_plan_and_apply(self) -> None:
        code = self.plan()["confirmation"]
        self.fixture.unrelated.write_bytes(self.fork_header(forked_from_id=self.thread))
        before = contents(self.home)
        with self.assertRaisesRegex(Refusal, "depends"):
            maintenance.run(self.home, self.thread, self.vault, "clean", confirmation=code)
        self.assertEqual(before, contents(self.home))
        self.assertFalse(self.vault.exists())

    def test_dependencies_checked_between_index_patch_and_file_swap(self) -> None:
        apply_rows = indexes.apply_rows

        def add_fork(db: sqlite3.Connection, *a: Any, **kw: Any) -> None:
            apply_rows(db, *a, **kw)
            if Path(db.execute("PRAGMA database_list").fetchone()[2]) == self.home / HISTORY:
                self.fixture.unrelated.write_bytes(self.fork_header(forked_from_id=self.thread))

        with (
            patch.object(indexes, "apply_rows", add_fork),
            self.assertRaisesRegex(Refusal, "interrupted"),
        ):
            self.execute()
        self.assertTrue(vault.batches(self.vault, self.home, self.thread)["pending"])
        for path in self.fixture.paths:
            self.assertEqual(path.read_bytes(), self.initial[0][path.name])
        self.assertEqual(observe(self.home)[1], self.initial[1])
        before = contents(self.home)
        recovered = self.execute("recover")
        self.assertEqual(recovered["projection_patches"], 0)
        self.assertEqual(contents(self.home), before)
        self.assertFalse(vault.batches(self.vault, self.home, self.thread)["pending"])

    def test_ignore_unrelated_jsonl_and_backups_but_require_registered_rollouts(self) -> None:
        child = self.fixture.unrelated
        notes = child.with_name("notes.jsonl")
        notes.write_bytes(b"private\n")
        child.with_suffix(".jsonl.bak").write_bytes(b"backup\n")
        self.assertIn("confirmation", self.plan())
        self.fixture.register(self.fixture.other, notes)
        with self.assertRaisesRegex(Refusal, "dependencies"):
            self.plan()

    def test_state_only_change_before_swap_and_unverified_recovery(self) -> None:
        apply_rows = indexes.apply_rows

        def state_change(db: sqlite3.Connection, *a: Any, **kw: Any) -> None:
            apply_rows(db, *a, **kw)
            if Path(db.execute("PRAGMA database_list").fetchone()[2]) == self.home / HISTORY:
                with closing(sqlite3.connect(self.home / STATE)) as state, state:
                    state.execute("ALTER TABLE threads ADD COLUMN forked_from_id TEXT")
                    state.execute(
                        "UPDATE threads SET forked_from_id=? WHERE id=?",
                        (self.thread, self.fixture.other),
                    )

        with (
            patch.object(indexes, "apply_rows", state_change),
            self.assertRaisesRegex(Refusal, "interrupted"),
        ):
            self.execute()
        self.assertEqual(observe(self.home), self.initial)
        self.assertEqual(self.plan("recover")["projection_patches"], 0)
        with closing(sqlite3.connect(self.home / HISTORY)) as db, db:
            db.execute("UPDATE thread_items SET created_at_ms=8 WHERE thread_id=?", (self.thread,))
        with self.assertRaisesRegex(Refusal, "depends"):
            self.plan("recover")
        self.assertTrue(vault.batches(self.vault, self.home, self.thread)["pending"])

    def test_state_sidecar_appears_before_final_journal_update(self) -> None:
        verify = maintenance.verify_written
        calls = 0

        def late(*args: Any) -> None:
            nonlocal calls
            verify(*args)
            calls += 1
            if calls == 2:
                (self.home / (STATE + "-wal")).touch()

        with (
            patch.object(maintenance, "verify_written", late),
            self.assertRaisesRegex(Refusal, "interrupted"),
        ):
            self.execute()
        self.assertEqual(calls, 2)
        self.assertTrue(vault.batches(self.vault, self.home, self.thread)["pending"])

    def test_new_fork_after_clean_blocks_rollback(self) -> None:
        self.execute()
        code = self.plan("rollback")["confirmation"]
        self.fixture.unrelated.write_bytes(
            self.fork_header(forked_from_id=self.thread, history_base=self.fixture.reference())
        )
        before = contents(self.root)
        with self.assertRaisesRegex(Refusal, "depends"):
            self.plan("rollback")
        with self.assertRaisesRegex(Refusal, "depends"):
            maintenance.run(self.home, self.thread, self.vault, "rollback", confirmation=code)
        self.assertEqual(contents(self.root), before)

    def test_recovery_requires_exact_restored_fork_boundary(self) -> None:
        original = self.fixture.reference()
        update = vault.update

        def fail(path: Path, home: Path, old: Json, new: Json) -> None:
            if old["pending"] and not new["pending"]:
                raise OSError("injected")
            update(path, home, old, new)

        with patch.object(vault, "update", fail), self.assertRaisesRegex(Refusal, "interrupted"):
            self.execute()
        changed = self.fixture.reference()
        self.assertNotEqual(original["end_byte_offset"], changed["end_byte_offset"])
        child = self.fixture.unrelated
        for link in (changed, dict(original, end_ordinal_exclusive=True)):
            child.write_bytes(self.fork_header(forked_from_id=self.thread, history_base=link))
            with self.assertRaisesRegex(Refusal, "depends"):
                self.plan("recover")
        body = self.fork_header(forked_from_id=self.thread, history_base=original)
        child.write_bytes(body)
        self.execute("recover")
        self.assertEqual(child.read_bytes(), body)
        self.assertEqual(self.fixture.reference(), original)
        self.assertEqual(observe(self.home)[1], self.initial[1])

    def test_stale_plan_and_no_space(self) -> None:
        code = self.plan()["confirmation"]
        self.fixture.append(8)
        with self.assertRaisesRegex(Refusal, "stale"):
            maintenance.run(self.home, self.thread, self.vault, "clean", confirmation=code)
        with (
            patch.object(storage.shutil, "disk_usage", return_value=argparse.Namespace(free=0)),
            self.assertRaises(Refusal),
        ):
            self.plan()
        self.assertFalse(self.vault.exists())

    def test_reject_links_and_vault_overlap(self) -> None:
        for path in (self.home, self.root, self.home / "inside"):
            with self.assertRaises(Refusal):
                maintenance.run(self.home, self.thread, path, "clean")
        os.link(self.active, self.root / "alias")
        with self.assertRaises(Refusal):
            self.plan()

    def test_private_error_and_invalid_id(self) -> None:
        result, text = self.invoke("diagnose", "../invalid", "--json")
        self.assertEqual(result, 1)
        self.assertNotIn("invalid", text)
        self.active.write_bytes(b'{"private sample"')
        result, text = self.invoke("diagnose", self.thread, "--json")
        self.assertEqual(result, 1)
        self.assertNotIn("private sample", text)

    def test_crash_clean_and_rollback(self) -> None:
        for action in ("clean", "rollback"):
            root = self.root / action[0]
            root.mkdir()
            home, directory = root / "home", root / "vault"
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(Path(__file__).with_name("interrupt.py")),
                    str(root),
                    action,
                ],
                capture_output=True,
                timeout=40,
            )
            self.assertEqual(result.returncode, 73, result.stderr[-500:])
            state = json.loads((root / "before.json").read_bytes())
            args = (home, state["thread"], directory)
            with self.assertRaises(Refusal):
                maintenance.run(*args, "clean")
            code = maintenance.run(*args, "recover")["confirmation"]
            maintenance.run(*args, "recover", confirmation=code)
            files, tables = observe(home)
            self.assertEqual({k: storage.digest(v) for k, v in files.items()}, state["files"])
            self.assertEqual(storage.digest(storage.pack(tables)), state["tables"])
            if action == "rollback":
                code = maintenance.run(*args, "rollback")["confirmation"]
                maintenance.run(*args, "rollback", confirmation=code)
                self.assertEqual(storage.digest(storage.pack(observe(home)[1])), state["initial"])

    def test_committed_db_pending_ledger(self) -> None:
        update = vault.update

        def fail(path: Path, home: Path, old: Json, new: Json) -> None:
            if old["pending"] and not new["pending"]:
                raise OSError("injected")
            update(path, home, old, new)

        with patch.object(vault, "update", fail), self.assertRaises(Refusal):
            self.execute(policy=Policy.USER)
        self.execute("recover")
        self.assertEqual(observe(self.home), self.initial)


class ProcessTest(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows process inventory")
    def test_process_names_and_lock(self) -> None:
        for name in ("Codex.exe", "codex-app-server.exe", "ChatGPT.exe", "OpenAI Codex.exe", ""):
            listing = f'"tasklist.exe","42"\n"{name}","43"' if name else ""
            with (
                patch.object(
                    storage.subprocess,
                    "run",
                    return_value=argparse.Namespace(stdout=listing.encode(), returncode=0),
                ),
                self.assertRaises(Refusal),
            ):
                storage.offline()
        with (
            simulate(),
            storage.exclusive(),
            self.assertRaises(Refusal),
            storage.exclusive(),
        ):
            self.fail()

    @unittest.skipIf(os.name == "nt", "Read-only platforms")
    def test_no_live_writes(self) -> None:
        with self.assertRaises(Refusal):
            storage.offline()
