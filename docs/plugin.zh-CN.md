# ThreadBuoy for Codex

[English](plugin.md) · [独立 CLI](../README.md) · [存储兼容范围](architecture.md)

旧会话太长、难以打开时，可以新建一个对话，按大小或最近修改时间查找本地会话，再比较两种清理范围。插件只做列表、诊断和预览。实际修改仍由用户在客户端完全退出后，通过独立 CLI 操作。

用当前源码安装时，插件在本地市场 **ThreadBuoy Local** 中显示为 **ThreadBuoy for Codex**。已发布的 `v0.2.0-beta.1` 仍在 **Session Rescue Local** 中显示为 **Codex Session Rescue**。插件和市场的 ID 不变，已安装的用户无需因更名重装。

**默认显示标题。** 工具把当前页的短标题、编号、内部别名和统计信息返回给宿主和模型。标题可能包含首条消息片段或个人信息。别名用于跨轮次识别同一条会话，聊天列表里只需看标题和编号。宿主可能将结果发给远端模型。插件不会用会话正文补全标题，也不会返回完整会话 ID、环境变量值、原始媒体或确认码。需要让全部统计留在本机时，请使用独立 CLI。

## Windows x64 一键安装

按[安装说明](windows.md)核对下载来源和校验值，完全退出 Codex。双击 `SessionRescueSetup.exe`，核对数据目录，点击「一键安装 / 更新」，完成后重启 Codex。可以跳过下面三个手动步骤，直接[按编号选择](#在聊天里按编号选择)。

## 1. 从当前源码安装

使用包含 `.agents/plugins/marketplace.json` 和 `plugins/codex-session-rescue/` 的可信源码目录或解压后的源码分发包。此版本的插件清单和 MCP 服务使用 `0.2.0-beta.1`，Python 包和 CLI 使用 `0.2.0b1`。单独安装 wheel 可获得三个命令行入口，注册本地插件还需要上述源码文件。

使用 Python 3.13 或更高版本，在源码根目录打开 PowerShell。建议使用新的虚拟环境，避免与旧版启动器冲突。保留这份源码和虚拟环境，避免移动后桌面找不到入口。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
$Scripts = (Resolve-Path .\.venv\Scripts).Path
$env:PATH = "$Scripts;$env:PATH"
Get-Command codex-session-rescue-mcp, codex-session-rescue
python -m unittest discover -s tests -p test_plugin.py -v
```

离线安装可使用[本地 wheel 目录](zh-CN.md#安装与体验)。本次没有增加 MCP SDK 或其他运行依赖。测试命令会启动真实的 STDIO 子进程，使用临时合成数据，无须启动 Codex 或指定个人目录。

## 2. 在本机设置数据目录

只需提供直接包含 `sessions` 的目录。工具不会尝试从项目位置、用户目录或 Codex 客户端配置推断路径。缺少配置或使用相对路径时，工具会拒绝访问。不要把路径发到聊天中。

```powershell
$Store = Read-Host '输入直接包含 sessions 的本地目录'
$env:CODEX_SESSION_RESCUE_HOME = (Resolve-Path -LiteralPath $Store -ErrorAction Stop).Path
Test-Path -LiteralPath (Join-Path $env:CODEX_SESSION_RESCUE_HOME 'sessions') -PathType Container
```

确认最后一条命令返回 `True`。上面设置的环境变量只影响当前终端和它新启动的进程。

**Windows 桌面常驻用户**可以打开系统的「编辑帐户的环境变量」。在用户 `Path` 中新增一行，填入 `$Scripts` 对应的绝对目录。同时新建用户变量 `CODEX_SESSION_RESCUE_HOME`，值为刚才选定的数据目录绝对路径。只使用可信目录。在新终端运行 `Get-Command codex-session-rescue-mcp`，核对命中的启动器。彻底退出桌面端及其后台进程后重新启动。若仍沿用旧环境，可注销系统后重新登录。停用时可移除上述两项用户设置。

插件安装后会复制到缓存目录。宿主通过自己进程的 PATH 启动 `codex-session-rescue-mcp`，通过 `env_vars` 转发数据目录和可选的隐私开关。插件不依赖工作目录、源码根目录或机器专属路径，无须编辑缓存。

### 隐藏标题

- 本次查看时说「隐藏标题，列出占用最大的五个会话」。工具收到 `include_titles=false` 时会跳过标题索引，仍可按编号选择。
- 如需持续隐藏，在用户环境变量中设置 `CODEX_SESSION_RESCUE_HIDE_TITLES=1`，完全退出并重新启动宿主。此设置优先于模型参数。要恢复默认显示，移除该变量后重启。隐藏设置仅影响后续查询。

## 3. 注册并安装插件

在源码根目录，用目标用户自己的 Codex 配置执行以下命令。这一步会注册本地 marketplace 并安装插件。仅运行独立测试时可跳过。

```powershell
codex plugin marketplace add (Get-Location).Path --json
codex plugin add codex-session-rescue@session-rescue-local --json
codex plugin list --marketplace session-rescue-local --json
```

重启宿主并新建对话。以上命令面向 Codex CLI `0.180.0-alpha.5.1`。项目采用 [Codex 兼容清单与本地 marketplace](https://developers.openai.com/plugins/build/plugins) 以及 [STDIO 环境变量转发](https://developers.openai.com/codex/mcp)。不同宿主版本和本机管理策略可能影响可用性。

## 在聊天里按编号选择

1. 说「帮我看看哪些对话最占空间」。表格默认显示编号、标题、磁盘占用、距上次修改的天数和分段数。
2. 回复列表里的会话编号，例如 `2`。插件诊断所选会话，展示磁盘占用、全部媒体和活跃重放估算。
3. 接下来回复的是**预览范围**。选 `1` 只预览清理工具媒体并保留用户附件，`2` 同时预览移除用户附件，`3` 比较两种策略，`0` 停止。选择不会写入。
4. 预览标注「仅可估算」时，仍可比较两种范围，但当前 CLI 无法写入。如果连预览也被拒绝，则无法确认节省量。可以换一条会话或停止。文件发生变化时请刷新列表，确认目标后再继续。

这是聊天中的编号问答。若一开始就指定了会话和策略，助手可以直接预览。若希望逐步选择，请说「等我选编号和范围」。

| 工具 | 参数和用途 |
| --- | --- |
| `list_sessions` | `sort` 可选 `largest` 或 `recent`，默认按大小排序。`limit` 为 1 至 20，默认 10。`offset` 从 0 开始，下一页用 `next_offset`。`include_titles` 默认为 `true`，`titles_included` 表明本页是否启用了标题查询。 |
| `diagnose_session` | 使用最近一页的 `number` 或本连接已列出的 `alias`，二选一。返回诊断结果及预览范围选项。 |
| `preview_cleanup` | 同样用 `number` 或 `alias` 选择目标。`policy` 默认为 `tools`，可指定 `include-user`。比较时分别调用两次。 |

## 如何理解预览

诊断、只读估算和实际写入有不同的兼容范围。对于能验证结构的 0.x 分页记录，预览支持单段、多版本续接、已识别的代理通信元数据，以及带有完整父会话副本头和明确继承边界的单段子代理记录。子代理统计包含其文件中的继承副本，不会打开父会话，也不能把两个会话的图片数相加当作独立图片总数。

| 结果 | 可做的事 |
| --- | --- |
| `write_status=blocked`，无 `preview_blocker` | 可以只读比较策略。`write_blockers` 标明版本、代理元数据或继承结构等写入限制。不要依据估算执行清理。 |
| `write_status=unchecked` | 记录通过格式检查。仍需离线 CLI 重新核对索引、备份和写入条件。 |
| `preview_blocker` 或 `unsupported_history` | 当前格式或所选策略不能安全估算。查看返回的原因，例如未识别的记录、错误的续接边界、缺失的快照元数据或不能安全转换的媒体。 |

[CLI 的写入范围](architecture.md)按具体版本和文件结构限定。支持的旧版代理通信记录会原样保留。子代理还需通过父子关系索引和继承边界校验。

本地服务流式读取普通及压缩记录，在内存中验证分段身份、序号和偏移，按 CLI 的媒体规则逐条模拟，不落盘解压内容。活跃估算只重放续接链中的记录，每次遇到有效上下文压缩，就用替换历史重置结果。全部存储量还包括重复快照及不再续接的旧尾部。计数为零的项目可能省略。实际上下文与 token 数仍取决于客户端。

`decoded_record_savings` 只统计发生变化的解压后记录。子分段头偏移修正、重新压缩、索引更新和备份空间都不在其中。`active_after` 表示按所选策略模拟后的重放估算。工具音频已有转写会保留为文本。如果某条用户音频的转写会改动用户原话，相关策略会被拒绝。预览成功并不保证能写入。

列表默认从 `session_index.jsonl` 查询名称，缺失时只读查询 `state_5.sqlite` 已落盘的标题，不读写 WAL 或共享内存文件。刚改名的标题可能滞后。标题限制为一行、最多 64 个字符，会遮盖常见路径和 ID，仍可能含敏感文字。缺失时显示「标题不可用」，重名时按编号选择。

编号只对应最近返回的那一页。诊断或预览时对选中会话做前后校验，成功后在当前连接内保留文件摘要。文件变化时应舍弃本次比较，等会话空闲后重新列出并选择。切换服务进程也需要重新列出。检查期间不锁定客户端。

## 4. 按需转到离线 CLI

仅在预览成功且 `write_status=unchecked` 时继续。`blocked` 表示当前工具不支持写入。

选择策略后，可让助手提供离线命令，命令中会填好所选会话的内部别名。请自行完全退出 Codex、ChatGPT、相关 IDE 后台及终端客户端。打开新的私密 PowerShell 终端。以下占位符对应助手提供的别名。完整 ID 仅写到当前命令管道，不要将它、计划或确认码发回聊天。

```powershell
$Alias = '<所选会话的内部别名>'
$Session = codex-session-rescue-id --show-id $Alias
if ($LASTEXITCODE -ne 0) { throw '别名解析失败' }
$Store = $env:CODEX_SESSION_RESCUE_HOME
$Vault = Read-Host '输入数据目录之外的专用私密备份目录'
$Policy = 'tools'
$Rescue = 'codex-session-rescue'
& $Rescue diagnose $Session --home $Store
& $Rescue plan $Session --home $Store --vault $Vault --policy $Policy
```

只有明确愿意从历史中移除用户附件时，才把策略改为 `include-user`。正式计划需要在本地重新核对。备份含完整共享数据库，可能包含其他会话的隐私内容。后续按[独立 CLI 使用指南](zh-CN.md#先预演再确认)操作。写入仍需通过 Windows 进程检查、互斥锁、备份验证及用户确认。

## 常见问题

- 只有 Skill 没有工具时，核对桌面进程的 PATH、启动器版本和缓存中的插件版本。更新后从同一可信源码目录重新安装。
- 收到 `configuration_required` 或 `store_unavailable` 时，在本机核对绝对路径及宿主环境。工具参数无法更改目录。
- 收到 `list_first` 或 `session_changed` 时，先刷新列表再选择。若记录还没写完或格式不支持，可退出客户端后再用 CLI 诊断。
- 极长会话可能超出宿主的调用时限，可用独立 CLI 完成更耗时的检查。插件没有后台监控任务。
