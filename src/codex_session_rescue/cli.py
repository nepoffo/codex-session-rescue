"""Command-line interface. No implicit home, no network, no message excerpts."""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Never

import zstandard

from . import __version__, discovery, maintenance, storage, vault
from .media import Policy
from .storage import Json, Refusal, need


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # argparse normally echoes untrusted path and ID arguments.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid or missing arguments. See --help for this command.\n")


def parser() -> Parser:
    root = Parser(
        prog="codex-session-rescue",
        description="ThreadBuoy inspects Codex sessions and reversibly removes embedded media.",
        epilog="Start with list. Only apply and explicitly confirmed rollback/recover write to the store.",
        allow_abbrev=False,
    )
    root.add_argument("--version", action="version", version=__version__)
    cmds = root.add_subparsers(dest="command", required=True)
    actions = {
        "list": "List sessions by filename, masking IDs by default.",
        "diagnose": "Compare stored media with a replay estimate. No SQLite writes.",
        "plan": "Rehearse cleanup on copies. Print sizes, risks and a confirmation code.",
        "apply": "Recompute a reviewed plan, back up and apply it (Windows only).",
        "batches": "Check backup hashes and show rollback depths and pending status.",
        "rollback": "Preview undo of the newest N batches. Add --confirm to execute.",
        "recover": "Preview undo of an interrupted write. Add --confirm to execute.",
    }
    for name, help_text in actions.items():
        sub = cmds.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        sub.add_argument(
            "--home", type=Path, required=True, help="Explicit data directory containing sessions/"
        )
        sub.add_argument(
            "--json",
            action="store_true",
            help="Emit structured results without message text or paths",
        )
        if name == "list":
            sub.add_argument(
                "--show-ids",
                action="store_true",
                help="Show full UUIDs for private local selection",
            )
        else:
            sub.add_argument("session", metavar="SESSION", help="Complete lowercase session UUID")
        if name not in ("list", "diagnose"):
            sub.add_argument(
                "--vault",
                type=Path,
                required=True,
                help="Dedicated private backup directory outside --home, with existing parent",
            )
        if name in ("plan", "apply"):
            sub.add_argument(
                "--policy",
                choices=[p.value for p in Policy],
                default=Policy.TOOLS.value,
                help="tools keeps user attachments (default). include-user removes attachment references too",
            )
        if name == "rollback":
            sub.add_argument(
                "--depth",
                type=int,
                default=1,
                help="Number of newest batches to undo together (default 1)",
            )
        if name in ("apply", "rollback", "recover"):
            sub.add_argument(
                "--confirm",
                metavar="CODE",
                required=name == "apply",
                help="Full code from the matching dry run. Close all clients before use",
            )
    return root


def dispatch(args: argparse.Namespace) -> Json:
    home = storage.directory(args.home)
    if args.command == "list":
        return discovery.listing(home, args.show_ids)
    need(re.fullmatch(storage.ID, args.session), "Supply a full lowercase session UUID.")
    if args.command == "diagnose":
        return maintenance.diagnose(home, args.session)
    if args.command == "batches":
        return vault.batches(storage.vault_path(home, args.vault), home, args.session)
    code = getattr(args, "confirm", None)
    if code is not None:
        need(
            re.fullmatch(storage.DIGEST, code),
            "Supply the complete confirmation code from a matching dry run.",
        )
    action = "clean" if args.command in ("plan", "apply") else args.command
    return maintenance.run(
        home,
        args.session,
        args.vault,
        action,
        policy=Policy(getattr(args, "policy", "tools")),
        depth=getattr(args, "depth", 1),
        confirmation=code,
    )


def display_value(key: str, value: object) -> str:
    if isinstance(value, int) and (
        "bytes" in key or key in {"disk_before", "disk_after", "decoded_before", "decoded_after"}
    ):
        for unit, scale in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
            if abs(value) >= scale:
                return f"{value / scale:,.2f} {unit} ({value:,} B)"
        return f"{value:,} B"
    return str(value)


def show(obj: Json, indent: int = 0) -> None:
    if obj.get("action") == "clean":
        print(
            "Scope   Tool images and audio"
            + (
                " + user images, audio and attachment references"
                if obj["policy"] == "include-user"
                else " (user attachments kept)"
            )
        )
    for key, value in obj.items():
        label = " " * indent + key.replace("_", " ")
        if isinstance(value, dict):
            print(label)
            show(value, indent + 2)
        elif isinstance(value, list):
            print(label + f" ({len(value)})")
            for i, row in enumerate(value, 1):
                if isinstance(row, dict):
                    print(
                        " " * (indent + 2)
                        + f"{i}. "
                        + "  ".join(f"{k}={display_value(k, v)}" for k, v in row.items())
                    )
                else:
                    print(" " * (indent + 2) + "- " + str(row))
        else:
            if key == "confirmation":
                command = "apply" if obj["action"] == "clean" else obj["action"]
                print(
                    f"Confirmation code for {command} (repeat the same options)\n  --confirm {value}"
                )
            else:
                print(label + "  " + display_value(key, value))


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        report = dispatch(args)
        if args.json:
            print(json.dumps(report, ensure_ascii=True, allow_nan=False))
        else:
            show(report)
        return 0
    except Refusal as exc:
        message = str(exc)
    except (OSError, sqlite3.Error) as exc:
        message = (
            f"{type(exc).__name__}. Check permissions, free space, database schema and file locks."
        )
    except zstandard.ZstdError:
        message = "Invalid or unsupported Zstandard frame."
    except KeyboardInterrupt:
        message = "Interrupted. Check batches before reopening the client."
    except Exception as exc:
        message = f"{type(exc).__name__}. Unsupported input or environment. Check batches after a write failure."
    if args.json:
        print(json.dumps({"error": message}))
    else:
        print("Stopped. " + message, file=sys.stderr)
    return 1
