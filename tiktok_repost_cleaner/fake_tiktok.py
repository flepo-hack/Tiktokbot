"""A local stand-in for the three TikTok endpoints this tool uses.

It exists so the whole flow (paginate, back off, delete, verify) can be
exercised end to end without an account, and so the test suite touches real
HTTP sockets instead of mocking the client.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

FAKE_SEC_UID = "MS4wLjABAAAAfakeSecUid0123456789"
FAKE_SESSION = "fake-session-id"
FAKE_CSRF = "fake-csrf-token"

REQUIRED_LIST_PARAMS = (
    "aid",
    "secUid",
    "count",
    "cursor",
    "app_name",
    "device_platform",
    "browser_name",
    "channel",
    "region",
    "from_page",
)


def _cookie_header(header: str | None) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in (header or "").split(";"):
        if "=" in part:
            name, value = part.split("=", 1)
            cookies[name.strip()] = value.strip()
    return cookies


class _State:
    def __init__(
        self,
        total: int,
        handle: str,
        sec_uid: str,
        session: str,
        rate_limit_first: int,
        server_errors_first: int,
        flaky_ids: set[str],
    ) -> None:
        self.total = total
        self.handle = handle
        self.sec_uid = sec_uid
        self.session = session
        self.rate_limit_first = rate_limit_first
        self.server_errors_first = server_errors_first
        self.flaky_ids = set(flaky_ids)
        self.flaked: set[str] = set()
        self.deleted: set[str] = set()
        self.liked: list[str] = []
        self.followed: list[str] = []
        self.comments: list[dict] = []
        self.requests: list[dict] = []
        self.lock = threading.Lock()

    def item_ids(self) -> list[str]:
        return [str(7000000000000000000 + i) for i in range(self.total)]

    def items(self) -> list[dict]:
        return [
            {
                "id": str(7000000000000000000 + i),
                "desc": f"fake video number {i}",
                "createTime": 1700000000 + i * 3600,
                "author": {"uniqueId": f"creator{i % 3}", "nickname": f"Creator {i % 3}"},
                "stats": {"playCount": 1000 + i, "diggCount": 10, "commentCount": 2},
            }
            for i in range(self.total)
        ]


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: _State

    def log_message(self, *args: object) -> None:  # keep test output clean
        return

    def _send(self, status: int, payload: dict | str | None, headers: dict | None = None) -> None:
        if payload is None:
            body = b""
        elif isinstance(payload, str):
            body = payload.encode("utf-8")
        else:
            body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header(
                "Content-Type", "text/html; charset=utf-8" if isinstance(payload, str) else "application/json"
            )
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _query(self) -> dict[str, str]:
        parsed = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        return {key: values[0] for key, values in parsed.items()}

    def _gate(self) -> bool:
        """Shared fault injection: 429 then 500 for the first N requests."""
        state = self.state
        with state.lock:
            if state.rate_limit_first > 0:
                state.rate_limit_first -= 1
                limited = True
            else:
                limited = False
            if not limited and state.server_errors_first > 0:
                state.server_errors_first -= 1
                erroring = True
            else:
                erroring = False
        if limited:
            self._send(429, {"status": "slow down"}, {"Retry-After": "1"})
            return False
        if erroring:
            self._send(500, {"status": "boom"})
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
        path = urlsplit(self.path).path
        query = self._query()
        with self.state.lock:
            self.state.requests.append({"method": "GET", "path": path, "query": query})

        if path == "/api/repost/item_list/":
            missing = [name for name in REQUIRED_LIST_PARAMS if name not in query]
            if missing:
                self._send(400, {"statusCode": 10201, "statusMsg": "", "status_code": 10201})
                return
            if query.get("secUid") != self.state.sec_uid:
                self._send(200, {"statusCode": 10201, "statusMsg": "", "status_code": 10201})
                return
            if not self._gate():
                return
            try:
                cursor = int(query.get("cursor", "0"))
                count = int(query.get("count", "30"))
            except ValueError:
                self._send(400, {"statusCode": 10201, "statusMsg": "bad cursor"})
                return
            if count > 30:
                self._send(400, {"statusCode": 10201, "statusMsg": "", "status_code": 10201})
                return
            with self.state.lock:
                visible = [i for i in self.state.items() if i["id"] not in self.state.deleted]
            page = visible[cursor : cursor + count]
            next_cursor = cursor + count
            self._send(
                200,
                {
                    "cursor": str(next_cursor),
                    "hasMore": next_cursor < len(visible),
                    "itemList": page,
                    "statusCode": 0,
                    "status_code": 0,
                    "statusMsg": "",
                    "log_pb": {"impr_id": "fake-impr"},
                },
            )
            return

        if path == "/api/user/detail/self/":
            if not self._gate():
                return
            if _cookie_header(self.headers.get("Cookie")).get("sessionid") == self.state.session:
                self._send(
                    200,
                    {
                        "statusCode": 0,
                        "status_code": 0,
                        "statusMsg": "",
                        "userInfo": {
                            "user": {
                                "id": "42424242",
                                "uniqueId": self.state.handle,
                                "secUid": self.state.sec_uid,
                                "nickname": "Fake User",
                            },
                            "stats": {
                                "followerCount": 12,
                                "followingCount": 7,
                                "videoCount": 3,
                            },
                        },
                    },
                )
            else:
                self._send(
                    200,
                    {"statusCode": 10234, "statusMsg": "User not logged in", "status_code": 0},
                )
            return

        if path.startswith("/@"):
            handle = path[2:].strip("/")
            if handle != self.state.handle:
                self._send(404, "<html>not found</html>")
                return
            html = (
                "<html><body><script id=\"__UNIVERSAL_DATA_FOR_REHYDRATION__\" "
                'type="application/json">'
                '{"userInfo":{"user":{"id":"42424242","uniqueId":"%s","secUid":"%s",'
                '"nickname":"Fake User"}}}</script></body></html>'
                % (self.state.handle, self.state.sec_uid)
            )
            self._send(200, html)
            return

        self._send(404, {"error": "unknown path"})

    def do_POST(self) -> None:  # noqa: N802 (stdlib naming)
        path = urlsplit(self.path).path
        query = self._query()
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        with self.state.lock:
            self.state.requests.append(
                {
                    "method": "POST",
                    "path": path,
                    "query": query,
                    "csrf": self.headers.get("tt-csrf-token"),
                }
            )

        if path in ("/api/commit/item/digg/", "/api/commit/follow/user/", "/api/comment/publish/"):
            if not self._gate():
                return
            # TikTok answers an empty 200 when the CSRF header is missing.
            if self.headers.get("tt-csrf-token") != FAKE_CSRF:
                self._send(200, None)
                return
            if _cookie_header(self.headers.get("Cookie")).get("sessionid") != self.state.session:
                self._send(200, {"status_code": 8, "status_msg": "Login expired"})
                return
            if path == "/api/commit/item/digg/":
                with self.state.lock:
                    self.state.liked.append(query.get("item_id", ""))
                self._send(200, {"status_code": 0, "is_digg": query.get("type") == "1"})
                return
            if path == "/api/commit/follow/user/":
                with self.state.lock:
                    self.state.followed.append(query.get("user_id", ""))
                self._send(200, {"status_code": 0, "follow_status": 1})
                return
            with self.state.lock:
                self.state.comments.append(
                    {"aweme_id": query.get("aweme_id", ""), "text": query.get("text", "")}
                )
            self._send(200, {"status_code": 0, "comment": {"text": query.get("text", "")}})
            return

        if path != "/tiktok/v1/upvote/delete":
            self._send(404, {"error": "unknown path"})
            return
        if not self._gate():
            return
        if _cookie_header(self.headers.get("Cookie")).get("sessionid") != self.state.session:
            self._send(200, {"status_code": 8, "status_msg": "Login expired"})
            return
        item_id = query.get("item_id")
        if not item_id:
            self._send(400, {"status_code": 1, "status_msg": "missing item_id"})
            return
        with self.state.lock:
            known = item_id in self.state.item_ids()
            flaky = item_id in self.state.flaky_ids and item_id not in self.state.flaked
            if flaky:
                self.state.flaked.add(item_id)
            if item_id in self.state.deleted:
                self._send(200, {"status_code": 0, "status_msg": ""})
                return
            if not known:
                self._send(200, {"status_code": 2, "status_msg": "item not found"})
                return
            if flaky:
                self._send(200, {"status_code": 10204, "status_msg": "server busy"})
                return
            self.state.deleted.add(item_id)
        self._send(
            200,
            {"status_code": 0, "status_msg": "", "log_pb": {"impr_id": "fake-impr-del"}},
        )


class FakeTikTok:
    def __init__(
        self,
        total: int = 47,
        *,
        handle: str = "testuser",
        sec_uid: str = FAKE_SEC_UID,
        session: str = FAKE_SESSION,
        rate_limit_first: int = 0,
        server_errors_first: int = 0,
        flaky_ids: set[str] | None = None,
    ) -> None:
        self.state = _State(
            total=total,
            handle=handle,
            sec_uid=sec_uid,
            session=session,
            rate_limit_first=rate_limit_first,
            server_errors_first=server_errors_first,
            flaky_ids=flaky_ids or set(),
        )
        self.handle = handle
        self.sec_uid = sec_uid
        self.session = session
        handler = type("_BoundHandler", (_Handler,), {"state": self.state})
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def deleted(self) -> set[str]:
        return set(self.state.deleted)

    @property
    def requests(self) -> list[dict]:
        return list(self.state.requests)

    def cookies(self) -> dict[str, str]:
        return {
            "sessionid": self.session,
            "ttwid": "1%7Cfake",
            "tt_csrf_token": FAKE_CSRF,
        }

    def __enter__(self) -> "FakeTikTok":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
