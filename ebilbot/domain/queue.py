"""In-memory playback queue rules. Discord and yt-dlp stay outside this module."""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass, field

MAX_QUEUE_TRACKS = 1000
MAX_PLAYLIST_TRACKS = MAX_QUEUE_TRACKS
IDLE_DISCONNECT_SECONDS = 120.0
ALONE_DISCONNECT_SECONDS = 30.0
QUEUE_PAGE_SIZE = 15


@dataclass(frozen=True)
class QueuedTrack:
    """One page that can be resolved to audio later."""

    title: str
    page_url: str
    uploader: str = ""

    def label(self) -> str:
        """Author and title when the author is known."""

        author = self.uploader.strip()
        if author:
            return f"{author} — {self.title}"
        return self.title


@dataclass
class TrackQueue:
    """Current track plus the tracks waiting after it."""

    current: QueuedTrack | None = None
    upcoming: list[QueuedTrack] = field(default_factory=list)

    def enqueue(self, tracks: Sequence[QueuedTrack]) -> tuple[int, int]:
        """Append tracks. Return ``(added, dropped)`` against the queue cap."""

        added = 0
        dropped = 0
        for track in tracks:
            if self.size() >= MAX_QUEUE_TRACKS:
                dropped += 1
                continue
            self.upcoming.append(track)
            added += 1
        return added, dropped

    def size(self) -> int:
        return (0 if self.current is None else 1) + len(self.upcoming)

    def start(self, track: QueuedTrack) -> None:
        self.current = track

    def pop_next(self) -> QueuedTrack | None:
        if not self.upcoming:
            self.current = None
            return None
        nxt = self.upcoming.pop(0)
        self.current = nxt
        return nxt

    def remove_upcoming(self, position: int) -> QueuedTrack | None:
        """Remove a 1-based upcoming item. The current track stays."""

        index = position - 1
        if index < 0 or index >= len(self.upcoming):
            return None
        return self.upcoming.pop(index)

    def clear_upcoming(self) -> int:
        removed = len(self.upcoming)
        self.upcoming.clear()
        return removed

    def clear_all(self) -> None:
        self.current = None
        self.upcoming.clear()

    def shuffle_upcoming(self) -> int:
        random.shuffle(self.upcoming)
        return len(self.upcoming)

    def is_idle(self) -> bool:
        return self.current is None and not self.upcoming
