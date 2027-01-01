"""Read-only session selection and aggregate reporting for the plugin."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, replace
from pathlib import Path

from . import discovery, segments, storage, titles
from .media import Policy
from .storage import Json

ROOT_VARIABLE = "CODEX_SESSION_RESCUE_HOME"
HIDE_TITLES_VARIABLE = "CODEX_SESSION_RESCUE_HIDE_TITLES"
ALIAS_PATTERN = r"s-[0-9a-f]{12}"


class Unavailable(Exception):
    """Only constant, public diagnostic codes may cross the protocol boundary."""

    reason: str | None = None


class UnsupportedHistory(Unavailable):
    """A stable selection can still be unsuitable for a specific preview."""

    def __init__(self, reason: str) -> None:
        super().__init__("unsupported_history")
        self.reason = reason


def configured_home() -> Path:
    # No fallback to the client's own environment, profile or working directory.
    value = os.environ.get(ROOT_VARIABLE)
    if not value or not Path(value).is_absolute():
        raise Unavailable("configuration_required")
    try:
        home = storage.directory(Path(value))
        if home == home.parent or not storage.safe(home / "sessions").is_dir():
            raise Unavailable("store_unavailable")
        return home
    except (OSError, ValueError, storage.Refusal):
        raise Unavailable("store_unavailable") from None


def aliases(groups: dict[str, list[str]]) -> dict[str, str]:
    # Stable for the user's offline handoff. An alias is not a credential.
    result = {}
    for thread in groups:
        alias = "s-" + storage.digest(("session-rescue/" + thread).encode())[:12]
        if alias in result:
            raise Unavailable("ambiguous_alias")
        result[alias] = thread
    return result


@dataclass(frozen=True)
class Selection:
    thread: str
    files: Json
    hashes: dict[str, str] | None = None

    @property
    def size(self) -> int:
        return sum(st[0] for st in self.files.values())

    @property
    def modified(self) -> int:
        return max(st[1] for st in self.files.values())


def _catalog(home: Path) -> dict[str, Selection]:
    groups, _ = discovery.inventory(home)
    return {
        alias: Selection(thread, {n: storage.stamp(home / n) for n in groups[thread]})
        for alias, thread in aliases(groups).items()
    }


def _hashes(home: Path, selection: Selection) -> dict[str, str]:
    return {n: storage.checksum(storage.safe(home / n, file=True)) for n in selection.files}


def _validate(home: Path, selection: Selection) -> None:
    # A deleted last segment makes discovery report "no matching session".
    # Treat loss of any issued path as a change before checking chain shape.
    for name, stamp in selection.files.items():
        if storage.stamp(home / name) != stamp:
            raise Unavailable("session_changed")
    if discovery.discover(home, selection.thread, files_only=True) != selection.files:
        raise Unavailable("session_changed")


def _scan(home: Path, selection: Selection, policy: Policy | None) -> Json:
    paths = {n: storage.safe(home / n, file=True) for n in selection.files}
    # Both operations are read-only. The offline planner still performs its
    # independent strict parse, projection rehearsal and backup checks.
    layouts = segments.read(paths, selection.thread, strict=False)
    blockers = {reason for lay in layouts for reason in lay.write_blockers}
    problem = next((lay.preview_blocker for lay in layouts if lay.preview_blocker), None)
    if problem:
        blockers.add(problem)
        if policy is not None:
            raise UnsupportedHistory(problem)
    try:
        data = segments.analyze(paths, layouts, preview=policy)
    except storage.Refusal:
        if policy is None:
            raise
        raise UnsupportedHistory("media_validation") from None
    # Select only fixed metrics. No per-record fields, paths, versions or IDs.
    report: Json = {
        "disk_bytes": selection.size,
        "segments": len(layouts),
        "write_status": "blocked" if blockers else "unchecked",
        "write_blockers": sorted(blockers),
        "decoded_bytes": data["decoded_bytes"],
        "linked_bytes": data["linked_bytes"],
        "linked_message_events": data["linked_message_events"],
        "compaction_resets": data["compaction_resets"],
        "stored_items": data["stored_items"],
        "active_estimate": data["active_estimate"],
    }
    if layouts[0].inherited_end is not None:
        report["history_scope"] = (
            "Child file includes a copied parent prefix. Counts include that copy. No parent file was opened. Offline planning must verify the parent and child relationship."
        )
    if policy is not None:
        report.update(
            policy=policy.value,
            keeps_user_attachments=policy == Policy.TOOLS,
            changes=data["changes"],
            active_after=data["active_after"],
            decoded_record_savings=data["decoded_record_savings"],
            scope="Estimate for decoded rollout records only, including snapshots and superseded tails. Excludes header adjustments, compression, indexes and backups.",
            next_step="Estimate only. This history cannot be written by the current CLI. Choose another session or stop."
            if blockers
            else "Exit all clients. Resolve the alias privately and run a fresh CLI plan with the same policy. Keep backup data and any confirmation local.",
        )
    elif problem:
        report["preview_blocker"] = problem
        report["next_step"] = "No safe preview for this format. Choose another session or stop."
    else:
        report["preview_options"] = {
            "1": "tools (keep user attachments)",
            "2": "include-user (also remove supported user attachments from history)",
            "3": "compare both previews",
            "0": "stop",
        }
    return report


class Reader:
    """A process can inspect only aliases it has actually listed."""

    def __init__(self) -> None:
        self._issued: dict[str, Selection] = {}
        self._numbers: dict[int, str] = {}

    def numbered_alias(self, number: int) -> str:
        if number not in self._numbers:
            raise Unavailable("list_first")
        return self._numbers[number]

    def sessions(self, sort: str, limit: int, offset: int, *, include_titles: bool = True) -> Json:
        self._numbers.clear()
        # A local privacy setting takes precedence even over an explicit tool request.
        privacy = os.environ.get(HIDE_TITLES_VARIABLE, "").strip().casefold()
        include_titles = include_titles and privacy in {"", "0", "false", "no", "off"}
        home = configured_home()
        try:
            catalog = _catalog(home)
            order = sorted(
                catalog,
                key=lambda a: (-(catalog[a].size if sort == "largest" else catalog[a].modified), a),
            )
            page = order[offset : offset + limit]
            labels = (
                titles.lookup(home, {catalog[a].thread for a in page}) if include_titles else {}
            )
            # Avoid issuing a stale alias for a file that rotated during listing.
            current = _catalog(home)
            if any(current.get(a) != catalog[a] for a in page):
                raise Unavailable("session_changed")
        except FileNotFoundError:
            raise Unavailable("session_changed") from None
        now = time.time_ns()
        rows = []
        for number, alias in enumerate(page, offset + 1):
            selected = catalog[alias]
            self._issued[alias] = selected
            self._numbers[number] = alias
            row: Json = {
                "number": number,
                "alias": alias,
                "segments": len(selected.files),
                "disk_bytes": selected.size,
                "modified_days_ago": max(0, (now - selected.modified) // 86_400_000_000_000),
            }
            if include_titles:
                row["title"] = labels.get(selected.thread)
            rows.append(row)
        return {
            "sessions": rows,
            "titles_included": include_titles,
            "next_step": "Choose a session number for diagnosis, or stop."
            if rows
            else "No sessions on this page.",
            "total": len(order),
            "next_offset": offset + limit if offset + limit < len(order) else None,
        }

    def inspect(self, alias: str, policy: Policy | None = None) -> Json:
        selected = self._issued.get(alias)
        if selected is None:
            raise Unavailable("list_first")
        try:
            home = configured_home()
            _validate(home, selected)
            before = _hashes(home, selected)
            if selected.hashes is not None and before != selected.hashes:
                raise Unavailable("session_changed")
            try:
                report = _scan(home, selected, policy)
            finally:
                # Check even on a parse failure. An append may split a record.
                if before != _hashes(home, selected):
                    raise Unavailable("session_changed")
                _validate(home, selected)
        except UnsupportedHistory:
            raise
        except (FileNotFoundError, Unavailable):
            self._issued.pop(alias, None)
            raise Unavailable("session_changed") from None
        except (storage.Refusal, ValueError, KeyError, TypeError, AttributeError):
            raise UnsupportedHistory("structure") from None
        self._issued[alias] = replace(selected, hashes=before)
        return {"alias": alias, **report}
