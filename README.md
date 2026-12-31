# Codex Session Rescue

**简体中文** | [English](README_EN.md)

Codex Session Rescue 是一个离线命令行工具，用于查看本地 Codex 长会话中图片和音频的占用，按需清理内嵌媒体，并保留原会话 ID、文字消息和顺序。它会先在副本上预演，核对历史记录和 SQLite 索引，再按你的确认写入。已完成的清理可以按批次回滚。

[中文使用指南](docs/zh-CN.md) · [存储结构与兼容性（英文）](docs/architecture.md) · [中断恢复（英文）](docs/recovery.md)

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

将 `$Store` 换成直接包含 `sessions` 的本地数据目录。为它指定一个独立、私密的 `$Vault` 备份目录，之后的清理与恢复共用此目录。两者不能互相包含，备份目录的父目录须已存在且可写。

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

**写入范围**限于 Windows 上客户端版本标记为 `0.180.0-alpha.5` 或 `0.180.0-alpha.5.1` 的本地分页存储。同一会话可以混用这两个版本，但仍须通过[结构校验](docs/architecture.md)。其他平台禁用写入，Linux 和 macOS 的只读功能尚未实测。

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
