# 隐私与本地数据

[中文首页](../README.md) · [English](#privacy)

| 操作 | 数据去向 |
| --- | --- |
| 用插件列出会话 | 当前页的编号、别名、统计和默认开启的短标题会返回给 Codex。宿主可能将它们发送给远端模型。标题可能摘自第一条消息。 |
| 用插件诊断或预览 | 本地服务读取选中的历史，返回汇总数字和兼容性信息。工具结果不包含原始媒体、完整会话 ID、确认码或本地目录。 |
| 使用独立 CLI | 诊断和清理在本机运行。报告、会话 ID 和确认码可能出现在终端或命令历史里。需要让统计也留在本机时，选择此方式。 |
| 生成和复核离线维护计划 | CLI 在本机检查活动和归档目录下其他会话的分段头，识别分叉引用。对相关的自包含子代理还会核对内嵌父记录头。检查不解析其他会话的消息正文，也不向插件或模型发送这些头部内容。 |
| 确认写入 | 工具先备份相关记录和完整的共享数据库。备份可能包含其他会话的内容。请放在数据目录之外的私密目录，避免公开同步。 |

**首次查询前隐藏标题。** 在用户环境变量中设置 `CODEX_SESSION_RESCUE_HIDE_TITLES=1`，完全退出并重启 Codex。这个开关优先于模型请求。也可单次要求「隐藏标题」，仅对按该选项执行的查询生效。之后隐藏标题无法撤回已发送的结果。

**清理范围。** 默认保留用户附件。选择 `include-user` 会额外移除支持的附件内容和引用。外部文件、文字记录、部分预览路径和备份仍可能包含敏感信息。工具不提供安全擦除，也无法删除服务端数据。

**反馈问题时**，请使用[合成演示](../README.md#快速体验)复现。可提供版本、操作系统、清理策略和脱敏错误类型。请勿上传原始会话、数据库、标题列表、真实路径、备份、凭据或确认码。卸载安装包会保留会话和备份。

# Privacy

[English README](../README_EN.md) · [Plugin settings](plugin.md#hide-titles)

| Action | Where the data goes |
| --- | --- |
| List sessions with the plugin | Codex receives row numbers, aliases, statistics and, by default, short titles for the current page. Titles can contain opening message text. The host may send these results to a remote model. |
| Diagnose or preview with the plugin | The local service reads the selected history and returns aggregate counts and compatibility information. Tool results omit raw media, full session IDs, confirmation codes and local directory paths. |
| Use the standalone CLI | Diagnostics and maintenance run locally. Reports, session IDs and codes may appear in the terminal or shell history. Use the CLI to keep statistics on the computer. |
| Prepare and verify offline maintenance | The CLI checks other active and archived rollout headers locally for fork references. For a related self-contained subagent it also checks the embedded parent header. This check does not parse other conversations' messages or send header data to the plugin or model. |
| Confirm a write | Backups include the relevant records and full shared databases, which can contain other sessions. Use a private, unsynchronized vault outside the data directory. |

**To hide titles before the first query**, set the user environment variable `CODEX_SESSION_RESCUE_HIDE_TITLES=1` and completely restart Codex. It overrides model arguments. You can also request hidden titles for a single listing. This only applies to calls made with that option. Changing the setting cannot retract previous results.

**Cleanup scope.** The default policy keeps user attachments. The `include-user` policy also removes supported attachment content and references. External files, text, some preview paths and backups can retain sensitive information. Cleanup does not securely erase data or delete server-side records.

**When reporting a problem**, try the [synthetic demo](../README_EN.md#install-from-this-source-tree). Share versions, operating system, policy and a redacted error category. Keep rollouts, databases, titles, real paths, backups, credentials and codes private. Uninstalling leaves sessions and backups in place.
