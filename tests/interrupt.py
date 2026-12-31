"""Crash a test subprocess after its first synthetic segment replacement."""

from __future__ import annotations

import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from demo import Fixture
from test_rescue import observe

from codex_session_rescue import maintenance, storage
from codex_session_rescue.media import Policy


def crash(root: Path, action: str) -> None:
    home = root / "home"
    if any(root.iterdir()) or action not in ("clean", "rollback"):
        raise ValueError("Expected an empty test directory")
    thread = Fixture(home).thread
    initial = storage.digest(storage.pack(observe(home)[1]))
    if action == "rollback":
        args = (home, thread, root / "vault", "clean")
        code = maintenance.run(*args, policy=Policy.USER)["confirmation"]
        with patch.object(storage, "offline"), patch.object(storage, "exclusive", nullcontext):
            maintenance.run(*args, policy=Policy.USER, confirmation=code)
    files, tables = observe(home)
    state = {
        "thread": thread,
        "files": {k: storage.digest(v) for k, v in files.items()},
        "tables": storage.digest(storage.pack(tables)),
        "initial": initial,
    }
    (root / "before.json").write_bytes(json.dumps(state).encode())
    original = storage.replace

    def swap(src: Path, dest: Path) -> None:
        original(src, dest)
        if home / "sessions" in dest.parents:
            os._exit(73)

    args = (home, thread, root / "vault", action)
    code = maintenance.run(*args, policy=Policy.USER)["confirmation"]
    with (
        patch.object(storage, "replace", swap),
        patch.object(storage, "offline"),
        patch.object(storage, "exclusive", nullcontext),
    ):
        maintenance.run(*args, policy=Policy.USER, confirmation=code)


if __name__ == "__main__":
    crash(Path(sys.argv[1]), sys.argv[2])
