"""Data types returned by the TikTok client."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def _as_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


@dataclass(frozen=True, slots=True)
class Account:
    """The account the supplied session cookies belong to."""

    user_id: str
    unique_id: str
    sec_uid: str
    nickname: str = ""
    follower_count: int = 0
    following_count: int = 0
    video_count: int = 0


@dataclass(frozen=True, slots=True)
class Profile:
    """A public profile resolved from ``@handle``."""

    unique_id: str
    sec_uid: str
    user_id: str = ""
    nickname: str = ""


@dataclass(frozen=True, slots=True)
class Repost:
    """One reposted video, as listed on the profile's "Reposts" tab."""

    item_id: str
    author: str
    desc: str
    created_at: datetime | None
    url: str
    play_count: int = 0

    @classmethod
    def from_item(cls, item: dict) -> "Repost":
        item_id = str(item.get("id") or "")
        author = str((item.get("author") or {}).get("uniqueId") or "")
        desc = str(item.get("desc") or "").strip()
        created = None
        create_time = item.get("createTime")
        if create_time:
            try:
                created = datetime.fromtimestamp(int(create_time), tz=timezone.utc)
            except (TypeError, ValueError, OSError):
                created = None
        if author:
            url = f"https://www.tiktok.com/@{author}/video/{item_id}"
        else:
            url = f"https://www.tiktok.com/video/{item_id}"
        stats = item.get("stats") or {}
        return cls(
            item_id=item_id,
            author=author,
            desc=desc,
            created_at=created,
            url=url,
            play_count=_as_int(stats.get("playCount")),
        )

    def summary(self) -> str:
        date = self.created_at.strftime("%Y-%m-%d") if self.created_at else "unknown date"
        text = self.desc.replace("\n", " ")
        if len(text) > 60:
            text = text[:57] + "..."
        return f"{self.item_id}  {date}  @{self.author or '?'}  {text or '(no caption)'}"


@dataclass(slots=True)
class CleanupReport:
    """What one cleanup run did."""

    found: int = 0
    deleted: int = 0
    failed: int = 0
    skipped: int = 0
    dry_run: bool = True
    remaining: int | None = None
    failures: list[tuple[str, str]] = field(default_factory=list)
