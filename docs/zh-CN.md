# ThreadBuoy 使用指南

[中文首页](../README.md) · [English](../README_EN.md) · [存储结构与兼容范围（英文）](architecture.md) · [恢复细节（英文）](recovery.md)

本页介绍独立的离线命令行工具。它可以查看本地长会话的磁盘占用，估算当前历史中仍包含多少媒体，并按会话选择清理范围。CLI 不自动寻找个人目录、不启动客户端、不登录、不上传数据。希望在新对话里预览时，请看[插件用法与隐私设置](plugin.zh-CN.md)。

**先运行合成演示，再考虑操作自己的数据。** 写入可能影响历史回放和后续模型回答。操作前请另存一份独立的离线备份。

## 安装与体验

Windows x64 可直接使用[一键安装程序](windows.md)，无需创建虚拟环境。更名后命令不变，安装后在新终端中仍用 `$Rescue = 'codex-session-rescue'`。以下命令用于从源码安装或运行合成演示。

需要 Python 3.13 或更新版本以及兼容的 zstandard。在源码根目录用 PowerShell 运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe tests/demo.py
.\.venv\Scripts\codex-session-rescue.exe --help
```

离线安装时，先准备好包含 setuptools 77 以上版本、wheel、zstandard 和所需依赖的本地 wheel 目录，将安装命令改为 `.\.venv\Scripts\python.exe -m pip install --no-index --find-links .\wheels .`。

演示会临时创建两个虚构会话、三段分页记录和合成数据库，依次执行列表、诊断和预演。结束后样本自动移除，演示确认码也随之失效。

## 支持范围

**存在依赖原历史的分叉时，工具会拒绝清理和回滚父会话。** 分叉可能只引用父会话某一段的记录序号和字节位置。清理或回滚都可能使这个位置失效。归档、隐藏或只继承前几轮的分叉同样需要检查。插件预览和只读诊断只能估算影响，能否写入以离线 CLI 复核为准。

CLI 会读取活动及归档分段的元数据头，核对所有分段标识和状态库，并在写入前复查。若检查失败，请保留父会话、分叉和完整备份，不要移动或删除分叉来绕过检查。中断恢复须核实原边界。若目标分段和核验后的历史库都已与备份一致，恢复可以只更新备份目录，报告显示 0 项索引补丁。

- Windows 离线清理支持 `0.163.0-alpha.10.2`、`0.163.0-alpha.11.2`、`0.173.0-alpha.4.1`、`0.178.0-alpha.5`、`0.180.0-alpha.5` 和 `0.180.0-alpha.5.1` 的分页记录，可在同一条会话中混用。每个分段和状态库均须通过校验。
- 对带有独立父历史副本的单文件子代理，会核对父子索引、继承边界和缓存。只修改子会话内的副本和对应索引，不会改动父会话。其他分叉仍会被拒绝。
- 支持单段和多段 `.jsonl`、`.jsonl.zst`，压缩文件允许多个完整的 Zstandard 帧。文件名后缀中的分段 UUID 用作索引键。记录序号跨段累计，字节偏移在每段解压后的内容中独立计算。
- 其他平台禁用写入。Linux 和 macOS 的只读行为尚未实测。未知版本可能仍可查看部分统计。归档、关联不明确、索引不一致或未识别结构会阻止写入。
- 使用私有本地目录，避免同步盘、共享目录、链接和重解析点。Windows 上建议选择较短的目录，避免长路径限制。

## 选择会话

把示例中的目录改成要检查的数据目录以及专用备份目录。数据目录应直接包含 `sessions`。备份目录的父目录必须已存在并可写。两个目录不能互相包含。一个数据目录固定使用同一个备份目录。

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

默认只显示缩短的 ID。仅在私密终端中使用 `--show-ids`。参数可能进入本地命令历史。命令后可加 `--json` 输出结构化结果。退出码 0 表示成功，1 表示拒绝或运行错误，2 表示命令参数无效。

| 指标 | 含义 |
| --- | --- |
| `disk_bytes` | 所选记录文件的实际字节数，压缩文件按压缩后大小计算 |
| `decoded_bytes` | 解压后的全部记录，含已被续接点截断的旧尾部 |
| `linked_bytes` | 按父段引用连接后留在历史链里的字节数 |
| `stored_items` | 所有响应条目和历史快照，同一媒体的不同副本分别计数 |
| `active_estimate` | 按续接关系重放响应条目，每遇一次上下文压缩就用该次替换历史重置结果 |
| `saved_bytes` | 本次预计减少的记录文件字节数，负数表示增长 |
| `backup_raw_bytes` | 需要保留的原始文件总量，含相关整库和附属文件 |

条目大小按紧凑 UTF-8 JSON 统计，计数为零的项目可能省略。转写转为文本后，元数据中的转写计数会减少。客户端还可能加入隐藏指令或执行额外裁剪，不能根据此估算推断实时 token 数、剩余窗口或提速幅度。

## 先预演，再确认

先彻底退出 Codex、ChatGPT、相关终端客户端和 IDE 后台。进程名检查无法识别所有独立写入者。验证成功前请勿重启客户端。

- 默认 `tools` 清理工具返回值中能识别的内嵌图片和音频，保留用户附件。
- `include-user` 还会移除受支持的用户媒体、事件中的附件引用和 SQLite 中的对应显示缓存。外部原文件不会被打开或删除。纯附件消息、含旧式图片数组的事件等情况可能被拒绝。

两种策略都覆盖会话内的压缩快照副本和不再续接的旧尾部。已有非空音频转写按原位置转成文本。消息正文、命令输出、预览路径和普通字符串中的编码内容保留。此操作不能用于彻底抹除数据。

```powershell
$Policy = 'tools'
& $Rescue plan $Session --home $Store --vault $Vault --policy $Policy
```

核对策略、影响范围、数量和空间。无需改动时不会生成确认码。诊断使用数据目录旁的临时目录，预演使用备份目录旁的临时目录，均不改动会话或索引。

**备份包含完整共享数据库、WAL 等附属文件，可能带有其他会话的正文和敏感信息。** 请限制访问权限，不要上传。另需为解压、数据库副本、同盘替换和恢复预留空间。备份占用可能大于本次节省的空间。

确认无误后再执行以下命令。只粘贴预演输出中 `--confirm` 后面的 64 位确认码，回滚和恢复时同样如此。确认码绑定策略、输入文件、备份记录和具体补丁。文件有变化时需重新预演。

```powershell
$Code = Read-Host '粘贴本次清理确认码'
& $Rescue apply $Session --home $Store --vault $Vault --policy $Policy --confirm $Code
& $Rescue batches $Session --home $Store --vault $Vault
```

## 回滚已完成的清理

`batches` 校验当前栈内的备份。深度 1 撤销最近一次，深度 2 同时撤销最近两次。预演与确认要使用相同深度。回滚会核对改动前缀，保留之后追加的记录及新分段，只反向修改目标索引行。回滚本身也会备份。

```powershell
& $Rescue rollback $Session --home $Store --vault $Vault --depth 1
$Code = Read-Host '粘贴回滚确认码'
& $Rescue rollback $Session --home $Store --vault $Vault --depth 1 --confirm $Code
```

## 处理中断

如果写入失败或进程中断，保持所有客户端关闭。用原目录和同一备份目录检查 `batches`。当 `pending` 和 `recover_this_session` 都为真时，对当前会话先预演恢复。若只有前者为真，请切回发生中断的会话。

```powershell
& $Rescue batches $Session --home $Store --vault $Vault
& $Rescue recover $Session --home $Store --vault $Vault
$Code = Read-Host '核对预演后粘贴恢复确认码'
& $Rescue recover $Session --home $Store --vault $Vault --confirm $Code
& $Rescue batches $Session --home $Store --vault $Vault
& $Rescue diagnose $Session --home $Store
```

恢复会额外备份当前现场，并退回到中断操作开始前。若中断的是回滚，恢复成功后该次清理仍在批次列表中。确认结果为 `verified` 且没有待恢复操作后再启动客户端。

如果发现备份损坏、文件发生非追加修改、分段缺失或中断后新增记录，请保留完整现场，停止写入并检查独立副本。不要覆盖整个共享数据库，也不要删除 WAL、SHM、日志或批次记录来绕过校验。强制退出可能留下 `.rescue-*` 临时目录或 `.rescue-*.tmp` 临时文件，按私密资料保管。

## 本地回归测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试只创建独立的合成目录。涉及写入的测试使用模拟进程检查，程序本身不提供跳过检查的命令行参数。
