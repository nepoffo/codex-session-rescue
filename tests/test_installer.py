"""Installer lifecycle with isolated files, a simulated registry and a local host stub."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from codex_session_rescue import storage

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "installer" / "windows"))
import install_windows as setup

sys.path.pop(0)


class Settings:
    def __init__(self) -> None:
        self.values: dict[str, setup.Value] = {
            "Path": ("%LOCALAPPDATA%\\Unrelated", 2),
            setup.HOME: ("old-setting", 1),
        }

    def read(self, key: str) -> setup.Value:
        return self.values.get(key)

    def write(self, key: str, value: setup.Value) -> None:
        if value is None:
            self.values.pop(key, None)
        else:
            self.values[key] = value


class Host(setup.Codex):
    def __init__(self, root: Path) -> None:
        super().__init__(root / "synthetic.exe", root / "marketplace")
        self.active = False
        self.installed = False
        self.fail = False
        self.enabled = True
        self.foreign = False
        self.calls: list[tuple[str, ...]] = []

    def command(self, *args: str) -> storage.Json:
        self.calls.append(args)
        if args == ("marketplace", "list"):
            return {
                "marketplaces": [{"name": setup.MARKET, "root": str(self.market)}]
                if self.active
                else []
            }
        if args == ("list", "--marketplace", setup.MARKET):
            return {
                "installed": [
                    {
                        "pluginId": setup.PLUGIN,
                        "installed": True,
                        "enabled": self.enabled,
                        "source": {
                            "source": "local",
                            "path": str(
                                self.market
                                / "plugins"
                                / ("other" if self.foreign else "codex-session-rescue")
                            ),
                        },
                    }
                ]
                if self.installed
                else []
            }
        if args == ("marketplace", "add", str(self.market)):
            self.active = True
        elif args == ("add", setup.PLUGIN):
            if self.fail:
                self.fail = False
                raise storage.Refusal("simulated failure")
            self.installed = True
            self.enabled = True
        elif args == ("remove", setup.PLUGIN):
            self.installed = False
        elif args == ("marketplace", "remove", setup.MARKET):
            self.active = False
        else:
            raise AssertionError(args)
        return {}


class InstallerTest(unittest.TestCase):
    def setUp(self) -> None:
        base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="setup-"))).resolve()
        self.profile = base / "profile-a"
        self.profile.mkdir()
        self.enterContext(
            patch.dict(
                os.environ,
                CODEX_HOME=str(self.profile),
                HOME=str(base),
                USERPROFILE=str(base),
                LOCALAPPDATA=str(base),
                PATH=str(base / "empty"),
                RESCUE_INSTALL_LANG="en",
            )
        )
        self.root = base / "CodexSessionRescue"
        self.home = base / "测试 space"
        self.home.mkdir()
        (self.home / "sessions").mkdir()
        self.sample = self.home / "sessions" / "keep.jsonl"
        self.sample.write_bytes(b"unchanged")
        self.payload = base / "payload"
        self.settings = Settings()
        self.initial = dict(self.settings.values)
        self.host = Host(self.root)
        for part in setup.PARTS:
            folder = self.payload / part
            folder.mkdir(parents=True)
            (folder / "synthetic").write_text("old")
        self.seal()

    def seal(self) -> None:
        (self.payload / "files.json").write_bytes(
            json.dumps(setup.inventory(self.payload)).encode()
        )

    def manage(self, remove: bool = False) -> None:
        setup.manage(self.payload, self.root, self.home, self.settings, self.host, remove)
        self.assertEqual(self.sample.read_bytes(), b"unchanged")

    def test_new_install_update_uninstall(self) -> None:
        self.manage()
        self.assertEqual(self.host.status(), setup.Registration(True, True, True))
        self.assertEqual(self.settings.read(setup.HOME), (str(self.home), 1))
        (self.payload / "runtime" / "synthetic").write_text("new")
        self.seal()
        self.manage()
        self.assertEqual((self.root / "runtime" / "synthetic").read_text(), "new")
        self.assertEqual(
            self.settings.read("Path"), ("%LOCALAPPDATA%\\Unrelated;" + str(self.root / "bin"), 2)
        )
        self.manage(True)
        self.assertEqual(self.settings.values, self.initial)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.host.status(), setup.Registration(False, False, False))

    def test_later_setting_changes_survive_removal(self) -> None:
        self.manage()
        self.settings.write(setup.HOME, ("new-user-setting", 1))
        self.settings.write("Path", ("other;" + str(self.root / "bin") + ";keep", 2))
        self.manage(True)
        self.assertEqual(self.settings.read(setup.HOME), ("new-user-setting", 1))
        self.assertEqual(self.settings.read("Path"), ("other;keep", 2))

    def test_codex_commands_use_pinned_profile(self) -> None:
        self.manage()
        with (
            patch.dict(os.environ, CODEX_HOME=str(self.home)),
            patch.object(setup.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            run.return_value.stdout = b'{"marketplaces":[]}'
            with patch.object(setup.subprocess, "CREATE_NO_WINDOW", 0, create=True):
                setup.Codex.command(self.host, "marketplace", "list")
            self.assertEqual(run.call_args.kwargs["env"]["CODEX_HOME"], str(self.profile))

    def test_profile_switch_stops_before_any_mutation(self) -> None:
        self.manage()
        state = self.root / setup.RECEIPT
        before = state.read_bytes()
        original = setup.inventory(self.root)
        values = dict(self.settings.values)
        profile_b = self.root.parent / "profile-b"
        profile_b.mkdir()
        for remove in (False, True):
            for bound in (False, True):
                host = Host(self.root)
                host.active = host.installed = bound
                with (
                    self.subTest(remove=remove, bound=bound),
                    patch.dict(os.environ, CODEX_HOME=str(profile_b)),
                ):
                    with self.assertRaisesRegex(storage.Refusal, "CODEX_HOME"):
                        setup.manage(
                            self.payload, self.root, self.home, self.settings, host, remove
                        )
                    self.assertEqual(host.calls, [])
                    self.assertEqual(before, state.read_bytes())
                    self.assertEqual(original, setup.inventory(self.root))
                    self.assertFalse((self.root / setup.TRANSACTION).exists())
                    self.assertEqual(values, self.settings.values)
        self.assertEqual(json.loads(before)["codex_home"], str(self.profile))
        self.manage(True)

    def test_missing_new_profile_binding_is_not_treated_as_legacy(self) -> None:
        self.manage()
        state = self.root / setup.RECEIPT
        record = json.loads(state.read_bytes())
        del record["codex_home"]
        state.write_bytes(storage.pack(record))
        self.host.calls.clear()
        with self.assertRaisesRegex(storage.Refusal, "CODEX_HOME"):
            self.manage(True)
        self.assertFalse(self.host.calls)
        self.assertTrue(state.exists())

    def test_implicit_default_profile_and_explicit_equivalent(self) -> None:
        default = self.root.parent / ".codex"
        default.mkdir()
        del os.environ["CODEX_HOME"]
        self.manage()
        record = json.loads((self.root / setup.RECEIPT).read_bytes())
        self.assertEqual(Path(record["codex_home"]), default)
        os.environ["CODEX_HOME"] = str(default)
        self.manage(True)
        self.assertFalse(self.root.exists())

    def test_legacy_receipt_needs_matching_registered_plugin(self) -> None:
        self.manage()
        state = self.root / setup.RECEIPT
        legacy = json.loads(state.read_bytes())
        legacy.pop("codex_home", None)
        legacy["format"] = 1
        state.write_bytes(storage.pack(legacy))
        for active in (False, True):
            self.host.active, self.host.installed = active, False
            for remove in (True, False):
                with self.assertRaisesRegex(storage.Refusal, "CODEX_HOME"):
                    self.manage(remove)
                self.assertEqual(state.read_bytes(), storage.pack(legacy))
        self.host.active = self.host.installed = True
        self.manage()
        self.assertEqual(json.loads(state.read_bytes())["codex_home"], str(self.profile))
        self.manage(True)

    def test_manual_expandable_value_keeps_type_and_expression(self) -> None:
        self.manage()
        self.home = self.root.parent / "updated"
        (self.home / "sessions").mkdir(parents=True)
        with patch.dict(os.environ, RESCUE_SAMPLE_ROOT=str(self.root.parent)):
            value = (str(Path("$RESCUE_SAMPLE_ROOT") / "updated"), 2)
            self.settings.write(setup.HOME, value)
            self.manage()
            self.assertEqual(self.settings.read(setup.HOME), value)
            self.manage(True)
            self.assertEqual(self.settings.read(setup.HOME), value)

    def test_manual_store_survives_repeated_updates_and_uninstall(self) -> None:
        self.manage()
        self.home = self.root.parent / "manual"
        (self.home / "sessions").mkdir(parents=True)
        new = (str(self.home), 1)
        self.settings.write(setup.HOME, new)
        self.manage()
        self.manage()
        self.manage(True)
        self.assertEqual(self.settings.read(setup.HOME), new)
        self.assertEqual(self.settings.read("Path"), self.initial["Path"])

    def test_update_can_select_another_store_and_restore_manual_baseline(self) -> None:
        self.manage()
        manual = self.root.parent / "manual"
        (manual / "sessions").mkdir(parents=True)
        self.settings.write(setup.HOME, (str(manual), 2))
        self.home = self.root.parent / "chosen"
        (self.home / "sessions").mkdir(parents=True)
        current = dict(self.settings.values)
        before = (self.root / setup.RECEIPT).read_bytes()
        self.host.fail = True
        with self.assertRaises(storage.Refusal):
            self.manage()
        self.assertEqual(self.settings.values, current)
        self.assertEqual((self.root / setup.RECEIPT).read_bytes(), before)
        self.manage()
        self.assertEqual(self.settings.read(setup.HOME), (str(self.home), 1))
        self.manage(True)
        self.assertEqual(self.settings.read(setup.HOME), (str(manual), 2))

    def test_disabled_same_source_uninstall_never_enables(self) -> None:
        self.manage()
        self.host.enabled = False
        self.host.calls.clear()
        with self.assertRaises(storage.Refusal):
            self.manage()
        self.assertFalse(self.host.enabled)
        self.manage(True)
        self.assertIn(("remove", setup.PLUGIN), self.host.calls)
        self.assertNotIn(("add", setup.PLUGIN), self.host.calls)
        self.assertFalse(self.host.installed or self.host.active)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.settings.values, self.initial)

    def test_disabled_uninstall_failure_does_not_reenable(self) -> None:
        self.manage()
        self.host.enabled = False
        self.host.calls.clear()
        before = setup.inventory(self.root)
        values = dict(self.settings.values)
        with (
            patch.object(setup, "move_parts", side_effect=OSError("locked")),
            self.assertRaisesRegex(storage.Refusal, "disabled plugin"),
        ):
            self.manage(True)
        self.assertNotIn(("add", setup.PLUGIN), self.host.calls)
        self.assertEqual(setup.inventory(self.root), before)
        self.assertEqual(values, self.settings.values)
        self.assertTrue((self.root / setup.RECEIPT).exists())
        self.manage(True)
        self.assertEqual(self.settings.values, self.initial)
        self.assertFalse(self.root.exists())

    def test_disabled_foreign_plugin_must_not_be_removed(self) -> None:
        self.manage()
        self.host.enabled = False
        self.host.foreign = True
        self.host.calls.clear()
        before = setup.inventory(self.root)
        with self.assertRaises(storage.Refusal):
            self.manage(True)
        self.assertEqual(before, setup.inventory(self.root))
        self.assertTrue(self.host.installed)
        self.assertNotIn(("remove", setup.PLUGIN), self.host.calls)

    def test_path_conflicts_preserve_order_and_do_not_prevent_removal(self) -> None:
        older = self.root.parent / "old tools"
        older.mkdir()
        for name in (
            "codex-session-rescue.exe",
            "codex-session-rescue-mcp.cmd",
            "codex-session-rescue-id.bat",
        ):
            with self.subTest(name=name):
                exe = older / name
                exe.write_bytes(b"synthetic")
                raw = (f'"{older}";other', 2)
                self.settings.write("Path", raw)
                with self.assertRaisesRegex(storage.Refusal, "PATH"):
                    self.manage()
                self.assertFalse(self.root.exists())
                self.assertEqual(self.settings.read("Path"), raw)
                exe.unlink()
        (older / "codex-session-rescue-mcp.exe").touch()
        self.settings.write("Path", self.initial["Path"])
        with (
            patch.dict(os.environ, PATH=str(older)),
            self.assertRaisesRegex(storage.Refusal, "PATH"),
        ):
            self.manage()
        self.assertEqual(self.settings.values, self.initial)
        self.assertFalse(self.host.active)
        # A later executable cannot shadow the managed launchers.
        path = (f"{self.root / 'bin'};{older}", 2)
        self.settings.write("Path", path)
        self.manage()
        self.settings.write("Path", (f"{older};{self.root / 'bin'}", 2))
        with self.assertRaisesRegex(storage.Refusal, "PATH"):
            self.manage()
        self.manage(True)
        self.assertEqual(self.settings.read("Path"), (f"{older};{self.root / 'bin'}", 2))

    def test_failure_reverses_registration_settings_and_files(self) -> None:
        self.host.fail = True
        with self.assertRaises(storage.Refusal):
            self.manage()
        self.assertEqual(self.settings.values, self.initial)
        self.assertEqual(self.host.status(), setup.Registration(False, False, False))
        self.assertFalse(setup.inventory(self.root))
        self.manage()
        before = setup.inventory(self.root)
        receipt = (self.root / setup.RECEIPT).read_bytes()
        (self.payload / "runtime" / "synthetic").write_text("different")
        self.seal()
        self.host.fail = True
        with self.assertRaises(storage.Refusal):
            self.manage()
        self.assertEqual(setup.inventory(self.root), before)
        self.assertEqual((self.root / setup.RECEIPT).read_bytes(), receipt)
        self.assertEqual(self.host.status(), setup.Registration(True, True, True))

    def test_invalid_add_responses_still_verify_recovery(self) -> None:
        self.manage()
        initial = (self.root / setup.RECEIPT).read_bytes()
        before = setup.inventory(self.root)
        original = self.host.command

        def bad_add(*args: str) -> storage.Json:
            if args == ("add", setup.PLUGIN):
                return setup.Codex.command(self.host, *args)
            return original(*args)

        for output in (b"", b"{", b"\x80", b"[]"):
            with (
                self.subTest(output=output),
                patch.object(self.host, "command", side_effect=bad_add),
                patch.object(setup.subprocess, "CREATE_NO_WINDOW", 0, create=True),
                patch.object(setup.subprocess, "run") as run,
            ):
                run.return_value.returncode = 0
                run.return_value.stdout = output
                with self.assertRaisesRegex(storage.Refusal, "JSON"):
                    self.manage()
                self.assertEqual(run.call_count, 2)
                self.assertEqual((self.root / setup.RECEIPT).read_bytes(), initial)
                self.assertEqual(setup.inventory(self.root), before)
                self.assertFalse((self.root / setup.TRANSACTION).exists())
        self.manage()
        self.manage(True)

    def test_invalid_list_response_cannot_prove_restoration(self) -> None:
        self.manage()
        original = self.host.command
        attempts = 0

        def broken(*args: str) -> storage.Json:
            nonlocal attempts
            if args == ("add", setup.PLUGIN):
                attempts += 1
                raise storage.Refusal("simulated failure")
            if attempts == 2 and args[0] == "list":
                return setup.Codex.command(self.host, *args)
            return original(*args)

        with (
            patch.object(self.host, "command", side_effect=broken),
            patch.object(setup.subprocess, "CREATE_NO_WINDOW", 0, create=True),
            patch.object(setup.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            run.return_value.stdout = b"\x80"
            with self.assertRaisesRegex(storage.Refusal, "JSON"):
                self.manage()
        self.assertTrue((self.root / setup.TRANSACTION).is_dir())

    def test_persistent_registration_failure_restored_update_can_retry(self) -> None:
        self.manage()
        receipt = (self.root / setup.RECEIPT).read_bytes()
        files = setup.inventory(self.root)
        values = dict(self.settings.values)
        before = self.host.status()
        self.home = self.root.parent / "new store"
        (self.home / "sessions").mkdir(parents=True)
        for part in setup.PARTS:
            (self.payload / part / "synthetic").write_bytes(b"new")
        self.seal()
        original = self.host.command
        attempted = []

        def fail_add(*args: str) -> storage.Json:
            if args == ("add", setup.PLUGIN):
                attempted.append((self.root / "runtime/synthetic").read_bytes())
                self.host.fail = True
            return original(*args)

        with (
            patch.object(self.host, "command", side_effect=fail_add),
            self.assertRaisesRegex(storage.Refusal, "simulated failure"),
        ):
            self.manage()
        self.assertEqual(attempted, [b"new", b"old"])
        self.assertEqual(receipt, (self.root / setup.RECEIPT).read_bytes())
        self.assertEqual(files, setup.inventory(self.root))
        self.assertEqual(self.host.status(), before)
        self.assertEqual(values, self.settings.values)
        self.assertEqual(self.sample.read_bytes(), b"unchanged")
        self.assertFalse((self.root / setup.TRANSACTION).exists())
        self.manage()
        self.assertEqual((self.root / "runtime/synthetic").read_bytes(), b"new")
        self.manage(True)
        self.assertEqual(self.settings.values, self.initial)

    def test_reported_failure_after_successful_restore_can_uninstall(self) -> None:
        self.manage()
        original = self.host.command
        cache = (
            self.profile / "plugins" / "cache" / setup.MARKET / "codex-session-rescue" / "active"
        )
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"old")
        (self.payload / "bin/synthetic").write_bytes(b"new")
        self.seal()

        def fail_after_add(*args: str) -> storage.Json:
            result = original(*args)
            if args == ("add", setup.PLUGIN):
                cache.write_bytes((self.root / "bin/synthetic").read_bytes())
                raise storage.Refusal("reported failure")
            if args[0] == "list":
                result["installed"][0]["version"] = cache.read_text()
            return result

        with (
            patch.object(self.host, "command", side_effect=fail_after_add),
            self.assertRaisesRegex(storage.Refusal, "reported failure"),
        ):
            self.manage()
        self.assertEqual(cache.read_bytes(), b"old")
        self.assertFalse((self.root / setup.TRANSACTION).exists())
        self.manage(True)
        self.assertFalse(self.root.exists())

    def test_unverifiable_restoration_retains_transaction(self) -> None:
        for changed in (
            "version",
            "cache",
            "source",
            "profile",
            "home",
            "path",
            "receipt",
            "managed",
            "transaction",
            "plugin",
            "market",
        ):
            with self.subTest(changed=changed):
                case = InstallerTest()
                self.addCleanup(case.doCleanups)
                case.setUp()
                case.manage()
                transaction = case.root / setup.TRANSACTION
                cache = (
                    case.profile
                    / "plugins"
                    / "cache"
                    / setup.MARKET
                    / "codex-session-rescue"
                    / "asset"
                )
                cache.parent.mkdir(parents=True)
                cache.write_bytes(b"old")
                original = case.host.command
                attempts = 0

                def partial(*args: str) -> storage.Json:
                    nonlocal attempts
                    if args == ("add", setup.PLUGIN):
                        attempts += 1
                        if attempts == 1 and changed == "cache":
                            cache.write_bytes(b"new")
                        if attempts == 2:
                            if changed == "source":
                                case.host.foreign = True
                            elif changed == "profile":
                                case.host.profile = case.root.parent / "other"
                            elif changed in ("home", "path"):
                                case.settings.write(
                                    setup.HOME if changed == "home" else "Path", ("user change", 2)
                                )
                            elif changed == "receipt":
                                (case.root / setup.RECEIPT).write_bytes(b"{}")
                            elif changed == "managed":
                                (case.root / "bin/synthetic").write_bytes(b"damaged")
                            elif changed == "transaction":
                                (transaction / "unknown").write_bytes(b"preserve")
                            elif changed == "plugin":
                                case.host.installed = False
                            elif changed == "market":
                                case.host.active = False
                        raise storage.Refusal("interrupted add")
                    row = original(*args)
                    if args[0] == "list" and row["installed"]:
                        row["installed"][0]["version"] = (
                            "new" if changed == "version" and attempts else "old"
                        )
                    return row

                with (
                    patch.object(case.host, "command", side_effect=partial),
                    self.assertRaises(storage.Refusal),
                ):
                    case.manage()
                self.assertEqual(attempts, 2)
                self.assertTrue((transaction / "prior.json").is_file())
                if changed == "transaction":
                    self.assertEqual((transaction / "unknown").read_bytes(), b"preserve")
                case.host.calls.clear()
                for remove in (False, True):
                    with self.assertRaisesRegex(storage.Refusal, "Previous operation interrupted"):
                        case.manage(remove)
                self.assertFalse(case.host.calls)
                self.assertEqual(case.sample.read_bytes(), b"unchanged")
                case.doCleanups()

    def test_preexisting_marker_never_auto_clears(self) -> None:
        self.manage()
        marker = self.root / setup.TRANSACTION
        marker.mkdir()
        (marker / "prior.json").write_bytes((self.root / setup.RECEIPT).read_bytes())
        self.host.calls.clear()
        for remove in (False, True):
            with self.assertRaisesRegex(storage.Refusal, "Previous operation interrupted"):
                self.manage(remove)
        self.assertFalse(self.host.calls)
        self.assertTrue(marker.is_dir())

    def test_unknown_files_and_modified_payload_protected(self) -> None:
        unexpected = self.payload / "bin" / "unexpected"
        unexpected.touch()
        with self.assertRaises(storage.Refusal):
            self.manage()
        unexpected.unlink()
        self.manage()
        personal = self.root / "marketplace" / "extra.txt"
        personal.write_text("keep")
        with self.assertRaises(storage.Refusal):
            self.manage(True)
        self.assertEqual(personal.read_text(), "keep")
        self.assertEqual(self.host.status(), setup.Registration(True, True, True))

    def make_preview(self) -> None:
        for filename in ("codex-session-rescue.exe", "codex-session-rescue-mcp.exe"):
            for sub in ("bin", ".venv/Scripts"):
                path = self.root / sub / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(path, "w") as z:
                    z.writestr("__main__.py", "synthetic")
        for name in (
            ".agents/plugins/marketplace.json",
            "plugins/codex-session-rescue/.mcp.json",
            "plugins/codex-session-rescue/.codex-plugin/plugin.json",
            "plugins/codex-session-rescue/skills/session-rescue/SKILL.md",
        ):
            path = self.root / "marketplace" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"preview")
        self.host.active = self.host.installed = True

    def test_unregistered_preview_is_not_adopted(self) -> None:
        self.make_preview()
        self.host.active = self.host.installed = False
        prior = setup.inventory(self.root)
        with self.assertRaisesRegex(storage.Refusal, "CODEX_HOME"):
            self.manage()
        self.assertEqual(setup.inventory(self.root), prior)
        self.assertFalse((self.root / setup.RECEIPT).exists())

    def test_disabled_preview_is_restored_without_add(self) -> None:
        self.make_preview()
        before = setup.inventory(self.root)
        self.manage()
        self.host.enabled = False
        self.host.calls.clear()
        self.manage(True)
        self.assertEqual(setup.inventory(self.root), before)
        self.assertNotIn(("add", setup.PLUGIN), self.host.calls)
        self.assertEqual(self.host.status(), setup.Registration(True, True, False))

    def test_restore_recognized_preview(self) -> None:
        self.make_preview()
        prior = setup.inventory(self.root)
        self.manage()
        self.manage()
        self.manage(True)
        self.assertEqual(setup.inventory(self.root), prior)
        self.assertEqual(self.host.status(), setup.Registration(True, True, True))
        self.assertEqual(self.settings.values, self.initial)

    def test_reject_conflicting_marketplace(self) -> None:
        with (
            patch.object(
                self.host,
                "command",
                return_value={"marketplaces": [{"name": setup.MARKET, "root": str(self.home)}]},
            ),
            self.assertRaises(storage.Refusal),
        ):
            self.manage()
        self.assertFalse(self.root.exists())
        self.assertEqual(self.settings.values, self.initial)
