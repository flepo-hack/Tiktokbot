from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tiktok_repost_cleaner.api import TikTokClient
from tiktok_repost_cleaner.fake_tiktok import FAKE_CSRF, FakeTikTok
from tiktok_repost_cleaner.menu import Menu
from tiktok_repost_cleaner.state import Journal

VIDEO = "https://www.tiktok.com/@creator0/video/7300000000000000000"


class Script:
    """Scripted answers for the menu prompts."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str = "") -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)


def client_for(server: FakeTikTok, **overrides) -> TikTokClient:
    options = {
        "cookies": server.cookies(),
        "base_url": server.url,
        "min_interval": 0.0,
        "sleep": lambda _seconds: None,
    }
    options.update(overrides)
    return TikTokClient(**options)


def make_menu(server: FakeTikTok, answers: list[str], client=None, journal=None):
    out: list[str] = []
    script = Script(answers)
    menu = Menu(
        client=client if client is not None else client_for(server),
        ask=script,
        say=out.append,
        clear_screen=False,
        journal=journal,
    )
    return menu, script, out


class MenuTests(unittest.TestCase):
    def test_close(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(server, ["5"])
            self.assertEqual(menu.run(), 0)
        self.assertIn("Closing.", out)

    def test_like_one_video(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(server, ["2", VIDEO, "y", "", "5"])
            menu.run()
            self.assertEqual(server.state.liked, ["7300000000000000000"])
        self.assertTrue(any("Liked" in line for line in out))

    def test_like_needs_confirmation(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(server, ["2", VIDEO, "n", "", "5"])
            menu.run()
            self.assertEqual(server.state.liked, [])
        self.assertIn("Cancelled.", out)

    def test_follow_uses_the_numeric_user_id(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(server, ["1", "testuser", "y", "", "5"])
            menu.run()
            self.assertEqual(server.state.followed, ["42424242"])
        self.assertTrue(any("Followed @testuser" in line for line in out))

    def test_comment(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(
                server, ["3", VIDEO, "great video", "y", "", "5"]
            )
            menu.run()
            self.assertEqual(
                server.state.comments,
                [{"aweme_id": "7300000000000000000", "text": "great video"}],
            )
        self.assertIn("[+] Comment posted.", out)

    def test_empty_comment_is_not_sent(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(server, ["3", VIDEO, "   ", "", "5"])
            menu.run()
            self.assertEqual(server.state.comments, [])
        self.assertTrue(any("Empty comment" in line for line in out))

    def test_delete_all_needs_the_word_delete(self):
        with FakeTikTok(total=2) as server, tempfile.TemporaryDirectory() as tmp:
            menu, _script, out = make_menu(
                server,
                ["4", "yes", "", "5"],
                journal=Journal(Path(tmp) / "removed.jsonl"),
            )
            menu.run()
            self.assertEqual(server.deleted, set())
        self.assertIn("Cancelled. Nothing was deleted.", out)

    def test_delete_all(self):
        with FakeTikTok(total=2) as server, tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "removed.jsonl")
            menu, _script, out = make_menu(
                server, ["4", "delete", "", "5"], journal=journal
            )
            menu.run()
            self.assertEqual(len(server.deleted), 2)
        self.assertIn("Removed: 2", out)

    def test_unknown_option(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(server, ["9", "", "5"])
            menu.run()
        self.assertIn("[!] Unknown option.", out)

    def test_bad_video_input_is_explained(self):
        with FakeTikTok() as server:
            menu, _script, out = make_menu(server, ["2", "not a video", "", "5"])
            menu.run()
        self.assertTrue(any("cannot find a TikTok video id" in line for line in out))

    def test_expired_session_is_reported_and_cleared(self):
        with FakeTikTok() as server:
            stale = TikTokClient(
                cookies={"sessionid": "stale", "tt_csrf_token": FAKE_CSRF},
                base_url=server.url,
                min_interval=0.0,
                sleep=lambda _s: None,
            )
            menu, _script, out = make_menu(server, ["2", VIDEO, "y", "", "5"], client=stale)
            menu.run()
            self.assertIsNone(menu.client)
            self.assertEqual(server.state.liked, [])
        self.assertTrue(any("Session expired" in line for line in out))


class LoginTests(unittest.TestCase):
    def test_hidden_header_login(self):
        with FakeTikTok() as server:
            out: list[str] = []
            menu = Menu(
                client=None,
                ask=Script([""]),
                say=out.append,
                secret_ask=lambda prompt="": f"sessionid={server.session}; tt_csrf_token={FAKE_CSRF}",
                clear_screen=False,
                base_url=server.url,
            )
            self.assertTrue(menu.login())
            self.assertIsNotNone(menu.client)
            self.assertEqual(menu.client.whoami().unique_id, "testuser")
        self.assertTrue(any("Logged in as @testuser" in line for line in out))

    def test_bad_cookies_are_reported(self):
        with FakeTikTok() as server:
            out: list[str] = []
            menu = Menu(
                client=None,
                ask=Script([""]),
                say=out.append,
                secret_ask=lambda prompt="": "ttwid=only-this",
                clear_screen=False,
                base_url=server.url,
            )
            self.assertFalse(menu.login())
            self.assertIsNone(menu.client)
        self.assertTrue(any("Login failed" in line for line in out))


if __name__ == "__main__":
    unittest.main()
