"""User-operated offline alias lookup. This module is never called by the MCP server."""

from __future__ import annotations

import re
import sys

from . import discovery
from .inspection import ALIAS_PATTERN, aliases, configured_home


def main() -> int:
    if (
        len(sys.argv) != 3
        or sys.argv[1] != "--show-id"
        or not re.fullmatch(ALIAS_PATTERN, sys.argv[2])
    ):
        print("Usage: python -I -m codex_session_rescue.local_id --show-id ALIAS", file=sys.stderr)
        return 2
    try:
        home = configured_home()
        groups, _ = discovery.inventory(home)
        thread = aliases(groups)[sys.argv[2]]
        discovery.discover(home, thread, files_only=True)
    except Exception:
        print(
            "Cannot resolve this alias. Check the configured store and list again.", file=sys.stderr
        )
        return 1
    print(thread)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
