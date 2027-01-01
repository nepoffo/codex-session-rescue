# Recovery and rollback

## Choose the operation

| Situation | Action |
| --- | --- |
| A completed cleanup should be undone | Preview `rollback` with the desired depth |
| A cleanup or rollback stopped during publication | Keep clients closed and check `batches` for a pending operation |
| The pending operation belongs to the selected session | Preview `recover` and confirm it separately |
| Missing backup, changed prefix, new segment during interruption or an unknown state | Preserve every copy and stop for independent inspection |

Use the same store, session UUID and vault throughout. A vault has one ledger with separate session stacks and at most one pending write. If another session is pending, return to that session first. An empty or different vault cannot recover a write. Do not edit or delete ledger files.

## Interrupted write

With the PowerShell variables from the [English quick start](../README_EN.md), run

```powershell
& $Rescue batches $Session --home $Store --vault $Vault
& $Rescue recover $Session --home $Store --vault $Vault
```

Review the estimate. Recovery accepts only pre-operation or planned segment hashes and known index values. It takes an additional safety snapshot and returns to the state **before the interrupted operation**. A failed rollback is undone by recovery. The completed cleanup stack remains unchanged. To approve this recovery, run

```powershell
$Code = Read-Host 'Reviewed recovery code'
& $Rescue recover $Session --home $Store --vault $Vault --confirm $Code
& $Rescue batches $Session --home $Store --vault $Vault
& $Rescue diagnose $Session --home $Store
```

Check for verified status and no pending entry. If recovery itself stops, leave clients closed and repeat the inspection with a fresh preview. A hard process exit can leave private scratch directories named `.rescue-*` beside the vault or store, and staging files named `.rescue-*.tmp` next to segments. They may contain sensitive data. Preserve them until recovery is verified. The tool does not sweep unknown files.

## Completed batches

If another history now depends on the selected thread or one of its segments, both cleanup and rollback are blocked. This includes forks created after a cleanup. Preserve the parent, forks and vault together. Do not hide, rename or delete a dependent rollout to make a check pass.

`batches` checks the stacked backup hashes and reports newest-first depths. Depth 1 means only the latest cleanup. Depth 2 undoes the two latest together. Rollback checks the old prefixes and can preserve later appends or new child segments. An incompatible edit is grounds to stop. Each confirmed rollback creates another backup and removes the selected entries from the active stack. It does not purge prior backup files or provide a redo command.

## When verification fails

For a pending operation, recovery can restore a known fork boundary only when its exclusive ordinal and byte offset agree with the verified pre-operation history. If the original segments and the checkpointed history database already match their backups, the CLI can verify the original projection and finish the pending vault entry without rewriting the store. This path reports zero projection patches. A recovery that cannot verify the necessary state stops with the pending entry intact.

Keep the client offline and retain the entire private vault, store, sidecars and staging files. Do not copy a backed-up shared SQLite database over a live one. This can lose unrelated sessions and newer work. Do not delete a WAL, SHM or rollback journal to force a plan through. Resolve the source of changes or inspect independent copies. There is no force option.
