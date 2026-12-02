"""Append-only JSON-lines audit log: who submitted what, and what the verdict was.

Sequence text is left out unless ``log_sequences`` is on; the sha256 and length identify a sequence without
copying it into another file.
"""

from __future__ import annotations

import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class AuditLog:
    def __init__(self, path: str | Path | None):
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, event: str, **fields: Any) -> None:
        if self._path is None:
            return
        row = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "event": event, **fields}
        with self._lock, self._path.open("a", encoding="utf8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
