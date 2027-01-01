# ThreadBuoy

[![Stable v0.2.1](https://img.shields.io/badge/Stable-v0.2.1-green)](https://github.com/nepoffo/threadbuoy/releases/tag/v0.2.1)
[![Read-only plugin](https://img.shields.io/badge/Plugin-read--only-0F766E)](docs/plugin.md)
[![MIT License](https://img.shields.io/badge/License-MIT-blue)](LICENSE)
[![Windows x64 setup](https://img.shields.io/badge/Platform-Windows%20x64-0078D4)](docs/windows.md#windows-x64-setup)

[简体中文](README.md) | **English**

**[Download ThreadBuoy v0.2.1](https://github.com/nepoffo/threadbuoy/releases/download/v0.2.1/ThreadBuoySetup.exe)** (Windows x64, unsigned) · [SHA-256 checksums](https://github.com/nepoffo/threadbuoy/releases/download/v0.2.1/SHA256SUMS.txt)

**Remove the media you no longer need. Keep the conversations you care about.**

When a long conversation becomes hard to open, use **ThreadBuoy for Codex** in a fresh chat to find large sessions and compare two cleanup options. The **offline CLI** rehearses changes on copies and checks SQLite indexes before a confirmed write. It preserves the session ID, text and message order, and supports rollback by batch.

[Windows setup](docs/windows.md#windows-x64-setup) · [Plugin guide](docs/plugin.md) · [Storage support](docs/architecture.md) · [Privacy](docs/privacy.md#privacy) · [Changelog](CHANGELOG.md)

> **Fork protection.** If a fork still references its parent’s history, v0.2.1 blocks cleanup and rollback of that parent. Archived forks can retain these references. If a fork already fails to open, keep the parent, fork and full backup together. See [recovery](docs/recovery.md).

## Installation

ThreadBuoy was previously called Codex Session Rescue. If you installed v0.2.0 or the beta on Windows, run the new installer with the original Codex profile to upgrade in place. Both options below are for Windows 10/11 x64.

### Artificial intelligence

Send Codex [this link](docs/windows.md#windows-x64-setup) and ask it to help you install ThreadBuoy. Copy the link and include this message.

> Help me install ThreadBuoy. Follow the linked guide to check my system, download the v0.2.1 installer and SHA256SUMS.txt from the repository's Releases and verify the SHA-256 digest. Once it matches, tell me where the installer is and what to click after I exit Codex. Leave my work open and do not read or clean any sessions.

### Artisanal intelligence

1. Check that you have .NET Framework 4.8 and a Codex client with local plugin support. Setup includes Python and compression support.
2. Under **Assets** on the [v0.2.1 release page](https://github.com/nepoffo/threadbuoy/releases/tag/v0.2.1), download `ThreadBuoySetup.exe` and `SHA256SUMS.txt` to the same folder.
3. Open PowerShell in that folder and run both commands below. The installer is unsigned. Verify the download source and stop if either hash is missing or the two hashes differ.

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath .\ThreadBuoySetup.exe).Hash.ToLowerInvariant()
Get-Content -LiteralPath .\SHA256SUMS.txt | Select-String '  ThreadBuoySetup\.exe$'
```

### One last step for both

Save your work, fully exit Codex and run `ThreadBuoySetup.exe`. Confirm the data directory directly containing `sessions`, choose **Install / Update** and reopen Codex. See the [illustrated Windows guide](docs/windows.md#windows-x64-setup) for setup and removal.

## Preview in a new chat

Ask in a new chat, “List my five largest sessions with titles hidden. Wait for me to choose a number.” Pick a session, then reply `1` to preview keeping user attachments, `2` to include them in the removal preview, `3` to compare both options or `0` to stop.

**The plugin is read-only.** By default, the model receives statistics and short titles for the current page. Titles may include opening message text. You can [hide titles persistently](docs/plugin.md#hide-titles). Use the standalone CLI to keep all results local.

![Estimated active items in a synthetic session drop from 39,224 bytes to 6,304 bytes with user attachments retained, or 760 bytes with them removed.](docs/assets/replay-en.svg)

The chart uses the synthetic demo below. The default option keeps one user image. The estimates count compact JSON bytes in replayed items. Disk usage, token counts and latency depend on the session and client.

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

The examples use a source checkout. If you used Setup, open a new terminal and replace the first two lines with `$Rescue = 'codex-session-rescue'` and `$Store = $env:CODEX_SESSION_RESCUE_HOME`, or [continue with the session you selected](docs/plugin.md#4-continue-offline-only-if-you-choose).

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

This independent utility can affect playback and future responses. **Make a separate offline backup and quit Codex, ChatGPT and related terminal or IDE clients first.** A process-name check cannot detect every possible writer. Leave clients closed until verification succeeds.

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
