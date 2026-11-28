from __future__ import annotations

import unittest

from tiktok_repost_cleaner.api import TikTokClient
from tiktok_repost_cleaner.errors import (
    ApiError,
    DeleteFailed,
    NotLoggedIn,
    ProfileNotFound,
)
from tiktok_repost_cleaner.fake_tiktok import FAKE_SEC_UID, FakeTikTok


def client_for(server: FakeTikTok, **overrides) -> TikTokClient:
    options = {
        "cookies": server.cookies(),
        "base_url": server.url,
        "min_interval": 0.0,
        "sleep": lambda _seconds: None,
    }
    options.update(overrides)
    return TikTokClient(**options)


class AccountTests(unittest.TestCase):
    def test_whoami(self):
        with FakeTikTok() as server:
            account = client_for(server).whoami()
        self.assertEqual(account.unique_id, "testuser")
        self.assertEqual(account.user_id, "42424242")
        self.assertEqual(account.nickname, "Fake User")
        self.assertEqual(account.sec_uid, FAKE_SEC_UID)
        self.assertEqual(account.follower_count, 12)

    def test_stale_session(self):
        with FakeTikTok() as server:
            client = TikTokClient(
                cookies={"sessionid": "stale"},
                base_url=server.url,
                min_interval=0.0,
                sleep=lambda _s: None,
            )
            with self.assertRaises(NotLoggedIn):
                client.whoami()

    def test_resolve_profile(self):
        with FakeTikTok() as server:
            unique_id, sec_uid = client_for(server).resolve_profile("@testuser")
        self.assertEqual(unique_id, "testuser")
        self.assertEqual(sec_uid, FAKE_SEC_UID)

    def test_resolve_unknown_profile(self):
        with FakeTikTok() as server:
            with self.assertRaises(ProfileNotFound):
                client_for(server).resolve_profile("nobody-here")

    def test_sec_uid_passthrough(self):
        with FakeTikTok() as server:
            unique_id, sec_uid = client_for(server).resolve_profile(FAKE_SEC_UID)
        self.assertEqual(sec_uid, FAKE_SEC_UID)


class ListingTests(unittest.TestCase):
    def test_paginates_everything(self):
        with FakeTikTok(total=47) as server:
            reposts = client_for(server).list_reposts(FAKE_SEC_UID)
            list_requests = [
                r for r in server.requests if r["path"] == "/api/repost/item_list/"
            ]
        self.assertEqual(len(reposts), 47)
        self.assertEqual(len({r.item_id for r in reposts}), 47)
        self.assertEqual([r["query"]["cursor"] for r in list_requests], ["0", "30"])
        self.assertTrue(all(r["query"]["count"] == "30" for r in list_requests))

    def test_limit_stops_early(self):
        with FakeTikTok(total=47) as server:
            reposts = client_for(server).list_reposts(FAKE_SEC_UID, limit=5)
            requests_made = len(server.requests)
        self.assertEqual(len(reposts), 5)
        self.assertEqual(requests_made, 1)

    def test_repost_fields(self):
        with FakeTikTok(total=1) as server:
            repost = client_for(server).list_reposts(FAKE_SEC_UID)[0]
        self.assertEqual(repost.item_id, "7000000000000000000")
        self.assertEqual(repost.author, "creator0")
        self.assertEqual(repost.play_count, 1000)
        self.assertIn("/video/7000000000000000000", repost.url)
        self.assertIsNotNone(repost.created_at)

    def test_pagination_reports_progress(self):
        pages: list[tuple[int, int]] = []
        with FakeTikTok(total=47) as server:
            client_for(server).list_reposts(FAKE_SEC_UID, on_page=lambda p, s: pages.append((p, s)))
        self.assertEqual(pages, [(1, 30), (2, 47)])

    def test_unknown_sec_uid_raises(self):
        with FakeTikTok(total=1) as server:
            with self.assertRaises(ApiError):
                client_for(server).list_reposts("MS4wLjABAAAAwrong")

    def test_deleted_items_disappear_from_listing(self):
        with FakeTikTok(total=3) as server:
            client = client_for(server)
            first = client.list_reposts(FAKE_SEC_UID)[0]
            client.delete_repost(first.item_id)
            remaining = client.list_reposts(FAKE_SEC_UID)
        self.assertEqual([r.item_id for r in remaining], server.state.item_ids()[1:])


class DeleteTests(unittest.TestCase):
    def test_deletes_single_item(self):
        with FakeTikTok(total=2) as server:
            item_id = server.state.item_ids()[0]
            client_for(server).delete_repost(item_id)
            self.assertIn(item_id, server.deleted)

    def test_unknown_item_is_a_delete_failure(self):
        with FakeTikTok(total=1) as server:
            with self.assertRaises(DeleteFailed):
                client_for(server).delete_repost("123")

    def test_stale_session_is_not_a_generic_failure(self):
        with FakeTikTok(total=1) as server:
            client = TikTokClient(
                cookies={"sessionid": "stale"},
                base_url=server.url,
                min_interval=0.0,
                sleep=lambda _s: None,
            )
            with self.assertRaises(NotLoggedIn):
                client.delete_repost(server.state.item_ids()[0])

    def test_delete_uses_query_item_id(self):
        with FakeTikTok(total=1) as server:
            item_id = server.state.item_ids()[0]
            client_for(server).delete_repost(item_id)
            posts = [r for r in server.requests if r["method"] == "POST"]
        self.assertEqual(posts[0]["path"], "/tiktok/v1/upvote/delete")
        self.assertEqual(posts[0]["query"]["item_id"], item_id)
        self.assertEqual(posts[0]["query"]["aid"], "1988")


class RetryTests(unittest.TestCase):
    def test_recovers_from_429(self):
        with FakeTikTok(total=3, rate_limit_first=1) as server:
            reposts = client_for(server, retries=2).list_reposts(FAKE_SEC_UID)
        self.assertEqual(len(reposts), 3)

    def test_recovers_from_5xx(self):
        with FakeTikTok(total=3, server_errors_first=2) as server:
            reposts = client_for(server, retries=3).list_reposts(FAKE_SEC_UID)
        self.assertEqual(len(reposts), 3)

    def test_gives_up_when_the_server_never_recovers(self):
        with FakeTikTok(total=3, server_errors_first=10) as server:
            with self.assertRaises(ApiError):
                client_for(server, retries=2).list_reposts(FAKE_SEC_UID)

    def test_backoff_grows(self):
        delays: list[float] = []
        with FakeTikTok(total=1, server_errors_first=2) as server:
            client = client_for(server, retries=3, sleep=delays.append)
            client.list_reposts(FAKE_SEC_UID)
        self.assertGreaterEqual(len(delays), 2)
        self.assertLess(delays[0], delays[1])


if __name__ == "__main__":
    unittest.main()
