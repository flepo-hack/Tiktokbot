"""TikTok web client: read the repost list and remove single reposts.

Endpoints and their behaviour were taken from TikTok's own web bundle and
verified against the live site:

* ``GET  /api/repost/item_list/``   one page of the profile's Reposts tab.
  Public: works without cookies and without a request signature.
* ``POST /tiktok/v1/upvote/delete`` removes one repost (``item_id`` in the
  query string). Without a session it answers
  ``{"status_code": 8, "status_msg": "Login expired"}``; with a valid session
  it answers ``status_code == 0``.
* ``GET  /api/user/detail/self/``   the logged-in account. Without a session it
  answers ``statusCode 10234, "User not logged in"``.

TikTok is not an API company: these are private endpoints and can change. The
code keeps the request shape in module constants so a change is a one-line fix.
"""

from __future__ import annotations

import json
import random
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterator
from urllib.parse import urlsplit

import requests

from .errors import ApiError, DeleteFailed, NotLoggedIn, ProfileNotFound
from .models import Account, Profile, Repost

BASE_URL = "https://www.tiktok.com"

REPOST_LIST_PATH = "/api/repost/item_list/"
SELF_DETAIL_PATH = "/api/user/detail/self/"
UPVOTE_DELETE_PATH = "/tiktok/v1/upvote/delete"
DIGG_PATH = "/api/commit/item/digg/"
FOLLOW_PATH = "/api/commit/follow/user/"
COMMENT_PATH = "/api/comment/publish/"

# TikTok's web client sends the value of this cookie in this header for every
# write action except the repost toggle. Without it the endpoint answers an
# empty 200 body.
CSRF_COOKIE = "tt_csrf_token"
CSRF_HEADER = "tt-csrf-token"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

STATUS_OK = 0
STATUS_LOGIN_EXPIRED = 8
STATUS_NOT_LOGGED_IN = 10234

# The listing endpoint rejects a request that does not look like it came from
# the web app: HTTP 400 / statusCode 10201. These are the fields the site sends.
_LIST_PARAMS = {
    "aid": "1988",
    "app_language": "en",
    "app_name": "tiktok_web",
    "browser_language": "en-US",
    "browser_name": "Mozilla",
    "browser_online": "true",
    "browser_platform": "Win32",
    "browser_version": (
        "5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "channel": "tiktok_web",
    "cookie_enabled": "true",
    "device_platform": "web_pc",
    "focus_state": "true",
    "from_page": "user",
    "history_len": "2",
    "is_fullscreen": "false",
    "is_page_visible": "true",
    "language": "en",
    "os": "windows",
    "priority_region": "",
    "referer": "",
    "region": "US",
    "screen_height": "1080",
    "screen_width": "1920",
    "tz_name": "Europe/Helsinki",
    "webcast_language": "en",
    "coverFormat": "2",
}

_SEC_UID_RE = re.compile(r'secUid\\?"\s*:\s*\\?"(MS4wLjAB[^"\\]+)')
_UNIQUE_ID_RE = re.compile(r'uniqueId\\?"\s*:\s*\\?"([^"\\]+)')
_USER_ID_RE = re.compile(r'"user":\{"id":"(\d{5,25})"')
_NICKNAME_RE = re.compile(r'nickname\\?"\s*:\s*\\?"([^"\\]{1,80})')
_VIDEO_URL_RE = re.compile(r"/video/(\d{6,25})")
_VIDEO_ID_RE = re.compile(r"^\d{6,25}$")


def extract_video_id(text: str) -> str:
    """Accept a full TikTok video URL, a share link with the id in it, or a bare id."""
    text = text.strip()
    match = _VIDEO_URL_RE.search(text)
    if match:
        return match.group(1)
    if _VIDEO_ID_RE.match(text):
        return text
    raise ValueError(f"cannot find a TikTok video id in {text!r}")


def _status(data: dict) -> int:
    """TikTok mixes ``statusCode`` and ``status_code``; ``statusCode`` wins."""
    for key in ("statusCode", "status_code"):
        if key in data:
            try:
                return int(data[key])
            except (TypeError, ValueError):
                continue
    return STATUS_OK


def _message(data: dict) -> str:
    return str(data.get("statusMsg") or data.get("status_msg") or "")


def _find_account(data: object) -> dict | None:
    """Find the first object that looks like a user record."""
    if isinstance(data, dict):
        if data.get("secUid") and data.get("uniqueId"):
            return data
        for value in data.values():
            found = _find_account(value)
            if found is not None:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _find_account(value)
            if found is not None:
                return found
    return None


@dataclass(slots=True)
class TikTokClient:
    cookies: dict[str, str] = field(default_factory=dict)
    base_url: str = BASE_URL
    user_agent: str = DEFAULT_USER_AGENT
    timeout: float = 25.0
    retries: int = 4
    min_interval: float = 0.7
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    rng: random.Random = field(default_factory=random.Random)
    session: requests.Session | None = None
    csrf_token: str | None = None

    _last_request: float = field(default=0.0, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.session is None:
            self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.user_agent,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": f"{self.base_url}/",
            }
        )
        host = urlsplit(self.base_url).hostname or "www.tiktok.com"
        domain = ".tiktok.com" if host.endswith("tiktok.com") else host
        for name, value in self.cookies.items():
            self.session.cookies.set(name, value, domain=domain, path="/")

    # ------------------------------------------------------------------ HTTP

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        elapsed = self.clock() - self._last_request
        if 0 < elapsed < self.min_interval:
            self.sleep(self.min_interval - elapsed)

    def _backoff(self, attempt: int, retry_after: str | None = None) -> None:
        delay = None
        if retry_after:
            try:
                delay = float(retry_after)
            except ValueError:
                delay = None
        if delay is None:
            delay = min(30.0, 1.0 * (2**attempt)) + self.rng.uniform(0.0, 0.75)
        self.sleep(delay)

    def _request(
        self,
        method: str,
        path: str,
        params: dict | None = None,
        headers: dict | None = None,
    ) -> requests.Response:
        url = self.base_url + path
        for attempt in range(self.retries + 1):
            self._throttle()
            try:
                response = self.session.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout,
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                if attempt >= self.retries:
                    raise ApiError(f"network error talking to {url}: {exc}") from exc
                self._backoff(attempt)
                continue
            finally:
                self._last_request = self.clock()

            retryable = response.status_code == 429 or 500 <= response.status_code < 600
            if retryable and attempt < self.retries:
                self._backoff(attempt, response.headers.get("Retry-After"))
                continue
            if retryable:
                raise ApiError(
                    f"TikTok kept answering HTTP {response.status_code}",
                    status=response.status_code,
                    body=response.text[:400],
                )
            return response
        raise ApiError("request failed without a response")

    @staticmethod
    def _json(response: requests.Response, what: str) -> dict:
        if response.status_code != 200:
            raise ApiError(
                f"{what} returned HTTP {response.status_code}",
                status=response.status_code,
                body=response.text[:400],
            )
        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ApiError(
                f"{what} returned something that is not JSON",
                status=response.status_code,
                body=response.text[:400],
            ) from exc
        if not isinstance(data, dict):
            raise ApiError(f"{what} returned an unexpected JSON shape")
        return data

    # ---------------------------------------------------------------- account

    def whoami(self) -> Account:
        """Return the account behind the session cookies."""
        data = self._json(self._request("GET", SELF_DETAIL_PATH, {"aid": "1988"}), "user detail")
        status = _status(data)
        if status in (STATUS_NOT_LOGGED_IN, STATUS_LOGIN_EXPIRED):
            raise NotLoggedIn(
                "TikTok does not consider these cookies logged in "
                f"({_message(data) or 'not logged in'}). Log in again and re-export."
            )
        if status != STATUS_OK:
            raise ApiError(f"user detail failed: {status} {_message(data)}", status=status)
        record = _find_account(data)
        if record is None:
            raise NotLoggedIn("user detail returned no account; the cookies are probably stale")
        stats = {}
        for key in ("stats", "userStats"):
            candidate = data.get(key) if isinstance(data.get(key), dict) else None
            if candidate:
                stats = candidate
                break
        if not stats:
            stats = _find_stats(data) or {}
        return Account(
            user_id=str(record.get("id") or ""),
            unique_id=str(record.get("uniqueId") or ""),
            sec_uid=str(record.get("secUid") or ""),
            nickname=str(record.get("nickname") or ""),
            follower_count=_safe_int(stats.get("followerCount")),
            following_count=_safe_int(stats.get("followingCount")),
            video_count=_safe_int(stats.get("videoCount")),
        )

    def resolve_profile(self, handle: str) -> tuple[str, str]:
        """Map ``@handle`` (or a raw secUid) to ``(unique_id, sec_uid)``."""
        profile = self.fetch_profile(handle)
        return profile.unique_id, profile.sec_uid

    def fetch_profile(self, handle: str) -> Profile:
        """Resolve ``@handle`` from the public profile page."""
        handle = handle.strip().lstrip("@")
        if not handle:
            raise ProfileNotFound("empty profile name")
        if handle.startswith("MS4wLjAB"):
            return Profile(unique_id=handle, sec_uid=handle)
        response = self._request("GET", f"/@{handle}")
        if response.status_code == 404:
            raise ProfileNotFound(f"TikTok has no profile @{handle}")
        if response.status_code != 200:
            raise ApiError(
                f"profile @{handle} returned HTTP {response.status_code}",
                status=response.status_code,
            )
        html = response.text
        sec_uid = _SEC_UID_RE.search(html)
        if sec_uid is None:
            raise ProfileNotFound(
                f"could not read the profile of @{handle}; it may not exist or TikTok "
                "served a bot-check page instead"
            )
        unique_id = _UNIQUE_ID_RE.search(html)
        user_id = _USER_ID_RE.search(html)
        nickname = _NICKNAME_RE.search(html)
        return Profile(
            unique_id=unique_id.group(1) if unique_id else handle,
            sec_uid=sec_uid.group(1),
            user_id=user_id.group(1) if user_id else "",
            nickname=nickname.group(1) if nickname else "",
        )

    # ---------------------------------------------------------------- reposts

    def iter_reposts(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        limit: int | None = None,
        on_page: Callable[[int, int], None] | None = None,
    ) -> Iterator[Repost]:
        """Yield every reposted video on the profile, newest first.

        ``on_page(page_number, found_so_far)`` is called after every page so a
        large account does not look frozen.
        """
        cursor = "0"
        seen: set[str] = set()
        page = 0
        while True:
            params = dict(_LIST_PARAMS)
            params.update(secUid=sec_uid, count=str(count), cursor=cursor)
            data = self._json(self._request("GET", REPOST_LIST_PATH, params), "repost list")
            status = _status(data)
            if status != STATUS_OK:
                raise ApiError(
                    f"repost list failed: {status} {_message(data)}", status=status
                )
            page += 1
            items = data.get("itemList") or []
            for item in items:
                if not isinstance(item, dict):
                    continue
                item_id = str(item.get("id") or "")
                if not item_id or item_id in seen:
                    continue
                seen.add(item_id)
                yield Repost.from_item(item)
                if limit is not None and len(seen) >= limit:
                    if on_page is not None:
                        on_page(page, len(seen))
                    return
            if on_page is not None:
                on_page(page, len(seen))
            next_cursor = str(data.get("cursor") or "")
            if not items or not data.get("hasMore") or not next_cursor or next_cursor == cursor:
                return
            cursor = next_cursor

    def list_reposts(
        self,
        sec_uid: str,
        *,
        limit: int | None = None,
        on_page: Callable[[int, int], None] | None = None,
    ) -> list[Repost]:
        return list(self.iter_reposts(sec_uid, limit=limit, on_page=on_page))

    # ----------------------------------------------------------------- delete

    def delete_repost(self, item_id: str) -> None:
        """Remove one repost. Raises :class:`DeleteFailed` on a rejected call."""
        response = self._request(
            "POST", UPVOTE_DELETE_PATH, {"item_id": str(item_id), "aid": "1988"}
        )
        raw = response.content.strip()
        if not raw:
            raise ApiError(
                f"deleting {item_id} returned an empty body (HTTP {response.status_code})",
                status=response.status_code,
            )
        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ApiError(
                f"deleting {item_id} returned non-JSON: {response.text[:200]}"
            ) from exc
        if not isinstance(data, dict):
            raise ApiError(f"deleting {item_id} returned an unexpected JSON shape")
        status = _status(data)
        if status == STATUS_OK:
            return
        if status in (STATUS_LOGIN_EXPIRED, STATUS_NOT_LOGGED_IN):
            raise NotLoggedIn(
                f"the session expired while deleting ({status} {_message(data)}); "
                "log in again and re-export the cookies"
            )
        raise DeleteFailed(
            f"TikTok refused to remove {item_id}: {status} {_message(data)}".strip(),
            status=status,
        )

    # ------------------------------------------------------- single actions

    @property
    def csrf(self) -> str | None:
        """Value TikTok expects in the ``tt-csrf-token`` header."""
        return self.csrf_token or self.cookies.get(CSRF_COOKIE) or None

    def _action(self, path: str, params: dict, what: str) -> dict:
        headers = {}
        token = self.csrf
        if token:
            headers[CSRF_HEADER] = token
        response = self._request("POST", path, params, headers)
        if response.status_code != 200:
            raise ApiError(
                f"{what} returned HTTP {response.status_code}",
                status=response.status_code,
                body=response.text[:400],
            )
        raw = response.content.strip()
        if not raw:
            raise ApiError(
                f"{what}: TikTok answered with an empty body. That is how it refuses a "
                "write that lacks the browser's CSRF token. Export the tt_csrf_token "
                "cookie as well (same cookie jar), or pass --csrf-token.",
                status=response.status_code,
            )
        try:
            data = response.json()
        except (json.JSONDecodeError, ValueError) as exc:
            raise ApiError(f"{what} returned non-JSON: {response.text[:200]}") from exc
        if not isinstance(data, dict):
            raise ApiError(f"{what} returned an unexpected JSON shape")
        status = _status(data)
        if status in (STATUS_LOGIN_EXPIRED, STATUS_NOT_LOGGED_IN):
            raise NotLoggedIn(
                f"the session is not logged in ({status} {_message(data)}); "
                "log in again and re-export the cookies"
            )
        if status != STATUS_OK:
            raise ApiError(f"{what} failed: {status} {_message(data)}".strip(), status=status)
        return data

    def like_video(self, item_id: str, *, liked: bool = True) -> dict:
        """Like (or unlike) one video once. A like is idempotent per account."""
        return self._action(
            DIGG_PATH,
            {"aid": "1988", "item_id": str(item_id), "type": "1" if liked else "0"},
            "like",
        )

    def follow_user(self, user_id: str, *, follow: bool = True) -> dict:
        """Follow (or unfollow) one account once."""
        return self._action(
            FOLLOW_PATH,
            {
                "aid": "1988",
                "user_id": str(user_id),
                "type": "1" if follow else "0",
                "channel_id": "3",
                "fromWeb": "1",
            },
            "follow",
        )

    def comment_video(self, item_id: str, text: str, *, reply_to: str = "0") -> dict:
        """Post one comment on one video."""
        return self._action(
            COMMENT_PATH,
            {
                "aid": "1988",
                "aweme_id": str(item_id),
                "text": text,
                "text_extra": "[]",
                "comment_id": str(reply_to),
            },
            "comment",
        )


def _safe_int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _find_stats(data: object) -> dict | None:
    if isinstance(data, dict):
        if "followerCount" in data:
            return data
        for value in data.values():
            found = _find_stats(value)
            if found is not None:
                return found
    elif isinstance(data, list):
        for value in data:
            found = _find_stats(value)
            if found is not None:
                return found
    return None
