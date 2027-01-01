# 更新记录 · Changelog

## 未发布 · Unreleased

Codex Session Rescue 更名为 **ThreadBuoy**，插件显示为 **ThreadBuoy for Codex**。原有命令、插件 ID 和安装目录不变。已发布的安装包仍使用原名，无需重装。

Codex Session Rescue is now **ThreadBuoy**. The plugin appears as **ThreadBuoy for Codex**. Commands, plugin IDs and installation paths stay the same. Published installers retain the original name. No reinstall is needed.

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
