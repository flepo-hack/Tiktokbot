"""Read-only checks against the real tiktok.com.

Skipped by default because it needs the network. Run with::

    TT_LIVE_HANDLE=tiktok python -m unittest tests.test_live -v

Nothing here writes to anyone's account: it only resolves a public profile and
reads its Reposts tab, which is exactly what an anonymous visitor sees.
"""

from __future__ import annotations

import os
import unittest

from tiktok_repost_cleaner.api import TikTokClient

HANDLE = os.environ.get("TT_LIVE_HANDLE", "")


@unittest.skipUnless(HANDLE, "set TT_LIVE_HANDLE=<public profile> to run live checks")
class LiveReadTests(unittest.TestCase):
    def test_public_repost_list(self):
        client = TikTokClient(min_interval=1.0)
        unique_id, sec_uid = client.resolve_profile(HANDLE)
        self.assertTrue(sec_uid.startswith("MS4wLjAB"), f"secUid was {sec_uid!r}")
        reposts = client.list_reposts(sec_uid, limit=3)
        self.assertTrue(reposts, f"@{unique_id} has no readable reposts")
        for repost in reposts:
            self.assertTrue(repost.item_id.isdigit())
            self.assertIn("tiktok.com", repost.url)

    def test_unknown_sec_uid_is_rejected_by_tiktok(self):
        from tiktok_repost_cleaner.errors import ApiError

        client = TikTokClient(min_interval=1.0)
        # TikTok answers statusCode 10201 for a secUid it does not know.
        with self.assertRaises(ApiError):
            client.list_reposts("MS4wLjABAAAAnotARealSecUid")

    def test_unrepost_endpoint_answers_with_a_status_code(self):
        # No cookies: TikTok must answer "Login expired", not 404 and not an
        # HTML error page. That proves the endpoint exists and is reachable.
        client = TikTokClient(min_interval=1.0)
        response = client._request(
            "POST", "/tiktok/v1/upvote/delete", {"item_id": "1", "aid": "1988"}
        )
        payload = response.json()
        self.assertIn("status_code", payload)
        self.assertEqual(payload["status_code"], 8)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HANDLE, "set TT_LIVE_HANDLE=<public profile> to run live checks")
class LiveActionRouteTests(unittest.TestCase):
    """The write routes exist and refuse an anonymous session with real answers.

    They are not "successful" live tests: without a logged-in session TikTok
    cannot accept the write, and pretending otherwise is the bug this project
    exists to fix. What is verified is that the route is real (JSON status, or
    the documented empty-body CSRF refusal) instead of a 404.
    """

    def test_comment_route_answers_with_tiktok_status(self):
        from tiktok_repost_cleaner.errors import NotLoggedIn

        client = TikTokClient(min_interval=1.0)
        with self.assertRaises(NotLoggedIn):
            client.comment_video("7300000000000000000", "test")

    def test_like_and_follow_routes_refuse_without_csrf(self):
        from tiktok_repost_cleaner.errors import ApiError

        client = TikTokClient(min_interval=1.0)
        with self.assertRaises(ApiError):
            client.like_video("7300000000000000000")
        with self.assertRaises(ApiError):
            client.follow_user("42424242")
