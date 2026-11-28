from __future__ import annotations

import unittest

from tiktok_repost_cleaner.api import TikTokClient, extract_video_id
from tiktok_repost_cleaner.errors import ApiError, NotLoggedIn
from tiktok_repost_cleaner.fake_tiktok import FAKE_CSRF, FakeTikTok


def client_for(server: FakeTikTok, **overrides) -> TikTokClient:
    options = {
        "cookies": server.cookies(),
        "base_url": server.url,
        "min_interval": 0.0,
        "sleep": lambda _seconds: None,
    }
    options.update(overrides)
    return TikTokClient(**options)


class VideoIdTests(unittest.TestCase):
    def test_accepts_url(self):
        self.assertEqual(
            extract_video_id("https://www.tiktok.com/@nasa/video/7300000000000000000"),
            "7300000000000000000",
        )

    def test_accepts_url_with_query(self):
        self.assertEqual(
            extract_video_id("https://www.tiktok.com/@a/video/7300000000000000000?is_from_webapp=1"),
            "7300000000000000000",
        )

    def test_accepts_bare_id(self):
        self.assertEqual(extract_video_id(" 7300000000000000000 "), "7300000000000000000")

    def test_rejects_other_text(self):
        with self.assertRaises(ValueError):
            extract_video_id("https://www.tiktok.com/@nasa")


class ProfileIdTests(unittest.TestCase):
    def test_fetch_profile_reads_numeric_id(self):
        with FakeTikTok() as server:
            profile = client_for(server).fetch_profile("testuser")
        self.assertEqual(profile.unique_id, "testuser")
        self.assertEqual(profile.user_id, "42424242")
        self.assertTrue(profile.sec_uid.startswith("MS4wLjAB"))


class ActionTests(unittest.TestCase):
    ITEM = "7300000000000000000"

    def test_like(self):
        with FakeTikTok() as server:
            data = client_for(server).like_video(self.ITEM)
            self.assertEqual(server.state.liked, [self.ITEM])
        self.assertEqual(data["status_code"], 0)

    def test_like_sends_csrf_header(self):
        with FakeTikTok() as server:
            client_for(server).like_video(self.ITEM)
            posts = [r for r in server.requests if r["path"] == "/api/commit/item/digg/"]
        self.assertEqual(posts[-1]["csrf"], "fake-csrf-token")
        self.assertEqual(posts[-1]["query"]["type"], "1")

    def test_missing_csrf_token_is_reported(self):
        with FakeTikTok() as server:
            cookies = dict(server.cookies())
            cookies.pop("tt_csrf_token")
            client = client_for(server, cookies=cookies)
            with self.assertRaises(ApiError) as ctx:
                client.like_video(self.ITEM)
        self.assertIn("CSRF", str(ctx.exception))
        self.assertEqual(server.state.liked, [])

    def test_follow(self):
        with FakeTikTok() as server:
            client_for(server).follow_user("42424242")
            self.assertEqual(server.state.followed, ["42424242"])

    def test_unfollow_uses_type_zero(self):
        with FakeTikTok() as server:
            client_for(server).follow_user("42424242", follow=False)
            posts = [r for r in server.requests if r["path"] == "/api/commit/follow/user/"]
        self.assertEqual(posts[-1]["query"]["type"], "0")
        self.assertEqual(posts[-1]["query"]["fromWeb"], "1")

    def test_comment(self):
        with FakeTikTok() as server:
            client_for(server).comment_video(self.ITEM, "nice video")
            self.assertEqual(
                server.state.comments, [{"aweme_id": self.ITEM, "text": "nice video"}]
            )

    def test_expired_session_raises_not_logged_in(self):
        with FakeTikTok() as server:
            client = client_for(server, cookies={"sessionid": "stale", "tt_csrf_token": FAKE_CSRF})
            with self.assertRaises(NotLoggedIn):
                client.like_video(self.ITEM)
            with self.assertRaises(NotLoggedIn):
                client.follow_user("42424242")
            with self.assertRaises(NotLoggedIn):
                client.comment_video(self.ITEM, "hi")


if __name__ == "__main__":
    unittest.main()
