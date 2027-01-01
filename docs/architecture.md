# Storage and compatibility

## Scope

The CLI takes an explicit data directory. File discovery scans the calendar tree below `sessions/` for lowercase, canonical rollout filenames with a logical UUID and an optional segment UUID suffix. Only filenames and sizes are needed for CLI listing. Duplicate segment keys, overlapping compressed and uncompressed copies, ambiguous parentage, broken links and inconsistent identities stop processing. Archived stores and cross-thread writes are unsupported.

Read-only diagnosis uses the segment headers and rollout records. It can work without SQLite when the records are understood. It does not certify compatibility. Writes require Windows, a local private filesystem with ordinary files, known version markers and a verified index layout. Linux and macOS writes are disabled. Support for those platforms' read-only behavior is unverified.

| Write prerequisite | Checked shape |
| --- | --- |
| Storage | Active `paginated` thread with a matching registered rollout. Exact accepted markers are `0.163.0-alpha.10.2`, `0.163.0-alpha.11.2`, `0.173.0-alpha.4.1`, `0.178.0-alpha.5`, `0.180.0-alpha.5` and `0.180.0-alpha.5.1`. |
| Rollouts | UTF-8 JSONL, LF-terminated records, or complete Zstandard frames, including concatenated frames |
| Top-level records | `session_meta`, `response_item`, `event_msg`, `turn_context`, `compacted`, `world_state`, `token_usage_record` and narrowly validated `inter_agent_communication_metadata` |
| State | `state_5.sqlite`, with the target in `threads` |
| Projection | `thread_history_1.sqlite`, with matching turn, item and projection-state rows |
| Additional snapshots | `turn_metadata_1.sqlite` and `session_index.jsonl` when present, plus recognized SQLite sidecars |

## Read-only preview compatibility

The plugin decodes the same linked prefixes for diagnosis and preview. A preview requires a recognizable paginated 0.x release or alpha header, segment identity and understood record types. A marker outside the write allowlist blocks writes. Both readers recognize `inter_agent_communication_metadata` only with a single boolean `trigger_turn`. This record survives byte for byte. Unknown fields in it block estimates and writes.

For a single-file subagent history, the child ID must match its filename. The session ID, parent thread ID and fork source must agree on a distinct UUID. The following record must be the matching parent header with no further links. The declared start ordinal must identify the child settings event. The reader counts the copied prefix in the child's file and never follows a reference to another file. Extra headers, mismatches, missing boundaries and unverified forks cannot be previewed.

## Write constraints

The CLI checks incoming references before planning cleanup or rollback. A fork can store only a cutoff ordinal and a decoded byte offset into another rollout, even when the state table has no `forked_from_id` column. A change to the parent can invalidate that offset. The check covers the logical thread ID and all segment keys, including partial forks, attached threads and archived rollouts. A plugin estimate or successful diagnosis cannot establish write eligibility.

The CLI reads the first metadata record of other `rollout-*.jsonl` and `rollout-*.jsonl.zst` candidates under `sessions/` and `archived_sessions/`. For a related self-contained subagent it also checks the embedded parent header, registration and spawn edge. Each header is limited to 4 MiB. Unreadable headers, unresolved registered paths and ambiguous dependencies stop maintenance. Archiving a fork does not remove the reference.

Confirmation includes a digest of external header paths and contents. Publication rechecks these headers and the state database and sidecars before segment replacement and before completing the journal. The scan cost increases with the number of rollouts and replacements. Keep all writers closed throughout. See [recovery](recovery.md) for interrupted batches.

Every header, including a copied parent header, and the state row must match a supported marker. The state may still point at a logical `.jsonl` when only its exact compressed sibling exists. Duplicate variants or another thread registered to either path stop the operation. Old `Extension` events for `image_gen.generation` and `web.search` must match the entire indexed `imageGeneration` or `webSearch` object after replacing the discriminator. Extension content stays untouched.

A self-contained child also requires exactly one matching parent in `thread_spawn_edges`, an existing parent state row, and a child projection entirely at or beyond the validated inheritance boundary. Only the child's physical copy and child index are modified. Shared dependencies and ambiguous fork links are rejected. Other formats can still support diagnosis or estimates without an offline write plan.

A new outer record, unrecognized database version, incomplete snapshot metadata or unexpected trigger requires review. The one accepted trigger deletes realtime rows after projection deletion. The utility performs no such deletion. The state and optional databases receive no SQL updates.

## Reading and transformation

1. `discovery` groups files and checks paths. The first segment uses the thread UUID. A child uses the filename suffix as its projection key, even if the header repeats the logical ID in both ID fields. The supported client markers may occur in one chain.
2. `segments` follows `history_base.thread_id`. The global exclusive ordinal minus the parent start gives a parent-local record count. Its offset must equal the referenced byte end in the **decoded parent**. A child's first row occupies its own ordinal. A superseded parent tail remains part of the physical file and its index.
3. `diagnose` replays response items over linked prefixes only. Each linked compaction replaces the estimate with its replacement history. The separate stored count includes every copy. World-state, usage and untouched rows pass through byte for byte. Changed JSON records may be serialized more compactly.
4. `media` accepts structured `input_image` and `input_audio` data URLs in recognized outputs. It preserves normal text and adds a marker if a tool output would be empty. Aligned nonempty transcripts in snapshot metadata become input text at the corresponding audio position. Unsupported legacy image arrays, attachment-only user messages and ambiguous transcript alignment can block the selected policy. The tool does not search arbitrary strings for media.
5. `indexes` checks the local byte positions against global ordinals, event identities and message text. It accepts item keys of either `(thread_id, turn_id, item_id)` or `(thread_id, item_id)`. Item updates always include all three identifiers. Only verified target item JSON, turn byte endpoints and projection byte positions may change.

## Consistency model

Read-only work uses private temporary directories beside the store for diagnosis and beside the vault for plans. The parent must be writable. Large records and compaction snapshots are decoded one JSON line at a time. Peak memory depends on the largest line and the number of indexed records. Keep space for decoded data, copied databases, rewritten output, same-directory staging, backups and recovery. Free-space checks provide a reserve, not a guarantee.

`vault` snapshots target files, shared databases and present WAL, SHM and rollback journals. SQLite is opened on disposable clones for rehearsal. WAL is checkpointed on the clone, which recreates SHM. An invalid or stale sidecar can cause refusal. Plans bind the selected action, policy or depth, directory, ledger state, source identities and hashes, resulting segment hashes and exact index patches. Confirmation protects against accidental reuse. Hashes provide consistency checks and do not authenticate an untrusted vault.

`maintenance` serializes writers with a Windows mutex and checks process names before and during publication. The client must remain offline. The tool rechecks the source snapshot, verifies the persistent backup, records a pending operation and stages files on the destination volume. It applies targeted SQL inside an immediate transaction and replaces files individually with write-through semantics. It rereads the rollouts and SQLite projection before clearing the pending record. SQLite and multiple rollout files cannot share one atomic commit. The pending journal is essential to [recovery](recovery.md).

`rollback` reverses saved prefixes on scratch copies, in newest-first order. It checks the exact decoded prefix, retains new lines, repairs later child offsets and regenerates one patch against the current index. Recompression is supported when the original decoded prefix survives. A matching original compressed file can be reused verbatim. SQLite pages, timestamps and sidecar layouts may differ after rollback, even when the logical rows match.

## Limits

Use trusted, private local directories without background synchronization. Hard links, junctions, redirected parents and other reparse points are rejected on protected paths. The design assumes a cooperative offline environment. A renamed client, an independent writer starting between checks, filesystem failure or deliberate tampering may defeat safeguards. No automatic pruning, whole-database restore, login, remote sync, secure erasure or format migration is provided.
