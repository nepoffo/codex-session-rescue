# Windows x64 · 安装与卸载

**Codex Session Rescue** 已更名为 **ThreadBuoy**。从 Windows Beta 安装包升级时，保留原 Codex 配置和会话数据目录，直接选择「一键安装 / 更新」，无需先卸载。命令、插件 ID 和安装目录保持不变。

需要 Windows 10/11 x64、.NET Framework 4.8 和支持本地插件命令的 Codex 客户端。安装程序内置 Python 和 zstandard，无需管理员权限、系统 Python 或在线下载依赖。

**安装包未签名。** 从本仓库的 **Releases → v0.2.0 → Assets** 下载 `SessionRescueSetup.exe` 和 `SHA256SUMS.txt`，放在同一目录中。在该目录打开 PowerShell，运行下列命令，核对两行哈希值是否一致。也可以使用单独的 `SessionRescueSetup.exe.sha256`。校验值只能检查文件是否一致，请另行确认下载来源。若结果为空、不匹配或来源不明，请停止安装。保留 Windows 的安全防护。

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath .\SessionRescueSetup.exe).Hash.ToLowerInvariant()
Get-Content -LiteralPath .\SHA256SUMS.txt | Select-String '  SessionRescueSetup\.exe$'
```

![中文安装窗口，示例路径用于演示](assets/windows-zh.png)

*ThreadBuoy v0.2.0 安装界面。图中路径仅为示例，实际目录以本机配置为准。*

1. 保存工作并完全退出 Codex，运行核对过的安装程序。
2. 确认会话数据目录直接包含 `sessions`。尚未创建过本地对话时，请先完成一次对话。
3. 点击「一键安装 / 更新」。完成后重启 Codex，新建对话问「哪些对话最占空间？」。桌面端若仍沿用旧环境，可注销系统后重新登录。
4. 卸载时使用原来的 Codex 配置，退出客户端后再次运行安装程序并选择「卸载」。会话、附件和备份会保留。如安装前有可识别的本地虚拟环境预览版，卸载会恢复其文件。

**标题默认显示。** 当前页的短标题和占用统计会返回给模型，标题可能含首条消息片段。可以说「隐藏标题，列出最大的五条会话」。若要持续隐藏，请在用户环境变量中设置 `CODEX_SESSION_RESCUE_HIDE_TITLES=1` 后彻底重启宿主。详情见[隐私设置](plugin.zh-CN.md#隐藏标题)。

## 配置与会话目录

安装到 `%LOCALAPPDATA%\CodexSessionRescue`，在用户 PATH 添加其中的 `bin` 目录，注册本地市场 `session-rescue-local` 和插件。安装不会运行清理命令。新终端可使用 `codex-session-rescue --help`。

安装目录的 `runtime` 中保留项目、CPython、python-zstandard 和 [Zstandard](../installer/windows/ZSTD-LICENSE.txt) 的许可文件。

- `CODEX_HOME` 决定 Codex 在哪里注册插件。安装器把实际配置目录记入本地 `setup-state.json` 的 `codex_home` 字段。更新和卸载前先核对该目录。切换配置后，请在终端中将 `$env:CODEX_HOME` 设回原来的绝对路径，再从同一终端启动安装程序。原来用默认配置时，运行 `Remove-Item Env:CODEX_HOME -ErrorAction SilentlyContinue` 即可在当前终端恢复默认目录。旧收据无此字段时，只有原配置仍登记了同来源市场和已安装插件，才可更新或卸载。旧虚拟环境预览版也要求验证相同归属。
- `CODEX_SESSION_RESCUE_HOME` 是安装窗口中选择的会话数据目录。修改它不会切换插件配置。安装后若自行更改，再更新到这个目录，卸载时会保留你的新设置。若更新时另选目录，卸载会恢复最近一次由用户设置的值。安装器不会重排 PATH，卸载只移除它自己添加且仍可识别的条目。

## 安装遇到问题

- **插件已禁用**时可直接卸载。更新会暂停，因为 Codex 的重新注册命令会启用插件。只有确实希望启用时，才在 Codex 中手动启用后重试。如果卸载中断且 Codex 已经移除禁用的插件，安装器不会为回滚而重新启用它。请使用原配置重试卸载。
- **PATH 冲突**时，在新终端运行 `where.exe codex-session-rescue-mcp`，或换成提示中的启动器名称，核对实际顺序。将旧版目录从 PATH 移除或调到本次安装的 `bin` 之后，再从新终端重试。三个启动器是 `codex-session-rescue`、`codex-session-rescue-id` 和 `codex-session-rescue-mcp`。路径冲突不阻止卸载。
- 若更新时插件注册失败，安装器会尝试恢复旧版。即使重新注册旧版也报错，只要本次更新能核实原配置、注册来源和版本、缓存、收据、文件与用户设置都已恢复，仍可在故障排除后重新更新或卸载。更新本身仍会显示失败。
- 遇到异源同名市场或插件、目录重定向或文件被修改时会停止。若恢复状态无法核实、进程被强制中断或之前已遗留 `.setup-in-progress`，安装器会保留现场并停止。请保留安装目录和收据，**不要手动删除事务目录或标记来绕过检查**。请勿在程序目录中存放会话或备份。

# Windows x64 setup

**Codex Session Rescue** is now **ThreadBuoy**. To upgrade an existing Windows beta installation, use the original Codex profile and session data directory, then choose **Install / Update**. You can upgrade in place. The commands, plugin ID and installation directory are unchanged.

Use Windows 10/11 x64 with .NET Framework 4.8 and Codex CLI support for local marketplaces.

**The installer is unsigned.** Download `SessionRescueSetup.exe` and `SHA256SUMS.txt` from this repository under **Releases → v0.2.0 → Assets**. In PowerShell, run these commands in the download directory and compare the two hashes. A separate `SessionRescueSetup.exe.sha256` is also available. A checksum only verifies file integrity. Verify the source independently. Stop if the result is missing, the hashes differ or the source is uncertain. Keep Windows protections enabled.

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath .\SessionRescueSetup.exe).Hash.ToLowerInvariant()
Get-Content -LiteralPath .\SHA256SUMS.txt | Select-String '  SessionRescueSetup\.exe$'
```

![English setup window with an example data directory](assets/windows-en.png)

*The ThreadBuoy v0.2.0 installer with an example path. Your directory depends on your local settings.*

Close Codex and run Setup. Confirm the data directory containing `sessions`, choose **Install / Update**, then restart Codex. Open a new chat and ask “Which conversations take up the most space?”

**Titles are on by default.** The model receives short titles and usage statistics. Titles may include opening message text. Ask to hide titles for a particular listing, or set the user variable `CODEX_SESSION_RESCUE_HIDE_TITLES=1` and fully restart the host for a persistent override. See [privacy settings](plugin.md#hide-titles) and [offline maintenance](plugin.md#4-continue-offline-only-if-you-choose).

## Profiles and data directories

The installer uses `%LOCALAPPDATA%\CodexSessionRescue`, adds its `bin` directory to the user PATH and registers the local marketplace and plugin through the Codex CLI. It never runs cleanup. For removal, close Codex and run the installer again using the original profile. Choose **Uninstall**. Sessions, attachments and backups are retained. A recognized earlier Python preview is restored if present.

- `CODEX_HOME` selects the Codex registration profile. The local setup receipt records its resolved directory as `codex_home`. For updates and removal, set `$env:CODEX_HOME` to that original absolute path and start Setup from the same terminal. If you used the default profile, run `Remove-Item Env:CODEX_HOME -ErrorAction SilentlyContinue` in that terminal. For receipts without profile information or earlier virtual environment previews, Setup requires a matching local marketplace and installed plugin in the current profile.
- `CODEX_SESSION_RESCUE_HOME` selects the session data directory in the installer. You may change it independently. If you change the setting manually and update using that directory, removal keeps your new setting. If you then select a different directory in Setup, removal restores your last manual value. Setup preserves PATH order and removes only its own identifiable addition.

## Troubleshooting setup

- A disabled plugin can be uninstalled directly. Updates stop because registering it again would enable it. Enable it yourself first if you want to update. If Codex removed a disabled plugin before an uninstall failed, Setup will not reactivate it during rollback. Retry removal in the original profile.
- If an earlier launcher would win in PATH, check the reported name with `where.exe codex-session-rescue-mcp` or the corresponding CLI or ID command. Remove the old PATH entry or put it after the installed `bin`, then retry in a fresh terminal. A conflict does not prevent removal.
- If plugin registration fails during an update, Setup tries to restore the earlier installation. If registering that copy also reports an error, a retry or uninstall is possible once the fault clears and Setup has verified the original profile, registration source and version, cache, receipt, files and user settings during the same update. The attempted update still reports failure.
- A conflicting source, redirected installation path or modified files require review. Setup preserves any existing `.setup-in-progress` directory and stops after an interruption or an unverified recovery. Keep the installation, receipt and transaction directory. **Do not delete a marker manually to bypass the check.** Keep private data outside the installation directory.

## Build from source

Use Python 3.13+ and the x64 .NET Framework C# compiler on Windows. From the source root run

```powershell
python -I -B installer/windows/build.py --cache .\build\deps --out .\dist\SessionRescueSetup.exe
```

The builder obtains the [CPython 3.13.17 embeddable x64 distribution](https://www.python.org/downloads/release/python-31317/) and the [zstandard 0.24.0 CPython 3.13 x64 wheel](https://pypi.org/project/zstandard/0.24.0/#files). It checks pinned SHA-256 digests before extraction. Both artifacts may be placed in the cache ahead of time. Add `--offline` to prohibit downloads. Supply a fresh destination file on each build. The compiled setup embeds a ZIP of the application, launchers, runtime, licenses and local marketplace. No checkout, developer profile or virtual environment is bundled.

The installed `runtime` directory includes the project license, the CPython distribution license, the python-zstandard wheel license and the [Zstandard license](../installer/windows/ZSTD-LICENSE.txt) for the native library.

For regression tests use `python -m unittest discover -s tests -v` in a development environment with the project installed. Setup tests use fake environment values and a simulated Codex host. The installed CLI retains the same backup, process, confirmation and rollback requirements as the source build.
