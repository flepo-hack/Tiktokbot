"""End-to-end self test.

``python -m tiktok_repost_cleaner selftest`` starts a local server that speaks
the same three endpoints as TikTok, then drives the real client, the real
runner and the real journal against it. Nothing here is simulated on the
client side: these are actual HTTP requests, actual pagination and actual
deletes.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from .api import TikTokClient
from .cookies import ensure_session, parse_cookies, parse_netscape
from .errors import ApiError, NotLoggedIn
from .fake_tiktok import FAKE_SEC_UID, FakeTikTok
from .runner import cleanup
from .state import Journal

_FAST = {"min_interval": 0.0, "sleep": lambda _seconds: None, "retries": 4}


def _client(server: FakeTikTok, **overrides: object) -> TikTokClient:
    options = dict(_FAST)
    options.update(overrides)
    return TikTokClient(cookies=server.cookies(), base_url=server.url, **options)


def _netscape_example(session: str) -> str:
    return (
        "# Netscape HTTP Cookie File\n"
        f"#HttpOnly_.tiktok.com\tTRUE\t/\tTRUE\t1893456000\tsessionid\t{session}\n"
        ".tiktok.com\tTRUE\t/\tFALSE\t1893456000\tttwid\t1%7Cfake\n"
    )


class Checker:
    def __init__(self) -> None:
        self.failures = 0
        self.checks = 0

    def check(self, name: str, condition: bool, detail: str = "") -> None:
        self.checks += 1
        if condition:
            print(f"PASS  {name}")
        else:
            self.failures += 1
            suffix = f" ({detail})" if detail else ""
            print(f"FAIL  {name}{suffix}")


def run_selftest(live_handle: str | None = None) -> bool:
    c = Checker()

    print("[1] cookie parsing")
    parsed = parse_netscape(_netscape_example("abc123"))
    c.check("netscape parser reads sessionid", parsed.get("sessionid") == "abc123", str(parsed))
    c.check("session validation accepts sessionid", _ok(ensure_session, parsed))
    c.check("session validation rejects cookie-less jars", not _ok(ensure_session, {"ttwid": "x"}))
    json_cookies = parse_cookies('{"cookies":[{"name":"sessionid","value":"zzz"}]}')
    c.check("playwright storage state parser", json_cookies.get("sessionid") == "zzz")

    print("[2] listing, pagination and de-duplication")
    with FakeTikTok(total=47) as server:
        client = _client(server)
        account = client.whoami()
        c.check("whoami returns the session account", account.unique_id == "testuser", account.unique_id)
        reposts = client.list_reposts(FAKE_SEC_UID)
        c.check("all 47 reposts were paged in", len(reposts) == 47, str(len(reposts)))
        c.check("no duplicates", len({r.item_id for r in reposts}) == 47)
        c.check("cursor advanced past the last page", any(
            r["query"].get("cursor") == "30" for r in server.requests if r["path"] == "/api/repost/item_list/"
        ))
    with FakeTikTok(total=2, sec_uid="MS4wLjABAAAAsomethingelse") as other:
        wrong = _client(other)
        c.check("bad secUid raises ApiError", _raises(lambda: wrong.list_reposts(FAKE_SEC_UID), ApiError))

    print("[3] dry run changes nothing")
    with FakeTikTok(total=12) as server:
        client = _client(server)
        report = cleanup(client, FAKE_SEC_UID, dry_run=True, delay=0)
        c.check("dry run reports every repost", report.found == 12, str(report.found))
        c.check("dry run deletes nothing", report.deleted == 0)
        c.check("server still has everything", len(server.deleted) == 0, str(len(server.deleted)))

    print("[4] real deletion and verification")
    with FakeTikTok(total=23) as server:
        client = _client(server)
        report = cleanup(client, FAKE_SEC_UID, dry_run=False, delay=0)
        c.check("all reposts removed", report.deleted == 23, str(report.deleted))
        c.check("no failures", report.failed == 0, str(report.failures))
        c.check("server agrees", len(server.deleted) == 23, str(len(server.deleted)))
        c.check("verification finds nothing left", report.remaining == 0, str(report.remaining))

    print("[5] re-running is a no-op")
    with FakeTikTok(total=9) as server:
        client = _client(server)
        first = cleanup(client, FAKE_SEC_UID, dry_run=False, delay=0)
        second = cleanup(client, FAKE_SEC_UID, dry_run=False, delay=0)
        c.check("first run removed 9", first.deleted == 9, str(first.deleted))
        c.check("second run found 0", second.found == 0, str(second.found))
        c.check("second run deleted 0", second.deleted == 0)

    print("[6] journal makes an interrupted run resumable")
    with tempfile.TemporaryDirectory() as tmp:
        journal = Journal(Path(tmp) / "removed.jsonl")
        with FakeTikTok(total=10) as server:
            client = _client(server)
            for item_id in server.state.item_ids()[:4]:
                journal.record(item_id, True)
            report = cleanup(client, FAKE_SEC_UID, dry_run=False, delay=0, journal=journal)
            c.check("journal skips the 4 known items", report.skipped == 4, str(report.skipped))
            c.check("remaining 6 were removed", report.deleted == 6, str(report.deleted))

    print("[7] retries survive rate limiting and 5xx")
    with FakeTikTok(total=5, rate_limit_first=2, server_errors_first=2) as server:
        client = _client(server, retries=5)
        reposts = client.list_reposts(FAKE_SEC_UID)
        c.check("listing survived 429 + 500 with backoff", len(reposts) == 5, str(len(reposts)))

    print("[8] expired session is reported as such")
    with FakeTikTok(total=3) as server:
        client = TikTokClient(cookies={"sessionid": "stale"}, base_url=server.url, **_FAST)
        c.check("whoami raises NotLoggedIn", _raises(client.whoami, NotLoggedIn))
        c.check(
            "delete raises NotLoggedIn",
            _raises(lambda: client.delete_repost(server.state.item_ids()[0]), NotLoggedIn),
        )

    print("[9] a rejected delete is counted, not hidden")
    with FakeTikTok(total=3, flaky_ids={"7000000000000000001"}) as server:
        client = _client(server)
        report = cleanup(client, FAKE_SEC_UID, dry_run=False, delay=0, verify=False)
        c.check("flaky item reported as failure", report.failed == 1, str(report.failed))
        c.check("other items still removed", report.deleted == 2, str(report.deleted))
        c.check("failure names the item id", report.failures[0][0] == "7000000000000000001")

    print("[10] single actions: like, follow, comment")
    with FakeTikTok(total=3) as server:
        client = _client(server)
        profile = client.fetch_profile("testuser")
        c.check("profile carries the numeric user id", profile.user_id == "42424242", profile.user_id)
        client.like_video("7300000000000000000")
        client.follow_user(profile.user_id)
        client.comment_video("7300000000000000000", "selftest")
        c.check("like reached the server", server.state.liked == ["7300000000000000000"])
        c.check("follow reached the server", server.state.followed == ["42424242"])
        c.check(
            "comment reached the server",
            server.state.comments == [{"aweme_id": "7300000000000000000", "text": "selftest"}],
        )
        no_csrf = TikTokClient(
            cookies={"sessionid": server.session}, base_url=server.url, **_FAST
        )
        c.check(
            "missing CSRF token is reported instead of faked",
            _raises(lambda: no_csrf.like_video("7300000000000000000"), ApiError),
        )

    if live_handle:
        print(f"[11] live read-only check against tiktok.com/@{live_handle}")
        client = TikTokClient(cookies={}, min_interval=1.0)
        unique_id, sec_uid = client.resolve_profile(live_handle)
        reposts = client.list_reposts(sec_uid, limit=5)
        c.check("real profile resolved", bool(sec_uid), sec_uid)
        c.check("real repost page parsed", len(reposts) > 0, str(len(reposts)))
        if reposts:
            print(f"      first live item: {reposts[0].summary()}")

    print()
    print(f"{c.checks - c.failures}/{c.checks} checks passed")
    return c.failures == 0


def _ok(func, *args) -> bool:
    try:
        func(*args)
    except Exception:
        return False
    return True


def _raises(func, exc_type) -> bool:
    try:
        func()
    except exc_type:
        return True
    except Exception:
        return False
    return False
