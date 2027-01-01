# 更新记录 · Changelog

## v0.2.1

**保护仍被分叉引用的父会话。** 通过 Windows 安装包安装 v0.2.0 的用户可[原地升级](docs/windows.md)。旧版清理或回滚父会话后，分叉记录的字节位置可能失效，导致分叉无法继续对话。

- 离线 CLI 检查活动及归档会话的分段头和状态库。发现依赖或无法核实依赖时，停止清理和回滚。若预演后新建了分叉，旧确认码不能继续使用。
- 中断恢复会核对分叉引用的记录序号和字节位置。若原始分段与历史库均与备份一致，且索引验证通过，只更新备份记录。
- 这次更新不会自动修复已损坏的分叉。请保留父会话、分叉和完整备份，参阅[恢复说明](docs/recovery.md)。写入前仍需完全退出 Codex。

**Protect parent histories referenced by forks.** Windows users can [upgrade in place](docs/windows.md#windows-x64-setup) from v0.2.0. Earlier versions could invalidate a fork’s byte offset during parent cleanup or rollback, leaving the fork unable to resume.

- The offline CLI checks active and archived history headers against the state database. It blocks cleanup and rollback if it finds a dependency or cannot verify the references. Creating a dependent fork invalidates an earlier confirmation code.
- Interrupted operations check the referenced record ordinal and byte offset before restoring a fork boundary. When the original segments and history database match their backups and the index checks pass, only the vault record changes.
- This update cannot automatically restore damaged forks. Keep the parent, forks and complete backup together and see [recovery](docs/recovery.md). Close all Codex clients before writing.

## v0.2.0

**ThreadBuoy 首个正式版**（原名 Codex Session Rescue）。Windows Beta 用户可[原地升级](docs/windows.md)。原命令、插件 ID 和安装目录保持不变。

- **从新对话检查旧会话。** [只读插件](docs/plugin.zh-CN.md)可按编号诊断会话、预览两种清理策略。实际清理需要退出客户端并在离线 CLI 中确认。
- **修复用户图片兼容性。** 选择 `include-user` 时，工具会核对会话记录中的 `image_url` 和 SQLite 中的 `url`，支持本地图片与内嵌图片混用。数据不一致时停止写入。默认策略仍保留用户附件。
- **改进升级失败恢复。** 如果注册插件失败，安装器会核实旧版文件、设置、缓存与注册信息。确认完全恢复后，可在故障排除后重试或卸载。状态不明时保留事务目录供排查。
- **修正 Windows 文件版本。** 安装器和三个启动器的文件版本均为 `0.2.0.2`，高于 Beta 的 `0.2.0.1`。产品版本为 `0.2.0`。

**First stable release under the ThreadBuoy name**, formerly Codex Session Rescue. Users of the Windows beta installer can [upgrade in place](docs/windows.md#windows-x64-setup). Existing commands, plugin ID and installation directory remain unchanged.

- **Inspect older sessions from a new chat.** The [read-only plugin](docs/plugin.md) lets you pick a session by number and compare two cleanup options. Close the clients and confirm a fresh plan in the offline CLI to make changes.
- **Handle mixed user images.** With `include-user`, ThreadBuoy checks `image_url` in session events against `url` in SQLite. It accepts mixed local and inline images and stops on inconsistent data. The default policy keeps user attachments.
- **Retry failed upgrades.** If plugin registration fails, Setup verifies the previous files, settings, cache and registration. Once restoration is confirmed and the fault clears, you can retry or uninstall. Setup preserves the transaction directory when it cannot verify recovery.
- **Advance the Windows file version.** Setup and all three launchers now use file version `0.2.0.2`, up from `0.2.0.1` in the beta. The product version is `0.2.0`.

## v0.2.0-beta.1

**预发布版** · 插件与 MCP 服务 `0.2.0-beta.1` · Python 包与 CLI `0.2.0b1`

- **新对话里查旧会话。** [Codex 插件](docs/plugin.zh-CN.md)按大小或最近修改时间列出会话。可以通过编号查看媒体统计，比较两种清理策略。插件只读，默认显示当前页短标题。可[持续隐藏标题](docs/privacy.md)。
- **Windows x64 安装包。** [安装程序](docs/windows.md)内置 Python 和压缩依赖，支持安装、更新和卸载。更新和卸载会核对原 Codex 配置。插件禁用后仍可卸载。安装包未签名。
- **扩展历史记录兼容范围。** 支持更多旧版分页记录、多个受支持版本续接的历史，以及可验证继承边界的部分子代理记录。预览和写入分别检查兼容性。可估算的会话可能仍禁止写入。
- **从预览转到离线操作。** 可在本机通过别名找到所选会话。实际写入仍需退出客户端，在私密终端重新生成计划并确认。已有的批次回滚与中断恢复流程继续适用。

**Prerelease** · Plugin and MCP server `0.2.0-beta.1` · Python package and CLI `0.2.0b1`

- **Inspect older sessions from a new chat.** The [read-only plugin](docs/plugin.md) lists sessions by size or recency. Pick a number to diagnose a session and compare two cleanup options. Short titles appear by default. You can [hide them persistently](docs/privacy.md#privacy).
- **Install on Windows x64.** [Setup](docs/windows.md#windows-x64-setup) bundles Python and compression support. Updates and removal verify the original Codex profile. You can uninstall a disabled plugin. The beta installer is unsigned.
- **Read more session layouts.** Support includes additional legacy builds, mixed histories across supported versions and selected subagent histories with verifiable inherited records. A successful preview may still be read-only. See the [write prerequisites](docs/architecture.md).
- **Continue offline.** Resolve a selected session alias locally. Close clients and review a fresh CLI plan before confirming any write. Batch rollback and interrupted-write recovery remain available.

## v0.1.0

首个离线 CLI 版本，提供会话诊断、在副本上预演、确认清理、批次回滚与中断恢复。

Initial offline CLI with diagnostics, rehearsals on copies, confirmed cleanup, batch rollback and recovery after interruption.
