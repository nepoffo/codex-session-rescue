"""Exercise Git and source-distribution selection with disposable synthetic files."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = {
    "README.md",
    "README_EN.md",
    "CHANGELOG.md",
    "LICENSE",
    "MANIFEST.in",
    "pyproject.toml",
    "docs/architecture.md",
    "docs/privacy.md",
    "docs/assets/replay-zh.svg",
    "docs/assets/replay-en.svg",
    "docs/assets/windows-zh.png",
    "docs/assets/windows-en.png",
    "docs/recovery.md",
    "docs/zh-CN.md",
    "src/codex_session_rescue/__init__.py",
    "src/codex_session_rescue/cli.py",
    "tests/demo.py",
    "tests/interrupt.py",
    "tests/test_rescue.py",
    "tests/test_packaging.py",
    "tests/test_plugin.py",
    "tests/test_legacy.py",
    "tests/test_installer.py",
    "installer/windows/Setup.cs",
    "installer/windows/Launcher.cs",
    "installer/windows/ZSTD-LICENSE.txt",
    "installer/windows/build.py",
    "installer/windows/install_windows.py",
    "docs/windows.md",
    "docs/plugin.md",
    "docs/plugin.zh-CN.md",
    ".agents/plugins/marketplace.json",
    "plugins/codex-session-rescue/.codex-plugin/plugin.json",
    "plugins/codex-session-rescue/.mcp.json",
    "plugins/codex-session-rescue/assets/icon.png",
    "plugins/codex-session-rescue/assets/logo.png",
    "plugins/codex-session-rescue/skills/session-rescue/SKILL.md",
    "src/codex_session_rescue/inspection.py",
    "src/codex_session_rescue/local_id.py",
    "src/codex_session_rescue/mcp.py",
    "src/codex_session_rescue/titles.py",
}
PRIVATE = {
    ".codex/auth.json",
    "codex-home/config.toml",
    "sessions/notes.md",
    "archived_sessions/data.json",
    "copies/rollout-sample.txt",
    "copies/rollout-sample.json",
    "copies/rollout-2030-01-01T00-00-00-sample.md",
    "vault/batch-sample/notes.md",
    "vault/safety-sample/extra.py",
    "private-rescue-vault.zip",
    "session-store.7z",
    "manual-backups/copy.json",
    "backups/snapshot.md",
    "session.bak",
    "local.tar.gz",
    "local.tgz",
    "local.rar",
    ".env.local",
    "dist-copy.whl",
    "docs/private-exports/diagnose.md",
    "tests/private-exports/example.py",
    "plugins/codex-session-rescue/private-exports/notes.md",
    "tests/private-exports/test_example.py",
    "src/codex_session_rescue/private-exports/example.py",
}


class PackagingTest(unittest.TestCase):
    @unittest.skipUnless(
        shutil.which("git") and (ROOT / ".git").exists(), "Requires a Git checkout"
    )
    def test_ignore_private_files_only(self) -> None:
        paths = (
            PUBLIC | PRIVATE | {"docs/rollout-format.md", "tests/test_backup.py", ".env.example"}
        )
        with tempfile.TemporaryDirectory() as temp:
            shutil.copyfile(ROOT / ".gitignore", Path(temp) / ".gitignore")
            config = Path(temp) / "empty-config"
            config.touch()
            result = subprocess.run(
                [
                    "git",
                    "--no-optional-locks",
                    f"--git-dir={ROOT / '.git'}",
                    f"--work-tree={temp}",
                    "-c",
                    f"core.excludesFile={config}",
                    "check-ignore",
                    "--no-index",
                    "-z",
                    "--stdin",
                ],
                cwd=temp,
                env=dict(os.environ, GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM="1"),
                input=("\0".join(paths) + "\0").encode(),
                capture_output=True,
                timeout=10,
            )
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertEqual(set(result.stdout.decode().split("\0")) - {""}, PRIVATE)

    @unittest.skipUnless(importlib.util.find_spec("setuptools"), "Requires the local build backend")
    def test_source_distribution(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in PUBLIC | PRIVATE | {"tests/test_personal_copy.py", "docs/export.md"}:
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            for name in ("pyproject.toml", "MANIFEST.in"):
                shutil.copyfile(ROOT / name, root / name)
            result = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    "from setuptools.build_meta import build_sdist; build_sdist('dist')",
                ],
                cwd=root,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with tarfile.open(next((root / "dist").glob("*.tar.gz"))) as archive:
                names = {m.name.partition("/")[2] for m in archive if m.isfile()}
        self.assertFalse(PUBLIC - names)
        self.assertFalse(names & (PRIVATE | {"tests/test_personal_copy.py", "docs/export.md"}))
