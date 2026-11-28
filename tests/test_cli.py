from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from tiktok_repost_cleaner.cli import main
from tiktok_repost_cleaner.fake_tiktok import FakeTikTok


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self._old_env = os.environ.pop("TIKTOK_COOKIES", None)

    def tearDown(self) -> None:
        if self._old_env is not None:
            os.environ["TIKTOK_COOKIES"] = self._old_env

    def cookies_file(self, session: str = "fake-session-id") -> str:
        path = Path(self.tmp.name) / "cookies.txt"
        path.write_text(
            "# Netscape HTTP Cookie File\n"
            f"#HttpOnly_.tiktok.com\tTRUE\t/\tTRUE\t1893456000\tsessionid\t{session}\n"
            ".tiktok.com\tTRUE\t/\tFALSE\t1893456000\tttwid\t1%7Cfake\n"
            ".tiktok.com\tTRUE\t/\tFALSE\t1893456000\ttt_csrf_token\tfake-csrf-token\n",
            encoding="utf-8",
        )
        return str(path)


class WhoamiTests(CliTestCase):
    def test_whoami(self):
        with FakeTikTok() as server:
            code, out, err = run_cli(
                "whoami", "--cookies", self.cookies_file(), "--base-url", server.url
            )
        self.assertEqual(code, 0, err)
        self.assertIn("@testuser", out)
        self.assertIn("MS4wLjAB", out)

    def test_whoami_with_stale_session_exits_3(self):
        with FakeTikTok() as server:
            code, _out, err = run_cli(
                "whoami",
                "--cookie",
                "sessionid=expired",
                "--base-url",
                server.url,
            )
        self.assertEqual(code, 3)
        self.assertIn("log in", err.lower())


class ListTests(CliTestCase):
    def test_list_json(self):
        with FakeTikTok(total=3) as server:
            code, out, err = run_cli(
                "list",
                "--cookies",
                self.cookies_file(),
                "--base-url",
                server.url,
                "--json",
            )
        self.assertEqual(code, 0, err)
        payload = json.loads(out)
        self.assertEqual(len(payload), 3)
        self.assertEqual(payload[0]["item_id"], "7000000000000000000")
        self.assertTrue(payload[0]["url"].startswith("https://www.tiktok.com/@"))

    def test_list_human_output(self):
        with FakeTikTok(total=2) as server:
            code, out, _err = run_cli(
                "list", "--cookies", self.cookies_file(), "--base-url", server.url
            )
        self.assertEqual(code, 0)
        self.assertIn("2 reposts on @testuser", out)
        self.assertIn("fake video number 0", out)

    def test_list_other_user_by_handle(self):
        with FakeTikTok(total=2) as server:
            code, out, _err = run_cli(
                "list",
                "--cookies",
                self.cookies_file(),
                "--base-url",
                server.url,
                "--user",
                "someone-else",
            )
        self.assertEqual(code, 1)
        self.assertIn("no profile", out.lower() + _err.lower())

    def test_public_profile_needs_no_cookies(self):
        with FakeTikTok(total=2) as server:
            code, out, err = run_cli("list", "--user", "testuser", "--base-url", server.url)
        self.assertEqual(code, 0, err)
        self.assertIn("2 reposts on @testuser", out)


class DeleteTests(CliTestCase):
    def test_without_yes_is_a_dry_run(self):
        with FakeTikTok(total=4) as server:
            code, out, _err = run_cli(
                "delete",
                "--cookies",
                self.cookies_file(),
                "--base-url",
                server.url,
                "--no-journal",
            )
            self.assertEqual(code, 0)
            self.assertIn("Dry run", out)
            self.assertIn("Would remove   : 4", out)
            self.assertEqual(server.deleted, set())

    def test_yes_deletes(self):
        with FakeTikTok(total=4) as server:
            code, out, err = run_cli(
                "delete",
                "--cookies",
                self.cookies_file(),
                "--base-url",
                server.url,
                "--yes",
                "--delay",
                "0",
                "--no-journal",
            )
            self.assertEqual(code, 0, err)
            self.assertIn("Removed        : 4", out)
            self.assertEqual(len(server.deleted), 4)

    def test_delete_refuses_another_account(self):
        with FakeTikTok(total=3) as server:
            code, _out, err = run_cli(
                "delete",
                "--cookies",
                self.cookies_file(),
                "--base-url",
                server.url,
                "--user",
                "somebody-else",
            )
            self.assertEqual(code, 1)
            self.assertIn("own account", err)
            self.assertEqual(server.deleted, set())

    def test_limit(self):
        with FakeTikTok(total=6) as server:
            code, _out, err = run_cli(
                "delete",
                "--cookies",
                self.cookies_file(),
                "--base-url",
                server.url,
                "--yes",
                "--limit",
                "2",
                "--delay",
                "0",
                "--no-journal",
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(len(server.deleted), 2)


class ActionCommandTests(CliTestCase):
    VIDEO = "https://www.tiktok.com/@creator0/video/7300000000000000000"

    def test_follow(self):
        with FakeTikTok() as server:
            code, out, err = run_cli(
                "follow", "--user", "testuser", "--cookies", self.cookies_file(),
                "--base-url", server.url,
            )
            self.assertEqual(code, 0, err)
            self.assertIn("Followed @testuser", out)
            self.assertEqual(server.state.followed, ["42424242"])

    def test_like(self):
        with FakeTikTok() as server:
            code, out, err = run_cli(
                "like", "--video", self.VIDEO, "--cookies", self.cookies_file(),
                "--base-url", server.url,
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(server.state.liked, ["7300000000000000000"])
        self.assertIn("Liked video", out)

    def test_comment(self):
        with FakeTikTok() as server:
            code, _out, err = run_cli(
                "comment", "--video", self.VIDEO, "--text", "hello", "--cookies",
                self.cookies_file(), "--base-url", server.url,
            )
            self.assertEqual(code, 0, err)
            self.assertEqual(
                server.state.comments,
                [{"aweme_id": "7300000000000000000", "text": "hello"}],
            )

    def test_like_with_bad_video_is_a_clean_error(self):
        with FakeTikTok() as server:
            code, _out, err = run_cli(
                "like", "--video", "not a video", "--cookies", self.cookies_file(),
                "--base-url", server.url,
            )
        self.assertEqual(code, 1)
        self.assertIn("cannot find", err)

    def test_expired_session_exit_code(self):
        with FakeTikTok() as server:
            code, _out, err = run_cli(
                "like", "--video", self.VIDEO, "--cookie", "sessionid=expired",
                "--base-url", server.url, "--csrf-token", "fake-csrf-token",
            )
        self.assertEqual(code, 3)
        self.assertIn("log in", err.lower())


class MenuWiringTests(CliTestCase):
    def test_menu_subcommand_shows_the_banner(self):
        from unittest.mock import patch

        with FakeTikTok() as server, patch("builtins.input", side_effect=EOFError):
            code, out, _err = run_cli("menu", "--base-url", server.url)
        self.assertEqual(code, 0)
        self.assertIn("JzTikTok", out)

    def test_no_arguments_means_menu(self):
        from unittest.mock import patch

        with patch("builtins.input", side_effect=EOFError):
            code, out, _err = run_cli()
        self.assertEqual(code, 0)
        self.assertIn("1. Follow an account", out)


class ErrorTests(CliTestCase):
    def test_missing_cookies_is_a_clean_error(self):
        code, _out, err = run_cli("whoami")
        self.assertEqual(code, 1)
        self.assertIn("cookies", err.lower())

    def test_cookie_file_without_sessionid(self):
        path = Path(self.tmp.name) / "bad.txt"
        path.write_text(".tiktok.com\tTRUE\t/\tFALSE\t0\tttwid\tt\n", encoding="utf-8")
        code, _out, err = run_cli("whoami", "--cookies", str(path))
        self.assertEqual(code, 1)
        self.assertIn("sessionid", err)


if __name__ == "__main__":
    unittest.main()
