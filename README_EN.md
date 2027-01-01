# Codex Session Rescue

[简体中文](README.md) | **English**

An offline command-line tool for inspecting long local Codex sessions and removing selected inline media in reversible batches. It compares disk usage with an estimate of the replayed conversation, rehearses the selected change on copies and checks the corresponding SQLite positions.

**Start with the synthetic demo.** This is an independent maintenance utility for a narrow, versioned storage format. A write can affect session playback and future model responses. Keep a separate offline backup. The tool requires explicit paths, has no client integration or network calls and never opens external attachments.

[Storage and compatibility](docs/architecture.md) · [Recovery](docs/recovery.md) · [中文使用指南](docs/zh-CN.md)

## Install from this source tree

Use Python 3.13 or newer, with a compatible `zstandard` build. In PowerShell, from the repository root, run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe tests/demo.py
.\.venv\Scripts\codex-session-rescue.exe --help
```

For an offline installation with a prepared wheel directory containing setuptools 77+, wheel, zstandard and their dependencies, replace the install command with `.\.venv\Scripts\python.exe -m pip install --no-index --find-links .\wheels .`. The installed entry point also works as `python -m codex_session_rescue` using that environment's interpreter.

The demo generates a disposable three-segment history, a second session and synthetic SQLite indexes. It runs `list`, `diagnose` and `plan` and removes the sample on exit. Its confirmation code expires with the sample. No existing data directory is required.

## Read the estimates

| Output | What it measures |
| --- | --- |
| `disk_bytes` | Physical sizes of the selected rollout files, including compressed frames |
| `decoded_bytes` | All JSONL bytes after decompression, including superseded tails |
| `linked_bytes` | Bytes in the prefixes selected by the parent references |
| `stored_items` | Response items and all replacement history snapshots, counting repeated copies |
| `active_estimate` | Latest linked replacement history plus later response items, or all linked response items before the first compaction |
| `saved_bytes` | Predicted change in rollout storage only. A negative value means growth |
| `backup_raw_bytes` | Size of the raw files that a confirmed operation would preserve |

Item and media byte totals use compact UTF-8 JSON. Counts with no occurrences may be absent. A transcript converted to input text stays in the item even when the metadata counter drops. The estimate excludes runtime instructions, trimming and other client state. It cannot predict token usage, context limits or a speedup.

## Inspect one session

Windows writes support the exact paginated client builds in the [compatibility table](docs/architecture.md), including mixed histories across supported 0.163, 0.173, 0.178 and 0.180 builds. Index, storage and backup validation still apply. Other platforms remain read-only.

Use a short, private local path for the vault to avoid Windows path limits. Choose one dedicated vault per data directory and reuse it for all operations. Its parent must already exist and be writable. In this example replace the input directory with your chosen store and select a new or existing rescue vault.

```powershell
$Rescue = '.\.venv\Scripts\codex-session-rescue.exe'
$Store = '.\session-store'
$Vault = '.\private-rescue-vault'
& $Rescue list --home $Store
& $Rescue list --home $Store --show-ids
$Session = Read-Host 'Full session UUID'
& $Rescue diagnose $Session --home $Store
& $Rescue diagnose $Session --home $Store --json
```

Only `list --show-ids` prints full session IDs. Keep IDs, reports and codes private. Arguments may appear in local shell history. Commands accept `--json` after the command name. Successful operations return exit code 0, refusals return 1 and invalid arguments return 2.

## Rehearse and confirm

**Quit Codex, ChatGPT and related terminal or IDE clients first.** A process-name check cannot detect every possible writer. Leave clients closed until verification succeeds.

| Policy | Effect |
| --- | --- |
| `tools` (default) | Removes recognized inline image and audio parts of function and custom tool outputs. Keeps user attachments. |
| `include-user` | Also removes supported user media parts and local attachment references from events and the cached message view. Use only if losing these attachments from history is acceptable. |

Both policies cover stored copies in compaction snapshots and unlinked tails of the selected segments. Text logs, image preview paths, plain strings that resemble base64 and external files remain. Nonempty aligned audio transcripts become input text. Unsupported attachment formats can stop a plan. Cleanup does not provide secure erasure.

```powershell
$Policy = 'tools'
& $Rescue plan $Session --home $Store --vault $Vault --policy $Policy
```

Review the scope, counts, sizes and warnings. A no-op has no code. **The vault includes full shared databases and sidecars containing private information from other sessions.** Temporary copies and retained batches may require more space than the cleanup saves. Use private, unsynchronized storage.

Paste only the 64-character code following `--confirm` in the matching plan. Run the preview again if any files or options change.

```powershell
$Code = Read-Host 'Reviewed cleanup code'
& $Rescue apply $Session --home $Store --vault $Vault --policy $Policy --confirm $Code
& $Rescue batches $Session --home $Store --vault $Vault
```

## Undo or recover

Preview the most recent batch before confirming. Set `--depth 2` on **both** commands to undo the two latest batches in one operation. Ordinary rollback keeps appended records and verifies old prefixes.

```powershell
& $Rescue rollback $Session --home $Store --vault $Vault --depth 1
$Code = Read-Host 'Reviewed rollback code'
& $Rescue rollback $Session --home $Store --vault $Vault --depth 1 --confirm $Code
```

If a write was interrupted, keep the client closed. Check `batches` and follow [recovery](docs/recovery.md) before retrying anything. Never replace a whole shared database with an older snapshot.

## Development

Run these commands with the package installed in the selected environment. The tests create their own temporary fixtures. Only synthetic tests substitute the process check. Ruff and mypy are optional development tools.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
ruff format --check .
ruff check .
.\.venv\Scripts\python.exe -m mypy --ignore-missing-imports --check-untyped-defs src
```

Distributed under the [MIT License](LICENSE).
