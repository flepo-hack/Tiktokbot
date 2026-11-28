"""Load TikTok session cookies from the formats people actually have.

Supported inputs:

* Netscape ``cookies.txt`` (what browser extensions and curl export)
* JSON cookie exports: a ``{"name": ..., "value": ...}`` list, a
  ``{"cookies": [...]}`` Playwright storage state, or a flat ``{"name": "value"}``
  mapping
* A raw ``Cookie:`` header string (``sessionid=...; ttwid=...``)

The session cookie is all that is needed; the rest of the cookies are optional
but sending them makes the requests look like the browser that created them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .errors import CookieError

SESSION_COOKIES = ("sessionid", "sessionid_ss")
RECOMMENDED_COOKIES = ("ttwid", "odin_tt", "msToken", "sid_tt", "uid_tt")

# Environment variable that may hold a path or a raw cookie header.
COOKIE_ENV = "TIKTOK_COOKIES"


def parse_cookie_header(text: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in text.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            cookies[name] = value.strip()
    return cookies


def parse_netscape(text: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if not line.strip():
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) != 7:
            continue
        _domain, _flag, _path, _secure, _expiry, name, value = fields
        if name:
            cookies[name] = value
    return cookies


def parse_json_export(text: str) -> dict[str, str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CookieError(f"cookie file is not valid JSON: {exc}") from exc
    cookies: dict[str, str] = {}

    if isinstance(data, dict):
        if isinstance(data.get("cookies"), list):
            entries = data["cookies"]
        else:
            entries = [{"name": k, "value": v} for k, v in data.items() if isinstance(v, str)]
    elif isinstance(data, list):
        entries = data
    else:
        raise CookieError("unsupported JSON cookie layout")

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        value = entry.get("value")
        if isinstance(name, str) and isinstance(value, str) and name:
            cookies[name] = value
    return cookies


def parse_cookies(text: str) -> dict[str, str]:
    """Auto-detect the format of *text* and return a name -> value mapping."""
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return parse_json_export(text)
    return parse_netscape(text) or parse_cookie_header(text)


def load_cookies(source: str | None = None) -> dict[str, str]:
    """Load cookies from a path, a cookie header, or the environment."""
    if source is None:
        source = os.environ.get(COOKIE_ENV)
    if not source:
        raise CookieError(
            "no cookies given: pass --cookies FILE, --cookie 'sessionid=...' "
            f"or set {COOKIE_ENV}"
        )

    candidate = Path(source).expanduser()
    if candidate.is_file():
        try:
            text = candidate.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise CookieError(f"cannot read cookie file {candidate}: {exc}") from exc
        cookies = parse_cookies(text)
        if not cookies and "=" in text:
            cookies = parse_cookie_header(text)
    elif "=" in source and not os.path.exists(source):
        cookies = parse_cookie_header(source)
    else:
        raise CookieError(f"cookie file not found: {source}")

    if not cookies:
        raise CookieError("no cookies could be parsed from the given source")
    return cookies


def session_cookie(cookies: dict[str, str]) -> str | None:
    for name in SESSION_COOKIES:
        value = cookies.get(name)
        if value:
            return value
    return None


def ensure_session(cookies: dict[str, str]) -> None:
    if session_cookie(cookies) is None:
        raise CookieError(
            "the cookies contain no 'sessionid' cookie, so TikTok has no way to "
            "know who you are. Export the cookies of a browser tab where you are "
            "logged in to tiktok.com."
        )
