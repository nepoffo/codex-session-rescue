# ThreadBuoy for Codex

[中文](plugin.zh-CN.md) · [Standalone CLI](../README_EN.md) · [Storage support](architecture.md)

If a long session is hard to open, start a new chat to find it and compare cleanup options. The plugin runs a local STDIO server with three read-only tools. To make changes, close the client and use the standalone CLI.

The current source lists **ThreadBuoy for Codex** in **ThreadBuoy Local**. The published `v0.2.0-beta.1` release still lists **Codex Session Rescue** in **Session Rescue Local**. The plugin and marketplace IDs are unchanged. Existing users can keep their installation.

**Titles are on by default.** The host and model receive shortened titles for the current page, row numbers, internal aliases and aggregate statistics. Titles may include opening message text or personal information. The assistant uses stable aliases across turns and shows titles and numbers in the chat table. The host may send these results to a remote model. The server never reconstructs a title from a conversation or sends full session IDs, environment values, attachments or confirmation codes. Use the standalone CLI to keep all results local.

## Windows x64 setup

Follow [Windows setup](windows.md#windows-x64-setup) to check the source and checksum. Close Codex, run `SessionRescueSetup.exe`, confirm the data directory and choose **Install / Update**. Restart Codex and skip to [choosing a session](#choose-by-number-in-chat).

## 1. Install from the current source

Use a trusted checkout or extracted source distribution that includes `.agents/plugins/marketplace.json` and `plugins/codex-session-rescue/`. The plugin manifest and MCP server use `0.2.0-beta.1`. The Python package and CLI use `0.2.0b1`. The wheel provides all three console commands. Local plugin registration also requires the marketplace files from the source distribution.

Use Python 3.13+ in PowerShell at the source root. Keep the environment and repository in a stable location. A fresh environment helps prevent conflicts with older launchers.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
$Scripts = (Resolve-Path .\.venv\Scripts).Path
$env:PATH = "$Scripts;$env:PATH"
Get-Command codex-session-rescue-mcp, codex-session-rescue
python -m unittest discover -s tests -p test_plugin.py -v
```

For offline installation use the [local wheel directory instructions](../README_EN.md#install-from-this-source-tree). No MCP SDK or additional runtime dependency is required. The test command launches real server subprocesses with disposable synthetic stores and needs no running Codex client.

## 2. Choose the data directory on this computer

Set one absolute path to the directory **containing** `sessions/`. Never paste that path into chat. The plugin does not infer a location from the current project, user profile or Codex client settings. If the setting is missing or relative, it refuses to list data.

```powershell
$Store = Read-Host 'Local directory containing sessions'
$env:CODEX_SESSION_RESCUE_HOME = (Resolve-Path -LiteralPath $Store -ErrorAction Stop).Path
Test-Path -LiteralPath (Join-Path $env:CODEX_SESSION_RESCUE_HOME 'sessions') -PathType Container
```

Check for `True`. The two environment changes above affect this terminal and processes started from it. For the **Windows desktop app**, open “Edit environment variables for your account”. Add the absolute value of `$Scripts` to your user `Path` and create the user variable `CODEX_SESSION_RESCUE_HOME` with the absolute directory selected above. Use trusted directories and check for other launchers with the same name. Fully exit the desktop app and background processes, then start it from a fresh environment. If necessary sign out and back in. Remove these two user settings when you no longer want them. A fresh terminal must find the intended launcher with `Get-Command codex-session-rescue-mcp`.

The host starts `codex-session-rescue-mcp` through its own PATH. The plugin requests the data-root variable and the optional privacy setting through `env_vars`. Its cached folder contains the skill and configuration. No path is resolved relative to the cache or the current working directory.

### Hide titles

- Ask “List my five largest sessions with titles hidden.” With `include_titles=false`, the server skips title lookup entirely. You can still choose a session by number.
- For persistent privacy, set the user environment variable `CODEX_SESSION_RESCUE_HIDE_TITLES=1` and fully restart the host. This overrides tool arguments. Remove it and restart to restore the default. Changes apply only to future requests.

## 3. Register and install

Run these commands from the source root with the intended local Codex profile. They register a local marketplace and install its plugin in that profile. Skip this step for standalone tests.

```powershell
codex plugin marketplace add (Get-Location).Path --json
codex plugin add codex-session-rescue@session-rescue-local --json
codex plugin list --marketplace session-rescue-local --json
```

Restart the host and open a new chat. These commands target Codex CLI `0.180.0-alpha.5.1`. The repository uses the [Codex compatibility manifest and local marketplace](https://developers.openai.com/plugins/build/plugins) and [STDIO environment forwarding](https://developers.openai.com/codex/mcp). Availability depends on host version and local policy.

## Choose by number in chat

1. Ask “Which conversations take up the most space?” The table shows row numbers, titles, disk sizes, age in days and segment counts.
2. Reply with a session number, such as `2`. Review that session's diagnosis.
3. Now choose the **preview scope**. Reply `1` to keep user attachments, `2` to include them in removal, `3` to compare both policies or `0` to stop. All choices are read-only.
4. An estimate-only session still lets you compare policies. If a preview fails, savings are unknown. Choose another session number or stop. If files changed, refresh and verify the selection before continuing.

These are conversational choices. Specifying a target and policy up front lets the assistant skip those questions.

| Tool | Inputs and interpretation |
| --- | --- |
| `list_sessions` | Optional `sort` of `largest` or `recent`, `limit` of 1–20 and zero-based `offset`. Follow `next_offset` for more. `include_titles` defaults to true. `titles_included` indicates whether the server enabled title lookup for this page. |
| `diagnose_session` | Use either a `number` from the latest page or an `alias` listed in this connection. Returns aggregate diagnostics and preview choices. |
| `preview_cleanup` | Same selector with an optional `policy`. Default `tools` keeps user attachments. `include-user` also considers supported user images, audio and attachment references. Compare by calling both separately. |

## What the estimates cover

Read-only estimates support structurally verified paginated 0.x histories, including mixed-version chains, recognized agent communication metadata and single-file child sessions with a verified embedded parent header and inheritance boundary. Counts for a child include the inherited copy stored in its file. The reader never opens the parent session. Media counts across both files may include duplicates.

| Result | Meaning |
| --- | --- |
| `write_status=blocked`, no `preview_blocker` | Compare estimates only. The CLI cannot write this history. See `write_blockers` for client version, agent metadata or inheritance restrictions. |
| `write_status=unchecked` | No rollout-level incompatibility was found. Offline CLI checks of the indexes, backup and other write conditions are still required. |
| `preview_blocker` or `unsupported_history` | No safe estimate for this layout or policy. A fixed reason describes an unsupported record, structural problem or media conversion refusal. |

The [CLI write requirements](architecture.md) specify exact supported builds. The offline plan verifies that older agent records are understood and checks the parent relationship and projection boundary for a child.

The server streams plain and compressed rollouts, validates segment identities and offsets, and runs the CLI media rules in memory. It creates no decoded scratch files. The active estimate follows linked prefixes and resets at each linked compaction. Repeated snapshots and superseded tails count toward total stored copies. Missing counters mean zero. Actual context size and token use depend on the client.

`decoded_record_savings` measures changed decoded rows only. Rewritten child header offsets, compressed file sizes, projection updates and backup costs are excluded. `active_after` estimates the replay after the chosen policy. Tool transcripts remain text. A policy that would insert a transcript into a user's original wording is refused. A successful preview does not establish write compatibility.

The server looks up titles in `session_index.jsonl` with a read-only fallback to checkpointed titles in `state_5.sqlite`. It ignores WAL and shared-memory sidecars. Recent renames can lag. Labels are confined to one line and 64 characters with common path and ID patterns masked. These filters cannot remove every sensitive detail. Missing titles are shown as unavailable. Choose by number when titles match.

Numbers apply only to the latest page. Inspection verifies the selected files and hashes their contents before and after scanning. It keeps the successful digests in memory for following calls. If files change, discard the comparison, let the session settle and list again. A new process also requires a new listing. Nothing holds a lock on the client during inspection.

## 4. Continue offline only if you choose

Continue only after a successful preview with `write_status=unchecked`. Stop at the estimate for blocked histories.

Ask for offline commands after choosing a policy. The assistant fills in the internal alias for the selected session. Close Codex, ChatGPT, related IDE helpers and terminal clients yourself. Use a new private PowerShell window with the installed launchers. Resolve the alias locally, check the session again, then make a **new** CLI plan. Do not send the full ID, plan or confirmation back to chat.

```powershell
$Alias = '<selected alias>'
$Session = codex-session-rescue-id --show-id $Alias
if ($LASTEXITCODE -ne 0) { throw 'Alias lookup failed' }
$Store = $env:CODEX_SESSION_RESCUE_HOME
$Vault = Read-Host 'Dedicated private vault outside the store'
$Policy = 'tools'
$Rescue = 'codex-session-rescue'
& $Rescue diagnose $Session --home $Store
& $Rescue plan $Session --home $Store --vault $Vault --policy $Policy
```

Choose `include-user` only if the user attachments should be removed from history. Review the new plan locally. The vault contains whole shared databases and may include other sessions' private information. Follow the [CLI instructions](../README_EN.md#rehearse-and-confirm) for any subsequent action. Windows process checks, locking, backup verification and confirmation remain mandatory for writes.

## Troubleshooting

- If the skill appears without tools, verify the desktop process PATH, the installed launcher and the cache version. Reinstall from the same trusted checkout after updates.
- For `configuration_required` or `store_unavailable`, check the absolute path and the host environment locally. There is no tool parameter for changing directories.
- For `list_first` or `session_changed`, refresh the list before choosing again. A partial record or unsupported format can also require an offline CLI diagnosis.
- On extremely large sessions the host may time out. Use the standalone CLI for a longer inspection. The plugin performs no background monitoring.
