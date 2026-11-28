"""Exceptions raised by the repost cleaner."""

from __future__ import annotations


class CleanerError(Exception):
    """Base class for every error this package raises."""


class CookieError(CleanerError):
    """The cookie source is missing, unreadable, or lacks a session cookie."""


class TikTokError(CleanerError):
    """TikTok answered with an error."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


class NotLoggedIn(TikTokError):
    """The session cookies are expired or belong to no logged-in account."""


class ProfileNotFound(TikTokError):
    """The requested profile does not exist (or is private/unreachable)."""


class ApiError(TikTokError):
    """TikTok returned an unexpected status code or an unparseable answer."""


class DeleteFailed(TikTokError):
    """A single unrepost call was rejected."""
