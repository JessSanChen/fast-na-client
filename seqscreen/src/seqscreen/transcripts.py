"""Transcript model and loader.

This is a SIMPLE, SYNTHETIC format for development; ASTRAL's real transcript format has not been shared yet.
Adapting means writing one loader that returns these classes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Attachment:
    name: str
    content: str


@dataclass(frozen=True)
class Message:
    role: str  # "user", "assistant", "system" or "tool"
    content: str
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True)
class Transcript:
    transcript_id: str
    group: str  # whatever links sessions of one user or account; defaults to the transcript id
    messages: tuple[Message, ...]


@dataclass(frozen=True)
class Span:
    """Where text came from, so a verdict can be traced back. Offsets are characters, 0-based, end-exclusive."""

    transcript_id: str
    message_index: int
    source: str  # "content" or "attachment:<name>"
    start: int
    end: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "transcript_id": self.transcript_id,
            "message_index": self.message_index,
            "source": self.source,
            "start": self.start,
            "end": self.end,
        }


def _transcript_from(data: dict[str, Any]) -> Transcript:
    messages = tuple(
        Message(
            role=m.get("role", "user"),
            content=m.get("content", ""),
            attachments=tuple(
                Attachment(a["name"], a.get("content", "")) for a in m.get("attachments", [])
            ),
        )
        for m in data["messages"]
    )
    tid = str(data["transcript_id"])
    return Transcript(tid, str(data.get("group") or tid), messages)


def load_transcripts(path: str | Path) -> list[Transcript]:
    """Load a JSON list, a JSON object with a "transcripts" list, or JSON lines (one transcript per line)."""
    text = Path(path).read_text(encoding="utf8")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = [json.loads(line) for line in text.splitlines() if line.strip()]
    if isinstance(data, dict):
        data = data.get("transcripts", [data] if "messages" in data else [])
    return [_transcript_from(item) for item in data]
