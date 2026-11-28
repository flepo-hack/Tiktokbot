"""Append-only journal of removed reposts.

A run that dies halfway (network drop, Ctrl+C) can be re-run without touching
the items it already removed, and the file doubles as an audit trail of what
was removed and when.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_JOURNAL = (
    Path(os.environ.get("XDG_CACHE_HOME", "~/.cache")).expanduser()
    / "tiktok-repost-cleaner"
    / "removed.jsonl"
)


class Journal:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path).expanduser() if path else DEFAULT_JOURNAL

    def removed_ids(self) -> set[str]:
        """Ids whose last recorded outcome was a successful removal."""
        done: set[str] = set()
        if not self.path.is_file():
            return done
        with self.path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                item_id = entry.get("item_id")
                if not item_id:
                    continue
                if entry.get("ok"):
                    done.add(str(item_id))
                else:
                    done.discard(str(item_id))
        return done

    def record(self, item_id: str, ok: bool, error: str = "") -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "item_id": str(item_id),
            "ok": ok,
            "error": error,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
