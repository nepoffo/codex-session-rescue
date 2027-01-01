# ThreadBuoy

[![稳定版 v0.2.1](https://img.shields.io/badge/Stable-v0.2.1-green)](https://github.com/nepoffo/threadbuoy/releases/tag/v0.2.1)
[![只读插件](https://img.shields.io/badge/Plugin-read--only-0F766E)](docs/plugin.zh-CN.md)
[![MIT 许可证](https://img.shields.io/badge/License-MIT-blue)](LICENSE)
[![Windows x64 安装说明](https://img.shields.io/badge/Platform-Windows%20x64-0078D4)](docs/windows.md)

**简体中文** | [English](README_EN.md)

**[下载 ThreadBuoy v0.2.1](https://github.com/nepoffo/threadbuoy/releases/download/v0.2.1/ThreadBuoySetup.exe)**（Windows x64，未签名） · [SHA-256 校验清单](https://github.com/nepoffo/threadbuoy/releases/download/v0.2.1/SHA256SUMS.txt)

**清理不再需要的媒体，保留不想失去的对话。**

旧对话太长，连打开都费劲？在新对话里用 **ThreadBuoy for Codex** 找出占用最大的会话，比较保留和移除用户附件的影响。需要清理时，用**离线命令行工具**在副本上预演，确认后再写入。清理保留原会话 ID、文字消息和顺序，支持按批次回滚。

[Windows 安装](docs/windows.md) · [插件用法](docs/plugin.zh-CN.md) · [离线 CLI](docs/zh-CN.md) · [隐私](docs/privacy.md) · [更新记录](CHANGELOG.md)

> **分叉会话保护**　如果分叉仍引用父会话的历史，v0.2.1 会阻止清理或回滚父会话。即使分叉已归档，引用也可能仍然存在。若分叉已无法打开，请保留父会话、分叉和完整备份，参阅[恢复说明](docs/recovery.md)。

## 安装方式

ThreadBuoy 原名 Codex Session Rescue。已通过 Windows 安装包安装 v0.2.0 或 Beta 版的用户可用原 Codex 配置直接升级，无需先卸载。以下两种方式均适用于 Windows 10/11 x64。

### 人工智能版

把[这个链接](docs/windows.md)发给你的 Codex，让它自己帮你装。

右键复制链接，和下面这句话一起发过去。

> 帮我安装 ThreadBuoy。请按链接里的说明检查环境，从仓库的 Releases 下载 v0.2.1 安装包和 SHA256SUMS.txt，核对 SHA-256。核对通过后，告诉我安装包在哪、退出 Codex 后该点什么。请保留我正在进行的工作，不要读取或清理会话。

### 能工智人版

1. 确认已安装 .NET Framework 4.8，且 Codex 支持本地插件。安装包内置 Python 和压缩依赖。
2. 在 [v0.2.1 发布页](https://github.com/nepoffo/threadbuoy/releases/tag/v0.2.1)的 **Assets** 下下载 `ThreadBuoySetup.exe` 和 `SHA256SUMS.txt`，放进同一文件夹。
3. 在该文件夹打开 PowerShell，运行下面两行命令。安装包未签名，请确认下载来源。两行哈希值应完全一致，缺失或不一致时请停止安装。

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath .\ThreadBuoySetup.exe).Hash.ToLowerInvariant()
Get-Content -LiteralPath .\SHA256SUMS.txt | Select-String '  ThreadBuoySetup\.exe$'
```

### 最后一步，两位都要动手

保存工作并完全退出 Codex，双击 `ThreadBuoySetup.exe`，确认数据目录直接包含 `sessions` 文件夹，点击「一键安装 / 更新」。完成后重新打开 Codex。需要看图操作或卸载时，参阅 [Windows 图文教程](docs/windows.md)。

## 在新对话里预览

新建对话，试着说「隐藏标题，列出占用最大的五条会话，等我选编号」。选好会话后，回复 `1` 预览保留用户附件，`2` 预览同时移除用户附件，`3` 比较两种方案，或 `0` 停止。

**插件只读。** 默认情况下，当前页的短标题会随统计信息返回给模型，标题可能包含首条消息片段。可[设置持续隐藏标题](docs/plugin.zh-CN.md#隐藏标题)。如果统计也需要留在本机，请直接使用离线 CLI。

![合成会话的活跃条目估算从 39,224 字节降至 6,304 字节。若同时移除用户附件，估算为 760 字节。](docs/assets/replay-zh.svg)

上图来自下方演示的合成会话。默认策略保留了用户上传的一张图片。图中按重放条目的 JSON 字节数估算，实际磁盘占用、Token 用量和响应速度会因会话与客户端而异。

## 快速体验

准备好 Python 3.13 或更新版本，在源码根目录打开 PowerShell，运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe tests/demo.py
.\.venv\Scripts\codex-session-rescue.exe --help
```

演示会在临时目录里生成两个虚构会话，依次运行 `list`、`diagnose` 和 `plan`。它不需要访问你的 Codex 数据，退出后会移除样本。离线安装步骤见[中文使用指南](docs/zh-CN.md)。

## 先看哪些数据

如果你想知道某条会话为什么占用了大量磁盘空间，可以先看 `disk_bytes` 和 `stored_items`。如果你关心继续对话时可能带上多少历史媒体，重点看 `active_estimate`。

| 指标 | 含义 |
| --- | --- |
| `disk_bytes` | 会话文件实际占用的磁盘字节数，压缩文件按压缩后大小计算 |
| `decoded_bytes` | 解压后的全部记录，包括后续对话没有沿用的旧记录 |
| `linked_bytes` | 按分段之间的引用关系拼接后，当前历史链包含的字节数 |
| `stored_items` | 文件中的响应条目和历次压缩快照，同一媒体的多份副本分别计数 |
| `active_estimate` | 从最近一次有效压缩快照开始，加上后续响应条目得到的估算。没有快照时，从会话开头计算 |
| `saved_bytes` | 预计减少的会话文件字节数，负数表示文件会变大 |
| `backup_raw_bytes` | 写入前需要备份的原始文件大小，包含相关数据库及附属文件 |

条目和媒体大小按紧凑的 UTF-8 JSON 计算。客户端还可能调整实际发送的内容，因此这些数字无法直接换算为实时 Token 数、请求流量或提速幅度。

## 选择会话并诊断

下方示例使用源码虚拟环境。通过安装程序安装的用户可在新终端中将前两行换成 `$Rescue = 'codex-session-rescue'` 和 `$Store = $env:CODEX_SESSION_RESCUE_HOME`，或[沿用插件选中的会话](docs/plugin.zh-CN.md#4-按需转到离线-cli)。

将 `$Store` 换成直接包含 `sessions` 的本地数据目录。为它指定一个独立、私密的 `$Vault` 备份目录，之后的清理与恢复共用此目录。两者不能互相包含，备份目录的父目录须已存在且可写。建议使用短路径，避免超过 Windows 路径长度限制。

```powershell
$Rescue = '.\.venv\Scripts\codex-session-rescue.exe'
$Store = '.\session-store'
$Vault = '.\private-rescue-vault'
& $Rescue list --home $Store
& $Rescue list --home $Store --show-ids
$Session = Read-Host '输入完整的小写会话 UUID'
& $Rescue diagnose $Session --home $Store
& $Rescue diagnose $Session --home $Store --json
```

列表默认缩短会话 ID。请只在私密终端中使用 `--show-ids`。工具不会自动查找个人目录、启动客户端、联网或打开外部附件。

## 预演与清理

**写入范围**限于 Windows 上经过验证的本地分页存储，包括 [兼容列表](docs/architecture.md)中的 0.163、0.173、0.178 和 0.180 部分构建。同一会话允许混用这些版本。结构、索引、备份和进程检查仍须全部通过。其他平台禁用写入。

这是独立维护工具，清理可能影响历史回放和后续回答。**先另存一份离线备份，再退出 Codex、ChatGPT 和相关终端客户端及 IDE 后台**，直到写入验证完成。

| 清理策略 | 影响范围 |
| --- | --- |
| `tools`（默认） | 移除工具返回结果中可识别的内嵌图片和音频，保留用户附件 |
| `include-user` | 另行移除受支持的用户媒体、附件引用及对应的消息显示缓存 |

两种策略都处理历史快照中的副本。已有且能与音频对应的非空转写会保留为文字。外部原文件、文本日志和预览路径会保留。清理不提供安全擦除。

```powershell
$Policy = 'tools'
& $Rescue plan $Session --home $Store --vault $Vault --policy $Policy
```

先核对影响范围、预计变化和备份空间。没有需要修改的内容时，工具不会生成确认码。**备份包含完整的共享数据库，可能含有其他会话的私人内容。** 请勿上传或放入公共同步目录。

确认执行时，只粘贴预演输出中 `--confirm` 后面的 64 位确认码。文件或选项发生变化后，请重新预演。

```powershell
$Code = Read-Host '粘贴清理确认码'
& $Rescue apply $Session --home $Store --vault $Vault --policy $Policy --confirm $Code
& $Rescue batches $Session --home $Store --vault $Vault
```

## 回滚与中断恢复

**撤销已完成的清理**时，先预演，再用对应的确认码执行。`--depth 1` 撤销最近一批。如果要撤销最近两批，请将下面两条命令都改为 `--depth 2`。工具会校验历史前缀，并保留可验证的后续追加记录。

```powershell
& $Rescue rollback $Session --home $Store --vault $Vault --depth 1
$Code = Read-Host '粘贴回滚确认码'
& $Rescue rollback $Session --home $Store --vault $Vault --depth 1 --confirm $Code
```

**写入中途被打断**时，请保持客户端关闭，运行 `batches` 检查待恢复状态，再按[中文恢复步骤](docs/zh-CN.md#处理中断)使用 `recover`。不要用旧数据库覆盖整个共享数据库，以免丢失其他会话的更新。

## 开发与测试

安装项目后可运行以下命令。测试使用独立的合成数据。Ruff 和 mypy 是可选的开发工具。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
ruff format --check .
ruff check .
.\.venv\Scripts\python.exe -m mypy --ignore-missing-imports --check-untyped-defs src
```

本项目采用 [MIT 许可证](LICENSE)。
