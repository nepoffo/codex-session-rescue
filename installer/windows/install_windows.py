"""Per-user setup backend for the bundled Windows runtime. Never opens a rollout."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, NamedTuple, Protocol

from codex_session_rescue.storage import Json, Refusal, checksum, digest, need, pack, safe, save

MARKET = "session-rescue-local"
PLUGIN = "codex-session-rescue@" + MARKET
HOME = "CODEX_SESSION_RESCUE_HOME"
PARTS = ("runtime", "bin", "marketplace")
RECEIPT = "setup-state.json"
PREVIOUS = "previous-preview"
TRANSACTION = ".setup-in-progress"
type Value = tuple[str, int] | None


def tr(en: str, zh: str) -> str:
    return zh if os.environ.get("RESCUE_INSTALL_LANG") == "zh" else en


class Environment(Protocol):
    def read(self, key: str) -> Value: ...
    def write(self, key: str, value: Value) -> None: ...


class UserEnvironment:
    def read(self, key: str) -> Value:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as handle:
            try:
                value, kind = winreg.QueryValueEx(handle, key)
            except FileNotFoundError:
                return None
        need(kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ), "Unsupported user variable type.")
        return str(value), kind

    def write(self, key: str, value: Value) -> None:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE
        ) as handle:
            if value is None:
                try:
                    winreg.DeleteValue(handle, key)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(handle, key, 0, value[1], value[0])
        need(self.read(key) == value, "User environment verification failed.")


def path_entries(value: Value) -> list[str]:
    return value[0].split(";") if value and value[0] else []


def same_path(entry: str, folder: Path) -> bool:
    return Path(os.path.expandvars(entry.strip().strip('"'))) == folder


def inventory(root: Path) -> dict[str, str]:
    """Inventory managed subdirectories and reject links before traversal."""
    result = {}
    for part in PARTS:
        folder = safe(root / part)
        if not folder.exists():
            continue
        need(folder.is_dir(), "Invalid installation directory.")
        for directory, dirs, files in folder.walk(on_error=raise_os):
            for d in dirs:
                safe(directory / d)
            for name in files:
                path = safe(directory / name, file=True)
                result[path.relative_to(root).as_posix()] = checksum(path)
    return result


def raise_os(error: OSError) -> None:
    raise error


def verify(root: Path, files: dict[str, str]) -> None:
    need(
        files and inventory(root) == files,
        tr(
            "Files changed or extra files found. Installation left untouched.",
            "发现文件变更或额外文件。为保护现有数据，已停止。",
        ),
    )


def preview(root: Path, files: dict[str, str]) -> bool:
    if not files:
        return False
    # Preserve the previous local Python preview in place and restore its
    # original launchers on removal. No arbitrary folder is adopted.
    launchers = {"bin/codex-session-rescue.exe", "bin/codex-session-rescue-mcp.exe"}
    if "bin/codex-session-rescue-id.exe" in files:
        launchers.add("bin/codex-session-rescue-id.exe")
    expected = launchers | {
        "marketplace/.agents/plugins/marketplace.json",
        "marketplace/plugins/codex-session-rescue/.mcp.json",
        "marketplace/plugins/codex-session-rescue/.codex-plugin/plugin.json",
        "marketplace/plugins/codex-session-rescue/skills/session-rescue/SKILL.md",
    }
    need(
        set(files) == expected and not (root / "runtime").exists(),
        "Unrecognized existing installation.",
    )
    for name in launchers:
        original = safe(root / ".venv" / "Scripts" / Path(name).name, file=True)
        with zipfile.ZipFile(root / name) as installed, zipfile.ZipFile(original) as source:
            need(
                installed.read("__main__.py") == source.read("__main__.py"),
                "Unrecognized launcher.",
            )
    return True


def find_codex() -> Path:
    executable = shutil.which("codex.exe")
    if executable:
        return Path(executable).resolve(strict=True)
    folder = Path(os.environ["LOCALAPPDATA"]) / "OpenAI" / "Codex" / "bin"
    candidates = [p for p in folder.glob("*/codex.exe") if p.is_file()]
    need(
        candidates,
        tr("Install Codex with CLI plugin support first.", "请先安装支持插件命令的 Codex 客户端。"),
    )
    return max(candidates, key=lambda p: p.stat().st_mtime_ns)


def current_profile() -> Path:
    """Resolve the CLI profile independently from the selected session store."""
    profile = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    need(
        profile.is_absolute(),
        tr(
            "Use an absolute CODEX_HOME and reopen Setup.",
            "请将 CODEX_HOME 设为绝对路径，再重新打开安装程序。",
        ),
    )
    return profile.resolve()


def check_path(env: Environment, target: Path) -> None:
    # A new Path entry is appended, never promoted above a user's tools.
    # Check the running process (including system Path) and the persisted
    # user Path separately, as a previous edit may not have reached this shell.
    commands = ("codex-session-rescue", "codex-session-rescue-mcp", "codex-session-rescue-id")
    extensions = {".exe", ".bat", ".cmd", ".com", ".ps1"}
    extensions.update(
        ext.lower()
        for ext in os.environ.get("PATHEXT", "").split(";")
        if ext.startswith(".") and ext[1:].isalnum()
    )
    for entries in (os.environ.get("PATH", "").split(";"), path_entries(env.read("Path"))):
        for entry in entries:
            if not entry.strip():
                continue
            if same_path(entry, target):
                break
            folder = Path(os.path.expandvars(entry.strip().strip('"')))
            for command in commands:
                if any((folder / (command + ext)).is_file() for ext in extensions):
                    raise Refusal(
                        tr(
                            f"PATH conflict for {command} in {folder}. Remove the older PATH entry or move {target} before it, then start Setup from a fresh terminal.",
                            f"PATH 冲突：{folder} 中的 {command} 会优先启动。请移除旧版 PATH 条目，或将 {target} 调至其前，再从新终端运行安装程序。",
                        )
                    )


class Registration(NamedTuple):
    registered: bool
    installed: bool
    enabled: bool


class Codex:
    def __init__(self, exe: Path, market: Path) -> None:
        self.exe = exe
        self.market = market
        self.profile: Path | None = None
        self.registration_details: str | None = None

    def command(self, *args: str) -> Json:
        result = subprocess.run(
            [str(self.exe), "plugin", *args, "--json"],
            capture_output=True,
            env=dict(os.environ, CODEX_HOME=str(self.profile or current_profile())),
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=60,
        )
        need(
            result.returncode == 0,
            tr(
                "Codex plugin command failed. Check CLI version and local plugin policy.",
                "Codex 插件命令失败。请检查客户端版本及本地插件策略。",
            ),
        )
        try:
            payload = json.loads(result.stdout)
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            raise Refusal(
                tr("Invalid JSON from Codex CLI.", "Codex CLI 返回的 JSON 无效。")
            ) from None
        need(isinstance(payload, dict), "Expected a JSON object from Codex CLI.")
        return payload

    def status(self) -> Registration:
        registered = installed = enabled = False
        self.registration_details = None
        market_entry = None
        for entry in self.command("marketplace", "list")["marketplaces"]:
            if entry["name"] == MARKET:
                need(
                    not registered and Path(entry["root"].removeprefix("\\\\?\\")) == self.market,
                    tr(
                        "Another marketplace uses this name. Check the original CODEX_HOME.",
                        "同名插件市场指向其他位置，请核对原来的 CODEX_HOME。",
                    ),
                )
                registered = True
                market_entry = entry
        for row in self.command("list", "--marketplace", MARKET)["installed"]:
            if row["pluginId"] != PLUGIN:
                continue
            source = row["source"]
            market_source = row.get("marketplaceSource")
            need(
                registered
                and not installed
                and source["source"] == "local"
                and Path(source["path"].removeprefix("\\\\?\\"))
                == self.market / "plugins" / "codex-session-rescue"
                and (
                    market_source is None
                    or (
                        market_source.get("sourceType") == "local"
                        and Path(market_source["source"].removeprefix("\\\\?\\")) == self.market
                    )
                )
                and row.get("installed", True) is True
                and type(row.get("enabled")) is bool,
                tr(
                    "Different or ambiguous plugin source. Check the original CODEX_HOME.",
                    "插件来源与本次安装不符或不明确，请核对原来的 CODEX_HOME。",
                ),
            )
            installed = True
            enabled = row["enabled"]
            self.registration_details = json.dumps([market_entry, row], sort_keys=True)
        return Registration(registered, installed, enabled)

    def switch(self, registered: bool, installed: bool, *, refresh: bool = False) -> None:
        current = self.status()
        if current.installed and not installed:
            self.command("remove", PLUGIN)
        if registered and not current.registered:
            self.command("marketplace", "add", str(self.market))
        if installed and (refresh or not current.installed):
            # The CLI enables the plugin as a side effect of add.
            need(not current.installed or current.enabled, "Cannot refresh a disabled plugin.")
            self.command("add", PLUGIN)
        if current.registered and not registered:
            self.command("marketplace", "remove", MARKET)
        need(
            self.status() == Registration(registered, installed, installed),
            "Cannot verify Codex plugin registration.",
        )


def change_env(
    env: Environment, key: str, new: Value, changes: list[tuple[str, Value, Value]]
) -> None:
    old = env.read(key)
    if old != new:
        changes.append((key, old, new))
        env.write(key, new)


def restore_env(env: Environment, changes: list[tuple[str, Value, Value]]) -> None:
    for key, old, new in reversed(changes):
        if env.read(key) == new:
            env.write(key, old)


def configure(
    env: Environment,
    root: Path,
    store: Path,
    receipt: Json,
    changes: list[tuple[str, Value, Value]],
    remove: bool,
) -> None:
    target = root / "bin"
    path = env.read("Path")
    entries = path_entries(path)
    if remove:
        if receipt["added_path"]:
            for index, entry in enumerate(entries):
                if entry == str(target):
                    entries.pop(index)
                    value = (
                        (";".join(entries), path[1])
                        if path and (entries or receipt["had_path"])
                        else None
                    )
                    change_env(env, "Path", value, changes)
                    break
        if env.read(HOME) == (receipt["store"], 1):
            original = receipt["original_home"]
            change_env(env, HOME, (original[0], original[1]) if original else None, changes)
    else:
        if not any(same_path(e, target) for e in entries):
            entries.append(str(target))
            change_env(env, "Path", (";".join(entries), path[1] if path else 2), changes)
            receipt["added_path"] = True
        current = env.read(HOME)
        # The previous installation wrote a literal REG_SZ. A different
        # value or registry kind belongs to the user, including a deletion.
        if "store" in receipt and current != (receipt["store"], 1):
            receipt["original_home"] = current
        if (
            current is None
            or current == (receipt.get("store"), 1)
            or not same_path(current[0], store)
        ):
            change_env(env, HOME, (str(store), 1), changes)


def move_parts(src: Path, dst: Path, moves: list[tuple[Path, Path]]) -> None:
    for part in PARTS:
        before, after = safe(src / part), safe(dst / part)
        if before.exists():
            need(not after.exists(), "Installation target occupied.")
            before.rename(after)
            moves.append((before, after))


def _tree_digest(folder: Path) -> str | None:
    """Bind the exact tree, including empty directories, without following links."""
    if not safe(folder).exists():
        return None
    need(folder.is_dir(), "Expected a directory during recovery.")
    entries: dict[str, str] = {}
    for directory, dirs, files in folder.walk(on_error=raise_os):
        for name in dirs:
            child = safe(directory / name)
            entries[child.relative_to(folder).as_posix() + "/"] = ""
        for name in files:
            child = safe(directory / name, file=True)
            entries[child.relative_to(folder).as_posix()] = checksum(child)
    return digest(pack(sorted(entries.items())))


def _upgrade_proof(root: Path, env: Environment, host: Codex, prior: bytes) -> str:
    """Compare the two observed states within one update. Never trust a leftover marker."""
    state = json.loads(prior)
    profile = current_profile()
    transaction = root / TRANSACTION
    need(
        profile == host.profile == Path(state["codex_home"])
        and host.market == root / "marketplace"
        and safe(root / RECEIPT, file=True).read_bytes() == prior
        and safe(transaction / "prior.json", file=True).read_bytes() == prior,
        "Cannot verify the original installation and profile.",
    )
    verify(root, state["files"])
    previous = safe(root / PREVIOUS)
    need(state["previous"] == previous.exists(), "Unexpected previous installation.")
    if previous.exists():
        verify(previous, state["previous_files"])
    need(
        host.status() == Registration(True, True, True) and host.registration_details is not None,
        "Cannot verify the original plugin registration.",
    )
    cache = profile / "plugins" / "cache" / MARKET / PLUGIN.split("@")[0]
    # A CLI may report a successful-looking enabled flag for a different
    # cached version. Compare both the full matching rows and the files.
    return digest(
        pack(
            [
                host.registration_details,
                _tree_digest(cache),
                _tree_digest(transaction),
                env.read(HOME),
                env.read("Path"),
            ]
        )
    )


def manage(
    payload: Path, root: Path, store: Path, env: Environment, host: Codex, remove: bool
) -> None:
    safe(payload)
    safe(root)
    need(root.name == "CodexSessionRescue" and root.parent.is_dir(), "Invalid setup destination.")
    state = safe(root / RECEIPT)
    previous = safe(root / PREVIOUS)
    transaction = safe(root / TRANSACTION)
    need(
        not transaction.exists(),
        tr(
            "Previous operation interrupted. Preserve the setup folder for recovery.",
            "上一次操作中断，请保留安装目录和临时文件以便恢复。",
        ),
    )
    # Read the receipt before invoking Codex. Even discovery must not run
    # in profile B when the installation is known to belong to profile A.
    profile = current_profile()
    need(
        root != profile and root not in profile.parents and profile not in root.parents,
        "Codex profile and installation directories must be separate.",
    )
    prior = safe(state, file=True).read_bytes() if state.exists() else None
    receipt: Json = json.loads(prior) if prior is not None else {}
    if prior is not None:
        need(
            receipt["format"] in (1, 2) and receipt["root"] == str(root), "Unexpected setup record."
        )
        if receipt["format"] == 2 or "codex_home" in receipt:
            saved_profile = receipt.get("codex_home")
            need(
                isinstance(saved_profile, str) and Path(saved_profile) == profile,
                tr(
                    "Wrong Codex profile. Reopen Setup with the original CODEX_HOME (unset it for the default profile). Changing the session folder does not switch profiles.",
                    "Codex 配置目录不匹配。请切回原来的 CODEX_HOME 后重新运行安装程序。原来使用默认目录时请取消该变量。修改会话目录不会切换配置。",
                ),
            )
    host.profile = profile
    status = host.status()
    if prior is not None:
        verify(root, receipt["files"])
        need(receipt["previous"] == bool(previous.exists()), "Unexpected previous installation.")
        if previous.exists():
            verify(previous, receipt["previous_files"])
    else:
        need(not remove and not previous.exists(), "Missing setup record.")
        old = inventory(root)
        legacy = preview(root, old)
        if not legacy:
            need(
                not status.registered
                and not status.installed
                and (not root.exists() or not any(root.iterdir())),
                "Existing installation is not owned by this installer.",
            )
        receipt = {
            "root": str(root),
            "previous": legacy,
            "previous_files": old,
            "added_path": False,
            "had_path": env.read("Path") is not None,
            "original_home": env.read(HOME),
        }
    if receipt.get("format") == 1 or (prior is None and receipt["previous"]):
        need(
            status.registered and status.installed,
            tr(
                "Cannot verify this earlier installation. Switch CODEX_HOME back to its original profile and verify the local plugin registration.",
                "无法确认旧版安装归属。请切回原来的 CODEX_HOME，检查该本地插件及市场是否仍已注册。",
            ),
        )
    if not remove:
        need(
            not status.installed or status.enabled,
            tr(
                "This plugin is disabled. Enable it yourself in Codex before updating, or choose Uninstall.",
                "插件已禁用。若要更新，请先在 Codex 中自行启用。也可直接卸载。",
            ),
        )
        check_path(env, root / "bin")
        # Version the private receipt so an older installer cannot ignore the binding.
        receipt.update(format=2, codex_home=str(profile))
        safe(store)
        need(
            store.is_dir()
            and safe(store / "sessions").is_dir()
            and store != store.parent
            and root not in store.parents
            and store not in root.parents
            and root != store,
            tr(
                "Choose a separate local directory containing sessions.",
                "请选择直接包含 sessions 的本地数据目录，不能与安装目录重叠。",
            ),
        )
        files = json.loads(safe(payload / "files.json", file=True).read_bytes())
        verify(payload, files)
    root.mkdir(exist_ok=True, mode=0o700)
    transaction.mkdir(mode=0o700)
    staged = transaction / "new"
    saved = transaction / "old"
    staged.mkdir()
    saved.mkdir()
    changes: list[tuple[str, Value, Value]] = []
    moves: list[tuple[Path, Path]] = []
    touched = False
    replacing_state = False
    proof = None
    refreshing = False
    try:
        if prior is not None:
            (transaction / "prior.json").write_bytes(prior)
        if not remove:
            for part in PARTS:
                shutil.copytree(payload / part, staged / part)
            verify(staged, files)
            if prior is not None and status.enabled and json.loads(prior)["format"] == 2:
                proof = _upgrade_proof(root, env, host, prior)
        if remove and not receipt["previous"]:
            touched = True
            host.switch(False, False)
        move_parts(root, saved, moves)
        if remove:
            if receipt["previous"]:
                move_parts(previous, root, moves)
                if status.enabled:
                    touched = True
                    host.switch(True, True, refresh=True)
            configure(env, root, store, receipt, changes, True)
            if previous.exists():
                previous.rmdir()
            state.unlink()
        else:
            move_parts(staged, root, moves)
            verify(root, files)
            configure(env, root, store, receipt, changes, False)
            touched = True
            refreshing = True
            host.switch(True, True, refresh=True)
            refreshing = False
            if receipt["previous"] and not previous.exists():
                previous.mkdir()
                move_parts(saved, previous, moves)
            receipt.update(files=files, store=str(store))
            replacing_state = True
            save(state, receipt)
    except Exception:
        # Never remove arbitrary files after a failed rollback.
        if replacing_state:
            if prior is not None:
                save(state, json.loads(prior))
            elif state.exists():
                safe(state, file=True).unlink()
        restore_env(env, changes)
        if touched and not status.registered:
            host.switch(False, False)
        for source, dest in reversed(moves):
            source.parent.mkdir(exist_ok=True)
            safe(dest).rename(safe(source))
        removed_disabled = False
        if touched and status.registered:
            if status.installed and not status.enabled:
                # The CLI cannot add a plugin in a disabled state. Do not
                # re-enable it if an uninstall failed after removing it.
                live = host.status()
                removed_disabled = not live.installed
                if not live.registered:
                    host.switch(True, False)
            else:
                try:
                    host.switch(True, status.installed, refresh=status.enabled)
                except (Refusal, OSError, subprocess.SubprocessError):
                    if not refreshing or proof is None:
                        raise
                    # Both adds can fail before changing anything. Preserve the
                    # original failure, but only release a proven clean rollback.
                if refreshing and proof is not None and prior is not None:
                    need(
                        proof == _upgrade_proof(root, env, host, prior),
                        tr(
                            "Could not verify restored plugin state. Preserve .setup-in-progress for inspection.",
                            "无法验证旧版恢复状态，请保留 .setup-in-progress 以便核查。",
                        ),
                    )
        if previous.exists() and not any(previous.iterdir()):
            previous.rmdir()
        shutil.rmtree(safe(transaction))
        if removed_disabled:
            raise Refusal(
                tr(
                    "Codex removed the disabled plugin before setup failed. Files were restored. Close Codex and retry Uninstall in the original profile.",
                    "卸载中断，Codex 已移除禁用的插件。程序文件已恢复。请关闭 Codex，使用原配置重试卸载。",
                )
            ) from None
        raise
    shutil.rmtree(safe(transaction))
    if remove and not any(root.iterdir()):
        root.rmdir()


@contextmanager
def exclusive() -> Iterator[None]:
    lib = ctypes.WinDLL("kernel32", use_last_error=True)
    create = lib.CreateMutexW
    create.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    create.restype = ctypes.c_void_p
    ctypes.set_last_error(0)
    handle = create(None, 0, "Local\\CodexSessionRescue-Setup")
    err = ctypes.get_last_error()
    need(handle, "Cannot lock the per-user installer.")
    try:
        need(err != 183, "Another installer is running.")
        yield
    finally:
        lib.CloseHandle(ctypes.c_void_p(handle))


def main() -> int:
    try:
        need(sys.argv[1:] in (["install"], ["uninstall"]), "Invalid setup operation.")
        payload = Path(__file__).resolve().parents[1]
        root = Path(os.environ["LOCALAPPDATA"]) / "CodexSessionRescue"
        store = Path(os.environ["RESCUE_INSTALL_STORE"])
        host = Codex(find_codex(), root / "marketplace")
        remove = sys.argv[1] == "uninstall"
        with exclusive():
            manage(payload, root, store, UserEnvironment(), host, remove)
        ctypes.WinDLL("user32").SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, ctypes.c_wchar_p("Environment"), 2, 1500, None
        )
        print(
            tr(
                "Removed this installation. A previous preview, if present, was restored. Restart Codex.",
                "已卸载本次安装。如存在旧预览版，已恢复旧版。请重启 Codex。",
            )
            if remove
            else tr(
                "Installed. Restart Codex, then ask which sessions take up the most space.",
                "安装成功。请完全退出并重启 Codex，新建对话后问「哪些会话最占空间？」。",
            )
        )
        return 0
    except Refusal as exc:
        print(str(exc))
    except Exception as exc:
        print(
            tr(
                "Setup failed. Close Codex, check access and retry. ",
                "操作失败，请关闭 Codex 并检查目录权限后重试。",
            )
            + type(exc).__name__
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
