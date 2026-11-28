from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tiktok_repost_cleaner.cookies import (
    CookieError,
    ensure_session,
    load_cookies,
    parse_cookie_header,
    parse_cookies,
    parse_json_export,
    parse_netscape,
    session_cookie,
)


NETSCAPE = (
    "# Netscape HTTP Cookie File\n"
    "# a comment line that must be ignored\n"
    "#HttpOnly_.tiktok.com\tTRUE\t/\tTRUE\t1893456000\tsessionid\tdeadbeef\n"
    ".tiktok.com\tTRUE\t/\tFALSE\t1893456000\tttwid\t1%7Cabc\n"
)


class NetscapeTests(unittest.TestCase):
    def test_reads_httponly_session(self):
        cookies = parse_netscape(NETSCAPE)
        self.assertEqual(cookies["sessionid"], "deadbeef")
        self.assertEqual(cookies["ttwid"], "1%7Cabc")

    def test_ignores_comments_and_broken_rows(self):
        cookies = parse_netscape("#comment\nnot-a-cookie-row\n")
        self.assertEqual(cookies, {})

    def test_session_cookie_prefers_sessionid(self):
        self.assertEqual(session_cookie({"sessionid": "a", "sessionid_ss": "b"}), "a")
        self.assertEqual(session_cookie({"sessionid_ss": "b"}), "b")
        self.assertIsNone(session_cookie({}))


class HeaderTests(unittest.TestCase):
    def test_parses_header(self):
        cookies = parse_cookie_header("sessionid=abc; ttwid=xyz; empty=")
        self.assertEqual(cookies, {"sessionid": "abc", "ttwid": "xyz", "empty": ""})


class JsonTests(unittest.TestCase):
    def test_playwright_storage_state(self):
        text = json.dumps({"cookies": [{"name": "sessionid", "value": "s1"}]})
        self.assertEqual(parse_json_export(text), {"sessionid": "s1"})

    def test_flat_mapping(self):
        self.assertEqual(parse_json_export('{"sessionid": "s2"}'), {"sessionid": "s2"})

    def test_list_of_cookies(self):
        self.assertEqual(
            parse_json_export('[{"name": "a", "value": "1"}, {"name": "b", "value": "2"}]'),
            {"a": "1", "b": "2"},
        )

    def test_invalid_json(self):
        with self.assertRaises(CookieError):
            parse_json_export("{not json")


class LoadTests(unittest.TestCase):
    def test_autodetect_netscape_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.txt"
            path.write_text(NETSCAPE, encoding="utf-8")
            self.assertEqual(load_cookies(str(path))["sessionid"], "deadbeef")

    def test_loads_json_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cookies.json"
            path.write_text('{"cookies": [{"name": "sessionid", "value": "j"}]}', encoding="utf-8")
            self.assertEqual(load_cookies(str(path))["sessionid"], "j")

    def test_inline_header(self):
        self.assertEqual(load_cookies("sessionid=inline; ttwid=t")["sessionid"], "inline")

    def test_missing_file_is_an_error(self):
        with self.assertRaises(CookieError):
            load_cookies("/nonexistent/path/cookies.txt")

    def test_environment_variable(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.txt"
            path.write_text(NETSCAPE, encoding="utf-8")
            old = os.environ.get("TIKTOK_COOKIES")
            os.environ["TIKTOK_COOKIES"] = str(path)
            try:
                self.assertEqual(load_cookies(None)["sessionid"], "deadbeef")
            finally:
                if old is None:
                    os.environ.pop("TIKTOK_COOKIES", None)
                else:
                    os.environ["TIKTOK_COOKIES"] = old


class SessionTests(unittest.TestCase):
    def test_requires_session(self):
        ensure_session({"sessionid": "x"})
        with self.assertRaises(CookieError):
            ensure_session({"ttwid": "x"})

    def test_parse_cookies_detects_json(self):
        self.assertEqual(parse_cookies('{"sessionid": "q"}'), {"sessionid": "q"})


if __name__ == "__main__":
    unittest.main()
