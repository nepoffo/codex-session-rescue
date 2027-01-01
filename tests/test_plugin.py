"""Black-box stdio tests and deterministic concurrent-change checks on synthetic stores."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import zstandard
from demo import STATE, TRANSCRIPT, Fixture, audio, decode, image, uid

from codex_session_rescue import (
    __version__,
    inspection,
    maintenance,
    mcp,
    segments,
    storage,
    titles,
)
from codex_session_rescue.media import Policy
from codex_session_rescue.storage import Json

ROOT = Path(__file__).resolve().parents[1]
INIT: Json = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def rpc(number: int, method: str, **params: object) -> Json:
    return {"jsonrpc": "2.0", "id": number, "method": method, "params": params}


def call(request_id: int, name: str, **args: object) -> Json:
    return rpc(request_id, "tools/call", name=name, arguments=args)


def snapshot(root: Path) -> dict[Path, tuple[int, str]]:
    return {
        p.relative_to(root): (p.stat().st_mtime_ns, storage.checksum(p))
        for p in root.rglob("*")
        if p.is_file()
    }


class PluginTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="mcp-"))).resolve()
        self.home = self.temp / "synthetic-store"
        self.sample = Fixture(self.home)
        # Two distinct sessions may share the same display title.
        with closing(sqlite3.connect(self.home / STATE)) as db, db:
            db.execute("UPDATE threads SET title='Editing notes'")
        self.alias = next(iter(inspection.aliases({self.sample.thread: []})))
        self.env = dict(
            os.environ,
            HOME=str(self.temp),
            USERPROFILE=str(self.temp),
            CODEX_HOME=str(self.temp / "unused"),
            PYTHONNOUSERSITE="1",
            PYTHONPATH=str(Path(inspection.__file__).resolve().parents[1]),
            CODEX_SESSION_RESCUE_HOME=str(self.home),
            CODEX_SESSION_RESCUE_HIDE_TITLES="",
            SAMPLE_PRIVATE="private-sentinel",
        )
        (self.home / "auth.json").write_text("private-sentinel")
        self.cache = self.temp / "cache"
        self.cache.mkdir()

    def exchange(self, *requests: Json | bytes) -> list[Json]:
        data = b"".join((r if isinstance(r, bytes) else storage.pack(r)) + b"\n" for r in requests)
        before = snapshot(self.home)
        result = subprocess.run(
            [sys.executable, "-P", "-B", "-m", "codex_session_rescue.mcp"],
            input=data,
            capture_output=True,
            env=self.env,
            cwd=self.cache,
            timeout=20,
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        self.assertEqual(snapshot(self.home), before)
        self.assertFalse((self.temp / "unused").exists())
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        for row in replies:
            text = json.dumps(row, ensure_ascii=False)
            for word in (
                self.home.name,
                self.temp.name,
                self.sample.other,
                *self.sample.keys,
                TRANSCRIPT,
                "sample.png",
                "data:image",
                "data:audio",
                "Ready.",
                "private-sentinel",
                "Synthetic",
                "CODEX_SESSION_RESCUE_HOME",
                "Traceback",
            ):
                self.assertNotIn(word, text)
            if "content" in row.get("result", {}):
                payload = row["result"]
                body = json.loads(payload["content"][0]["text"])
                if "structuredContent" in payload:
                    self.assertEqual(body, payload["structuredContent"])
                self.assertFalse(
                    {"confirmation", "thread", "home", "path", "title", "rollout_path"}
                    & body.keys()
                )
        return replies

    def test_release_versions(self) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        version = project["version"]
        self.assertEqual(__version__, version)
        cli = subprocess.run(
            [sys.executable, "-P", "-B", "-m", "codex_session_rescue", "--version"],
            env=self.env,
            cwd=self.cache,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        self.assertEqual(cli.stdout.strip(), version)
        base, _, beta = version.partition("b")
        product = f"{base}-beta.{beta}" if beta else base
        self.assertEqual(mcp.VERSION, product)
        # PE revisions advance independently from the Python prerelease number.
        published_beta = (0, 2, 0, 1)
        numeric_versions: list[tuple[int, ...]] = []
        for source in ("Setup.cs", "Launcher.cs"):
            with self.subTest(source=source):
                code = (ROOT / "installer" / "windows" / source).read_text(encoding="utf-8")
                self.assertIn(f'AssemblyInformationalVersion("{product}")', code)
                for field in ("AssemblyVersion", "AssemblyFileVersion"):
                    values = re.findall(
                        rf'\[assembly: {field}\("([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)"\)\]', code
                    )
                    self.assertEqual(len(values), 1)
                    numeric = tuple(map(int, values[0].split(".")))
                    self.assertEqual(numeric[:3], tuple(map(int, base.split("."))))
                    self.assertGreater(numeric, published_beta)
                    numeric_versions.append(numeric)
        self.assertEqual(len(set(numeric_versions)), 1)

    def test_host_contract_and_previews(self) -> None:
        before = snapshot(self.home)
        replies = self.exchange(
            INIT,
            READY,
            rpc(2, "tools/list"),
            call(3, "list_sessions", limit=1),
            call(4, "diagnose_session", alias=self.alias),
            call(5, "preview_cleanup", alias=self.alias),
            call(6, "preview_cleanup", alias=self.alias, policy="include-user"),
            call(7, "list_sessions", offset=1, sort="largest", limit=1),
        )
        self.assertEqual([r["id"] for r in replies], list(range(1, 8)))
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(replies[0]["result"]["serverInfo"]["version"], mcp.VERSION)
        tools = replies[1]["result"]["tools"]
        self.assertEqual(
            {t["name"] for t in tools}, {"list_sessions", "diagnose_session", "preview_cleanup"}
        )
        for t in tools:
            self.assertTrue(t["annotations"]["readOnlyHint"])
            self.assertFalse(t["annotations"]["openWorldHint"])
            self.assertFalse(t["inputSchema"]["additionalProperties"])
        page, diagnosis, tools_only, including, second = [
            r["result"]["structuredContent"] for r in replies[2:]
        ]
        self.assertEqual(page["sessions"][0]["alias"], self.alias)
        for result in (diagnosis, tools_only, including):
            self.assertEqual(result["write_status"], "unchecked")
            self.assertEqual(result["write_blockers"], [])
        self.assertEqual(page["next_offset"], 1)
        self.assertNotEqual(second["sessions"][0]["alias"], self.alias)
        self.assertEqual(page["sessions"][0]["title"], "Editing notes")
        self.assertEqual(second["sessions"][0]["title"], "Editing notes")
        self.assertEqual(second["sessions"][0]["number"], 2)
        self.assertIsNone(second["next_offset"])
        baseline = maintenance.diagnose(self.home, self.sample.thread)
        for key in (
            "disk_bytes",
            "linked_bytes",
            "decoded_bytes",
            "stored_items",
            "active_estimate",
        ):
            self.assertEqual(diagnosis[key], baseline[key])
        for report, policy in ((tools_only, Policy.TOOLS), (including, Policy.USER)):
            plan = maintenance.run(
                self.home, self.sample.thread, self.temp / "vault", "clean", policy=policy
            )
            self.assertEqual(plan["active_after"], report["active_after"])
            self.assertEqual(report["keeps_user_attachments"], policy == Policy.TOOLS)
            self.assertGreater(report["decoded_record_savings"], 0)
            self.assertEqual(report["changes"]["transcripts_preserved"], 3)
        self.assertEqual(tools_only["active_after"]["user_image"], 1)
        self.assertNotIn("user_image", including["active_after"])
        self.assertGreater(
            including["decoded_record_savings"], tools_only["decoded_record_savings"]
        )
        self.assertEqual(snapshot(self.home), before)
        self.assertFalse((self.temp / "vault").exists())

    def test_numbered_choice_and_default_titles(self) -> None:
        # Only a selected page's current labels may leave the server.
        index = self.home / "session_index.jsonl"
        index.write_bytes(
            storage.pack({"id": self.sample.thread, "thread_name": "private-sentinel"})
            + b"\n"
            + storage.pack({"id": self.sample.other, "thread_name": "private-sentinel"})
            + b"\n"
            + storage.pack(
                {
                    "id": self.sample.thread,
                    "thread_name": "剪辑\n  转场讨论",
                    "summary": "private-sentinel",
                }
            )
            + b"\n"
            + b'{"incomplete":'
        )
        rows = self.exchange(
            INIT,
            READY,
            rpc(2, "tools/list"),
            call(3, "list_sessions", limit=1),
            call(4, "list_sessions", include_titles=True, limit=1),
            call(5, "diagnose_session", number=1),
            call(6, "preview_cleanup", number=1, policy="tools"),
            call(7, "preview_cleanup", number=1, policy="include-user"),
            call(8, "list_sessions", limit=1, include_titles=False),
        )
        schema = next(t for t in rows[1]["result"]["tools"] if t["name"] == "list_sessions")
        self.assertIs(schema["inputSchema"]["properties"]["include_titles"]["default"], True)
        named, explicit, diagnosis, kept, removed, hidden = [
            row["result"]["structuredContent"] for row in rows[2:]
        ]
        self.assertEqual(named, explicit)
        self.assertTrue(named["titles_included"])
        self.assertFalse(hidden["titles_included"])
        self.assertNotIn("title", hidden["sessions"][0])
        self.assertEqual(named["sessions"][0], {**hidden["sessions"][0], "title": "剪辑 转场讨论"})
        self.assertEqual(named["sessions"][0]["number"], 1)
        self.assertEqual(set(diagnosis["preview_options"]), {"0", "1", "2", "3"})
        for report in (diagnosis, kept, removed):
            self.assertEqual(report["alias"], self.alias)
            self.assertNotIn("转场讨论", json.dumps(report, ensure_ascii=False))
        self.assertTrue(kept["keeps_user_attachments"])
        self.assertFalse(removed["keeps_user_attachments"])

    def test_title_source_fallback_and_read_only_wal(self) -> None:
        with closing(sqlite3.connect(self.home / STATE, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                "UPDATE threads SET title=? WHERE id=?", ("Animation review", self.sample.thread)
            )
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute(
                "UPDATE threads SET title='private-sentinel' WHERE id=?", (self.sample.other,)
            )
            row = self.exchange(
                INIT, READY, call(2, "list_sessions", include_titles=True, limit=1)
            )[-1]
            self.assertEqual(
                row["result"]["structuredContent"]["sessions"][0]["title"], "Animation review"
            )
        (self.home / STATE).write_bytes(b"private-sentinel")
        row = self.exchange(INIT, READY, call(2, "list_sessions", include_titles=True, limit=1))[-1]
        self.assertIsNone(row["result"]["structuredContent"]["sessions"][0]["title"])

    def test_privacy_mode_never_reads_titles(self) -> None:
        (self.home / "session_index.jsonl").write_bytes(
            storage.pack({"id": self.sample.thread, "thread_name": "private-sentinel"}) + b"\n"
        )
        self.env[inspection.HIDE_TITLES_VARIABLE] = "1"
        rows = self.exchange(
            INIT,
            READY,
            call(2, "list_sessions"),
            call(3, "list_sessions", include_titles=True),
            call(4, "diagnose_session", number=1),
        )
        for reply in rows[1:3]:
            page = reply["result"]["structuredContent"]
            self.assertFalse(page["titles_included"])
            self.assertTrue(all("title" not in row for row in page["sessions"]))
        self.assertFalse(rows[-1]["result"]["isError"])
        with (
            patch.dict(os.environ, self.env),
            patch.object(titles, "lookup", side_effect=AssertionError),
        ):
            reader = inspection.Reader()
            reader.sessions("recent", 10, 0)
            reader.sessions("largest", 10, 0, include_titles=True)
            os.environ[inspection.HIDE_TITLES_VARIABLE] = "0"
            reader.sessions("largest", 10, 0, include_titles=False)

    def test_hide_titles_then_restore_on_a_new_listing(self) -> None:
        rows = self.exchange(
            INIT, READY, call(2, "list_sessions", include_titles=False), call(3, "list_sessions")
        )
        self.assertNotIn("Editing notes", json.dumps(rows[1]))
        self.assertEqual(
            rows[2]["result"]["structuredContent"]["sessions"][0]["title"], "Editing notes"
        )

    def test_default_listing_scrubs_sensitive_title_fragments(self) -> None:
        index = self.home / "session_index.jsonl"
        for value in (
            "Review " + self.sample.thread + " data:image/png;base64,private-sentinel",
            "Review " + str(self.home / "private-sentinel"),
            "Review https://example.invalid/private-sentinel",
            "Review\u202e" + "x " * 50 + "private-sentinel",
        ):
            index.write_bytes(
                storage.pack({"id": self.sample.thread, "thread_name": value}) + b"\n"
            )
            result = self.exchange(INIT, READY, call(2, "list_sessions", limit=1))[-1]
            title = result["result"]["structuredContent"]["sessions"][0]["title"]
            self.assertTrue(title.startswith("Review"))
            self.assertNotIn("\u202e", title)
            self.assertLessEqual(len(title), 64)
        os.link(index, self.temp / "linked")
        (self.home / STATE).unlink()
        row = self.exchange(INIT, READY, call(2, "list_sessions", include_titles=True, limit=1))[-1]
        self.assertIsNone(row["result"]["structuredContent"]["sessions"][0]["title"])

    def test_mixed_old_versions_preview_without_enabling_writes(self) -> None:
        # Equal-length version edits preserve parent offsets in the synthetic chain.
        root = self.sample.paths[0]
        raw = decode(root).replace(b"0.180.0-alpha.5", b"0.173.0-alpha.4")
        root.write_bytes(zstandard.ZstdCompressor().compress(raw))
        tail = self.sample.paths[-1]
        tail.write_bytes(
            tail.read_bytes().replace(b"0.180.0-alpha.5", b"0.178.0-alpha.5")
            + storage.pack(
                {"type": "inter_agent_communication_metadata", "payload": {"trigger_turn": False}}
            )
            + b"\n"
        )
        rows = self.exchange(
            INIT,
            READY,
            call(2, "list_sessions"),
            call(3, "diagnose_session", number=1),
            call(4, "preview_cleanup", number=1),
            call(5, "preview_cleanup", number=1, policy="include-user"),
        )
        diagnosis, tools, user = [r["result"]["structuredContent"] for r in rows[2:]]
        for report in (diagnosis, tools, user):
            self.assertEqual(report["write_status"], "blocked")
            self.assertEqual(report["write_blockers"], ["client_version"])
        self.assertEqual(tools["changes"]["tool_image"], diagnosis["stored_items"]["tool_image"])
        self.assertNotIn("user_image", tools["changes"])
        self.assertGreater(user["decoded_record_savings"], tools["decoded_record_savings"])
        self.assertEqual(tools["active_after"]["user_image"], 1)
        self.assertNotIn("user_image", user["active_after"])
        self.assertNotIn("CLI plan", user["next_step"])
        with self.assertRaisesRegex(storage.Refusal, "Unsupported client"):
            maintenance.run(self.home, self.sample.thread, self.temp / "vault", "clean")
        self.assertFalse((self.temp / "vault").exists())

    def _child_records(self) -> list[Json]:
        parent = uid()
        child = self.sample.other
        common = {"history_mode": "paginated", "session_id": parent}

        def output() -> Json:
            return {
                "type": "response_item",
                "payload": {"type": "function_call_output", "output": [image()]},
            }

        return [
            {
                "type": "session_meta",
                "payload": {
                    **common,
                    "id": child,
                    "parent_thread_id": parent,
                    "forked_from_id": parent,
                    "subagent_history_start_ordinal": 3,
                    "cli_version": "0.163.0-alpha.11.2",
                },
            },
            {
                "type": "session_meta",
                "payload": {**common, "id": parent, "cli_version": "0.163.0-alpha.10.2"},
            },
            output(),
            {"type": "event_msg", "payload": {"type": "thread_settings_applied"}},
            {"type": "inter_agent_communication_metadata", "payload": {"trigger_turn": True}},
            output(),
        ]

    def test_embedded_parent_needs_offline_edge_validation(self) -> None:
        records = self._child_records()
        path = self.sample.unrelated
        raw = b"".join(storage.pack(r) + b"\n" for r in records)
        path = path.rename(path.with_suffix(".jsonl.zst"))
        path.write_bytes(zstandard.ZstdCompressor().compress(raw))
        self.sample.register(self.sample.other, path)
        replies = self.exchange(
            INIT,
            READY,
            call(2, "list_sessions", include_titles=False),
            call(3, "diagnose_session", number=2),
            call(4, "preview_cleanup", number=2),
            call(5, "preview_cleanup", number=2, policy="include-user"),
        )
        diagnosis, tools, user = [r["result"]["structuredContent"] for r in replies[2:]]
        for report in (diagnosis, tools, user):
            self.assertEqual(report["write_status"], "unchecked")
            self.assertEqual(report["write_blockers"], [])
            self.assertIn("copied parent", report["history_scope"])
            self.assertEqual(report["stored_items"]["tool_image"], 2)
        self.assertEqual(tools["changes"]["tool_image"], 2)
        self.assertEqual(tools["decoded_record_savings"], user["decoded_record_savings"])
        with self.assertRaises(storage.Refusal):
            maintenance.run(self.home, self.sample.other, self.temp / "vault", "clean")

    def test_unverified_embedded_parent_or_boundary_rejected(self) -> None:
        path = self.sample.unrelated
        with patch.dict(os.environ, self.env):
            for field, value, index in (
                ("id", uid(), 1),
                ("session_id", uid(), 1),
                ("parent_thread_id", uid(), 0),
                ("history_base", {}, 1),
                ("subagent_history_start_ordinal", 2, 0),
                ("subagent_history_start_ordinal", 42, 0),
                ("subagent_history_start_ordinal", True, 0),
            ):
                with self.subTest(field=field, index=index):
                    rows = self._child_records()
                    rows[index]["payload"][field] = value
                    path.write_bytes(b"".join(storage.pack(r) + b"\n" for r in rows))
                    reader = inspection.Reader()
                    alias = reader.sessions("largest", 10, 0)["sessions"][-1]["alias"]
                    with self.assertRaisesRegex(inspection.Unavailable, "unsupported_history"):
                        reader.inspect(alias, Policy.TOOLS)

    def test_agent_metadata_schema_and_unknown_rows_fail_closed(self) -> None:
        path = self.sample.paths[-1]
        original = path.read_bytes()
        label = "inter_agent_communication_metadata"
        cases: list[tuple[str, Json]] = [
            (label, {"trigger_turn": True}),
            (label, {"trigger_turn": 1}),
            (label, {"trigger_turn": True, "extra": "private-sentinel"}),
            ("private-sentinel", {}),
        ]
        for kind, payload in cases:
            with self.subTest(kind=kind, payload=payload):
                path.write_bytes(
                    original + storage.pack({"type": kind, "payload": payload}) + b"\n"
                )
                rows = self.exchange(
                    INIT,
                    READY,
                    call(2, "list_sessions"),
                    call(3, "diagnose_session", number=1),
                    call(4, "preview_cleanup", number=1),
                )
                diagnosis = rows[2]["result"]["structuredContent"]
                preview = rows[3]["result"]["structuredContent"]
                if len(payload) == 1 and payload.get("trigger_turn") is True:
                    self.assertEqual(preview["write_status"], "unchecked")
                    self.assertEqual(preview["write_blockers"], [])
                    self.assertGreater(preview["decoded_record_savings"], 0)
                    self.assertIn(
                        "confirmation",
                        maintenance.run(
                            self.home, self.sample.thread, self.temp / "vault", "clean"
                        ),
                    )
                    continue
                else:
                    self.assertEqual(diagnosis["write_status"], "blocked")
                    self.assertEqual(diagnosis["preview_blocker"], "record_type")
                    self.assertNotIn("preview_options", diagnosis)
                    self.assertEqual(preview["error"], "unsupported_history")
                    self.assertEqual(preview["reason"], "record_type")
                with self.assertRaisesRegex(storage.Refusal, "Unknown top-level"):
                    maintenance.run(self.home, self.sample.thread, self.temp / "vault", "clean")

    def test_last_page_numbers_and_retry_with_another_session(self) -> None:
        path = self.sample.paths[-1]
        path.write_bytes(path.read_bytes().replace(b"0.180.0-alpha.5", b"9.999.0-alpha.9"))
        rows = self.exchange(
            INIT,
            READY,
            call(2, "list_sessions"),
            call(3, "diagnose_session", number=1),
            call(4, "preview_cleanup", number=1),
            call(5, "diagnose_session", number=2),
            call(6, "list_sessions", offset=1, limit=1),
            call(7, "diagnose_session", number=1),
            call(8, "diagnose_session", number=2),
        )
        page, first, error, other, next_page, stale, reselected = [
            r["result"]["structuredContent"] for r in rows[1:]
        ]
        self.assertEqual(first["alias"], self.alias)
        self.assertEqual(error["error"], "unsupported_history")
        self.assertEqual(error["reason"], "client_version")
        self.assertEqual(first["preview_blocker"], "client_version")
        self.assertIn("another", error["message"])
        self.assertEqual(other["alias"], page["sessions"][1]["alias"])
        self.assertEqual(next_page["sessions"][0]["number"], 2)
        self.assertEqual(stale["error"], "list_first")
        self.assertEqual(reselected["alias"], other["alias"])

    def test_reject_extra_fields_paths_commands_and_writes(self) -> None:
        requests = [call(2, "diagnose_session", alias=self.alias)]
        requests.extend(
            call(i, name, alias=self.alias)
            for i, name in enumerate(
                ("apply", "rollback", "recover", "exec", "local_id", "private-sentinel"), 3
            )
        )
        requests.extend(
            [
                call(9, "list_sessions", home=str(self.home)),
                call(10, "list_sessions", limit=True),
                call(11, "list_sessions", offset=-1),
                call(12, "preview_cleanup", alias=self.sample.thread),
                call(13, "preview_cleanup", alias=self.alias, policy="private-sentinel"),
                call(14, "diagnose_session", alias="../private-sentinel"),
                call(15, "preview_cleanup", alias=self.alias, confirm="private-sentinel"),
                call(16, "diagnose_session", alias=self.alias, path=str(self.sample.paths[0])),
                call(17, "list_sessions", sort="private-sentinel"),
                call(18, "list_sessions", limit=21),
                call(19, "preview_cleanup", alias=self.alias, command="private-sentinel"),
                call(20, "list_sessions", include_titles="yes"),
                call(21, "list_sessions", include_titles=1),
                call(22, "diagnose_session", number=True),
                call(23, "diagnose_session", number=0),
                call(24, "diagnose_session", number=1, alias=self.alias),
                call(25, "diagnose_session", number=1, include_titles=True),
                call(26, "preview_cleanup", number="1"),
                call(27, "preview_cleanup", number=1, policy="all"),
                call(28, "preview_cleanup"),
            ]
        )
        replies = self.exchange(INIT, READY, *requests)
        self.assertEqual(len(replies), len(requests) + 1)
        for row in replies[1:]:
            self.assertTrue(row["result"]["isError"])
            self.assertEqual(set(row["result"]["structuredContent"]), {"error", "message"})

    def test_missing_root_never_uses_client_home_or_cwd(self) -> None:
        self.env.pop(inspection.ROOT_VARIABLE)
        self.env["CODEX_HOME"] = str(self.home)
        self.cache = self.home
        for value in (None, ".", "relative"):
            if value is not None:
                self.env[inspection.ROOT_VARIABLE] = value
            reply = self.exchange(INIT, READY, call(2, "list_sessions"))[-1]
            self.assertEqual(
                reply["result"]["structuredContent"]["error"], "configuration_required"
            )

    def test_protocol_errors_and_legacy_client(self) -> None:
        legacy = {**INIT, "params": {**INIT["params"], "protocolVersion": "2025-03-26"}}
        rows = self.exchange(
            rpc(0, "tools/list"),
            b"{private-sentinel",
            legacy,
            READY,
            rpc(2, "private-sentinel"),
            rpc(3, "ping"),
            call(4, "list_sessions"),
        )
        self.assertEqual([rows[i]["error"]["code"] for i in (0, 1, 3)], [-32002, -32700, -32601])
        self.assertEqual(rows[4]["result"], {})
        self.assertEqual(rows[2]["result"]["protocolVersion"], "2025-03-26")
        self.assertFalse(rows[-1]["result"]["isError"])
        self.assertNotIn("structuredContent", rows[-1]["result"])

    def test_incomplete_and_corrupt_history_errors_are_private(self) -> None:
        path = self.sample.paths[-1]
        original = path.read_bytes()
        for data in (
            original + b'{"secret":"private-sentinel"',
            original.replace(b'"session_meta"', b'"private-sentinel"'),
        ):
            path.write_bytes(data)
            reply = self.exchange(
                INIT, READY, call(2, "list_sessions"), call(3, "preview_cleanup", alias=self.alias)
            )[-1]
            self.assertTrue(reply["result"]["isError"])
        path.write_bytes(original)
        compressed = self.sample.paths[0]
        compressed.write_bytes(compressed.read_bytes()[:-1])
        reply = self.exchange(
            INIT, READY, call(2, "list_sessions"), call(3, "diagnose_session", alias=self.alias)
        )[-1]
        self.assertTrue(reply["result"]["isError"])

    def test_mutation_after_listing_and_during_preview(self) -> None:
        reader = inspection.Reader()
        original = segments.analyze

        def append(
            paths: segments.Paths, layouts: list[segments.Layout], *, preview: Policy
        ) -> Json:
            report = original(paths, layouts, preview=preview)
            self.sample.append(9)
            return report

        with patch.dict(os.environ, self.env):
            reader.sessions("recent", 10, 0)
            self.sample.append(8)
            with self.assertRaisesRegex(inspection.Unavailable, "session_changed"):
                reader.inspect(self.alias)
            reader.sessions("largest", 10, 0)
            with (
                patch.object(segments, "analyze", append),
                self.assertRaisesRegex(inspection.Unavailable, "session_changed"),
            ):
                reader.inspect(self.alias, Policy.TOOLS)
            with self.assertRaisesRegex(inspection.Unavailable, "list_first"):
                reader.inspect(self.alias)
            reader.sessions("largest", 10, 0)
            self.assertGreater(reader.inspect(self.alias)["segments"], 0)

    def test_missing_last_segment_invalidates_selection(self) -> None:
        reader = inspection.Reader()
        with patch.dict(os.environ, self.env):
            alias = reader.sessions("largest", 10, 0)["sessions"][-1]["alias"]
            reader.inspect(alias)
            self.sample.unrelated.unlink()
            with self.assertRaisesRegex(inspection.Unavailable, "session_changed"):
                reader.inspect(alias, Policy.TOOLS)
            with self.assertRaisesRegex(inspection.Unavailable, "list_first"):
                reader.inspect(alias)

    def test_same_size_and_mtime_edit_requires_relisting(self) -> None:
        reader = inspection.Reader()
        with patch.dict(os.environ, self.env):
            reader.sessions("largest", 10, 0)
            reader.inspect(self.alias)
            path = self.sample.paths[-1]
            original = path.read_bytes()
            modified = original.replace(b"Ready.", b"Later.")
            self.assertNotEqual(original, modified)
            before = path.stat()
            path.write_bytes(modified)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            self.assertEqual(storage.stamp(path)[:2], [before.st_size, before.st_mtime_ns])
            with self.assertRaisesRegex(inspection.Unavailable, "session_changed"):
                reader.inspect(self.alias, Policy.USER)
            with self.assertRaisesRegex(inspection.Unavailable, "list_first"):
                reader.inspect(self.alias)
            reader.sessions("largest", 10, 0)
            self.assertEqual(reader.inspect(self.alias, Policy.USER)["policy"], "include-user")

    def test_user_transcript_rejected_by_both_preview_and_rewrite(self) -> None:
        fixture = Fixture(self.temp / "one", simple=True)
        path = fixture.paths[0]
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        snap = next(row["payload"] for row in rows if row["type"] == "compacted")
        user = snap["replacement_history"][0]
        self.assertEqual(user["role"], "user")
        user["content"].append(audio())
        snap["replacement_history_metadata"][0]["inline_audio_transcripts"] = ["sample caption"]
        path.write_bytes(b"".join(storage.pack(row) + b"\n" for row in rows))
        paths = {path.relative_to(fixture.home).as_posix(): path}
        layouts = segments.read(paths, fixture.thread)
        with self.assertRaisesRegex(storage.Refusal, "user audio transcript"):
            segments.rewrite(paths, layouts, self.temp, fixture.thread, Policy.USER)
        reader = inspection.Reader()
        with patch.dict(os.environ, {inspection.ROOT_VARIABLE: str(fixture.home)}):
            alias = reader.sessions("largest", 1, 0)["sessions"][0]["alias"]
            with self.assertRaisesRegex(inspection.Unavailable, "unsupported_history") as failure:
                reader.inspect(alias, Policy.USER)
            self.assertEqual(failure.exception.reason, "media_validation")
            result = reader.inspect(alias, Policy.TOOLS)
            self.assertEqual(result["changes"]["transcripts_preserved"], 1)
            self.assertEqual(result["active_after"]["user_audio"], 1)

    def test_lookup_is_private_and_requires_opt_in(self) -> None:
        args = [sys.executable, "-P", "-B", "-m", "codex_session_rescue.local_id"]
        for options in ([self.alias], ["--show-id", self.sample.thread], ["--show-id", self.alias]):
            run = subprocess.run(
                [*args, *options], env=self.env, cwd=self.cache, capture_output=True, timeout=10
            )
            if options == ["--show-id", self.alias]:
                self.assertEqual(run.stdout.decode().strip(), self.sample.thread)
                self.assertEqual(run.returncode, 0)
            else:
                self.assertNotEqual(run.returncode, 0)
                self.assertEqual(run.stdout, b"")

    def test_plugin_cache_layout(self) -> None:
        market = json.loads((ROOT / ".agents/plugins/marketplace.json").read_bytes())
        entry = market["plugins"][0]
        plugin = self.cache / "plugin"
        shutil.copytree(ROOT / entry["source"]["path"], plugin)
        manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_bytes())
        # Existing installations use this ID even when the display names change.
        self.assertEqual(
            f"{entry['name']}@{market['name']}", "codex-session-rescue@session-rescue-local"
        )
        self.assertEqual(market["interface"]["displayName"], "ThreadBuoy Local")
        self.assertEqual(manifest["interface"]["displayName"], "ThreadBuoy for Codex")
        self.assertEqual(entry["name"], manifest["name"])
        self.assertEqual(manifest["version"], mcp.VERSION)
        self.assertTrue((plugin / manifest["skills"] / "session-rescue/SKILL.md").is_file())
        servers = json.loads((plugin / manifest["mcpServers"]).read_bytes())["mcpServers"]
        self.assertEqual(set(servers), {"rescue"})
        server = servers["rescue"]
        scripts = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
            "scripts"
        ]
        self.assertEqual(scripts[server["command"]], "codex_session_rescue.mcp:main")
        self.assertEqual(
            server["env_vars"], [inspection.ROOT_VARIABLE, inspection.HIDE_TITLES_VARIABLE]
        )
        self.assertEqual(server.get("args", []), [])
        self.assertNotIn("cwd", server)
