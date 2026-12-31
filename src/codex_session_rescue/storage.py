"""Strict JSON, private files, content checks and Windows write barriers."""

from __future__ import annotations

import contextlib
import csv
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

type Json = dict[str, Any]
ID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
DIGEST = r"[a-f0-9]{64}"
MUTEX_NAME = "Global\\CodexSessionRescue-Maintenance"


class Refusal(Exception):
    """Safe to show to users. Keep input contents out of these messages."""


def need(condition: object, message: str) -> None:
    if not condition:
        raise Refusal(message)


def pack(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def unique(pairs: list[tuple[str, Any]]) -> Json:
    obj = dict(pairs)
    need(len(obj) == len(pairs), "Duplicate JSON field.")
    return obj


def invalid_number(_: str) -> None:
    raise Refusal("Invalid JSON number.")


def parse(data: bytes | str) -> Any:
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid_number)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def checksum(path: Path, length: int | None = None) -> str:
    h = hashlib.sha256()
    with path.open("rb") as src:
        while length is None or length > 0:
            block = src.read(min(2**22, length) if length is not None else 2**22)
            if not block:
                break
            h.update(block)
            if length is not None:
                length -= len(block)
    need(length in (None, 0), "Unexpected end of file.")
    return h.hexdigest()


def safe(path: Path, *, file: bool = False) -> Path:
    need(path.is_absolute() and ".." not in path.parts, "Use a direct, absolute path.")
    if os.name == "nt":
        need(
            len(path.drive) == 2
            and all(
                not os.path.isreserved(p) and not p.endswith((" ", ".")) for p in path.parts[1:]
            ),
            "Use a local drive and ordinary path components.",
        )
    for part in reversed([path, *path.parents]):
        try:
            st = part.lstat()
        except FileNotFoundError:
            continue
        need(
            not stat.S_ISLNK(st.st_mode) and not (getattr(st, "st_file_attributes", 0) & 1024),
            "Links, junctions and reparse points are unsupported.",
        )
        if part != path:
            need(stat.S_ISDIR(st.st_mode), "Invalid parent directory.")
    if file:
        st = path.stat()
        need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "Expected a private, regular file.")
    return path


def directory(path: Path) -> Path:
    path = safe(path.absolute())
    need(path.is_dir(), "Directory does not exist.")
    return safe(path.resolve(strict=True))


def vault_path(home: Path, path: Path) -> Path:
    path = safe(path.absolute())
    # Resolve existing Windows short-name aliases before testing containment.
    path = safe(directory(path.parent) / path.name)
    if path.exists():
        path = directory(path)
    need(
        path != home and home not in path.parents and path not in home.parents,
        "Choose a dedicated vault outside the data directory.",
    )
    return path


def stamp(path: Path) -> list[int]:
    st = safe(path, file=True).stat()
    return [st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino]


def sync(out: BinaryIO) -> None:
    out.flush()
    os.fsync(out.fileno())


def copy_file(src: Path, dest: Path) -> None:
    safe(src, file=True)
    safe(dest)
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with src.open("rb") as inp, dest.open("xb") as out:
        shutil.copyfileobj(inp, out, 2**22)
        sync(out)


def replace(src: Path, dest: Path) -> None:
    need(src.parent == dest.parent, "Replacement must stay in the same directory.")
    safe(src, file=True)
    safe(dest, file=dest.exists())
    if os.name != "nt":  # Used only by isolated tests on read-only platforms.
        os.replace(src, dest)
        return
    move = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
    move.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
    move.restype = ctypes.c_int
    if not move(str(src), str(dest), 1 | 8):  # replace existing, write through
        raise ctypes.WinError(ctypes.get_last_error())


def save(path: Path, data: Json) -> None:
    temp = path.with_name("." + uuid.uuid4().hex + ".part")
    with safe(temp).open("xb") as out:
        out.write(pack(data))
        sync(out)
    replace(temp, path)
    need(safe(path, file=True).read_bytes() == pack(data), "Metadata read-back failed.")


def reserve(directory: Path, size: int) -> None:
    need(
        shutil.disk_usage(directory).free > size + 256 * 1024**2,
        f"Insufficient space. Need more than {size + 256 * 1024**2} bytes including reserve.",
    )


def offline() -> None:
    need(os.name == "nt", "Writes are supported on Windows only.")
    exe = Path(os.environ["SystemRoot"]) / "System32" / "tasklist.exe"
    result = subprocess.run(
        [str(exe), "/FO", "CSV", "/NH"],
        capture_output=True,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    names = [
        row[0].casefold()
        for row in csv.reader(result.stdout.decode("latin1").splitlines())
        if len(row) >= 2
    ]
    need(result.returncode == 0 and "tasklist.exe" in names, "Cannot verify running processes.")
    busy = any(
        re.fullmatch(r"(?:codex.*|chatgpt.*|openai[ ._-]codex.*)\.exe", n)
        for n in names
        if n != "codex-session-rescue.exe"
    )
    need(not busy, "Close Codex, ChatGPT, IDE helpers and background clients before writing.")


@contextlib.contextmanager
def exclusive() -> Iterator[None]:
    offline()
    lib = ctypes.WinDLL("kernel32", use_last_error=True)
    create = lib.CreateMutexW
    create.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
    create.restype = ctypes.c_void_p
    ctypes.set_last_error(0)
    handle = create(None, 0, MUTEX_NAME)
    err = ctypes.get_last_error()
    need(handle, "Cannot create the maintenance lock.")
    try:
        need(err != 183, "Another maintenance operation is running.")
        yield
    finally:
        lib.CloseHandle(ctypes.c_void_p(handle))
