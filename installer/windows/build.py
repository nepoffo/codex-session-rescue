"""Build an offline Windows x64 installer from pinned redistributable inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INPUTS = (
    (
        "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip",
        "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38",
    ),
    (
        "https://files.pythonhosted.org/packages/9f/03/ab8b82ae5eb49eca4d3662705399c44442666cc1ce45f44f2d263bb1ae31/zstandard-0.24.0-cp313-cp313-win_amd64.whl",
        "d64899cc0f33a8f446f1e60bffc21fa88b99f0e8208750d9144ea717610a80ce",
    ),
)
MODULES = (
    "__init__ __main__ cli discovery indexes inspection local_id maintenance mcp "
    "media rollback segments storage titles vault"
).split()
PLUGIN_FILES = (
    ".agents/plugins/marketplace.json",
    "plugins/codex-session-rescue/.codex-plugin/plugin.json",
    "plugins/codex-session-rescue/.mcp.json",
    "plugins/codex-session-rescue/assets/icon.png",
    "plugins/codex-session-rescue/assets/logo.png",
    "plugins/codex-session-rescue/skills/session-rescue/SKILL.md",
)


def build_icon(assets: Path, dest: Path) -> None:
    """Package the two plugin PNGs as a Windows icon without an image library."""
    images = [(64, "icon.png"), (256, "logo.png")]
    entries = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    pixels = bytearray()
    offset = 6 + 16 * len(images)
    for size, name in images:
        png = (assets / name).read_bytes()
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or struct.unpack_from(">II", png, 16) != (
            size,
            size,
        ):
            raise ValueError(f"Expected a {size} x {size} PNG for {name}")
        # ICO represents a 256-pixel edge as a zero byte.
        edge = size % 256
        entries.extend(struct.pack("<BBBBHHII", edge, edge, 0, 0, 1, 32, len(png), offset))
        pixels.extend(png)
        offset += len(png)
    dest.write_bytes(entries + pixels)


def fetch(cache: Path, url: str, expected: str, offline: bool) -> Path:
    path = cache / url.rsplit("/", 1)[1]
    if not path.exists() and not offline:
        with urllib.request.urlopen(url, timeout=90) as src:
            data = src.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Unexpected download checksum")
        path.write_bytes(data)
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("Unexpected build input checksum")
    return path


def compile_exe(source: str, dest: Path, *flags: str) -> None:
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/platform:x64",
            "/optimize+",
            "/debug-",
            "/utf8output",
            "/out:" + str(dest),
            *flags,
            str(HERE / source),
        ],
        check=True,
    )


def build(temp: Path, cache: Path, output: Path, offline: bool) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    runtime, wheel = (fetch(cache, url, expected, offline) for url, expected in INPUTS)
    payload = temp / "payload"
    py = payload / "runtime"
    py.mkdir(parents=True)
    with zipfile.ZipFile(runtime) as z:
        z.extractall(py)
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            if name.startswith("zstandard/") or "/licenses/" in name or name.endswith("/METADATA"):
                z.extract(name, py)
    package = py / "codex_session_rescue"
    package.mkdir()
    for name in MODULES:
        shutil.copyfile(ROOT / "src" / package.name / (name + ".py"), package / (name + ".py"))
    shutil.copyfile(ROOT / "LICENSE", py / "RESCUE-LICENSE.txt")
    # The wheel's license file covers the binding. Its extensions also embed libzstd.
    shutil.copyfile(HERE / "ZSTD-LICENSE.txt", py / "ZSTD-LICENSE.txt")
    for name in (
        "LICENSE.txt",
        "RESCUE-LICENSE.txt",
        "ZSTD-LICENSE.txt",
        "zstandard-0.24.0.dist-info/licenses/LICENSE",
    ):
        if not (py / name).read_bytes().strip():
            raise ValueError(f"Empty runtime license file: {name}")
    shutil.copyfile(HERE / "install_windows.py", py / "install_windows.py")
    for name in PLUGIN_FILES:
        dest = payload / "marketplace" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, dest)
    launchers = payload / "bin"
    launchers.mkdir()
    cli = launchers / "codex-session-rescue.exe"
    icon = temp / "rescue.ico"
    build_icon(payload / "marketplace/plugins/codex-session-rescue/assets", icon)
    compile_exe("Launcher.cs", cli, "/target:exe", "/win32icon:" + str(icon))
    for suffix in ("id", "mcp"):
        shutil.copyfile(cli, launchers / ("codex-session-rescue-" + suffix + ".exe"))
    subprocess.run([str(cli), "--version"], cwd=temp, check=True)
    subprocess.run(
        [
            str(py / "python.exe"),
            "-I",
            "-B",
            "-c",
            "import sqlite3,zstandard,install_windows,codex_session_rescue.mcp",
        ],
        cwd=temp,
        check=True,
    )
    files = {
        f.relative_to(payload).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
        for f in sorted(payload.rglob("*"))
        if f.is_file()
    }
    with zipfile.ZipFile(temp / "payload.zip", "x", compression=zipfile.ZIP_DEFLATED) as z:
        for name in files:
            z.write(payload / name, name)
        z.writestr("files.json", json.dumps(files, sort_keys=True).encode())
    exe = temp / "SessionRescueSetup.exe"
    compile_exe(
        "Setup.cs",
        exe,
        "/target:winexe",
        "/win32icon:" + str(icon),
        "/reference:System.Windows.Forms.dll",
        "/reference:System.Drawing.dll",
        "/reference:System.IO.Compression.dll",
        "/reference:System.IO.Compression.FileSystem.dll",
        "/resource:" + str(temp / "payload.zip") + ",payload.zip",
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with exe.open("rb") as src, output.open("xb") as out:
        shutil.copyfileobj(src, out)
    print(output.name, output.stat().st_size, hashlib.sha256(output.read_bytes()).hexdigest())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True, help="Build dependency directory")
    parser.add_argument("--out", type=Path, required=True, help="New installer filename")
    parser.add_argument(
        "--offline", action="store_true", help="Require the two pinned inputs in --cache"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="csr-build-") as tmp:
        build(Path(tmp), args.cache.resolve(), args.out.resolve(), args.offline)


if __name__ == "__main__":
    main()
