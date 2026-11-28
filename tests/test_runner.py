from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tiktok_repost_cleaner.api import TikTokClient
from tiktok_repost_cleaner.errors import NotLoggedIn
from tiktok_repost_cleaner.fake_tiktok import FAKE_SEC_UID, FakeTikTok
from tiktok_repost_cleaner.runner import cleanup
from tiktok_repost_cleaner.state import Journal


def client_for(server: FakeTikTok, **overrides) -> TikTokClient:
    options = {
        "cookies": server.cookies(),
        "base_url": server.url,
        "min_interval": 0.0,
        "sleep": lambda _seconds: None,
    }
    options.update(overrides)
    return TikTokClient(**options)


class RunnerTests(unittest.TestCase):
    def test_dry_run_touches_nothing(self):
        with FakeTikTok(total=10) as server:
            report = cleanup(client_for(server), FAKE_SEC_UID, dry_run=True, delay=0)
            self.assertEqual(report.found, 10)
            self.assertTrue(report.dry_run)
            self.assertEqual(report.deleted, 0)
            self.assertEqual(server.deleted, set())

    def test_deletes_everything_and_verifies(self):
        with FakeTikTok(total=17) as server:
            report = cleanup(client_for(server), FAKE_SEC_UID, dry_run=False, delay=0)
            self.assertEqual(report.found, 17)
            self.assertEqual(report.deleted, 17)
            self.assertEqual(report.failed, 0)
            self.assertEqual(report.remaining, 0)
            self.assertEqual(len(server.deleted), 17)

    def test_limit_deletes_only_that_many(self):
        with FakeTikTok(total=9) as server:
            report = cleanup(
                client_for(server), FAKE_SEC_UID, limit=4, dry_run=False, delay=0, verify=False
            )
            self.assertEqual(report.found, 4)
            self.assertEqual(report.deleted, 4)
            self.assertEqual(len(server.deleted), 4)

    def test_journal_prevents_double_deleting(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "removed.jsonl")
            with FakeTikTok(total=6) as server:
                ids = server.state.item_ids()
                for item_id in ids[:2]:
                    journal.record(item_id, True)
                report = cleanup(
                    client_for(server),
                    FAKE_SEC_UID,
                    dry_run=False,
                    delay=0,
                    journal=journal,
                )
                self.assertEqual(report.skipped, 2)
                self.assertEqual(report.deleted, 4)
                self.assertEqual(len(server.deleted), 4)
            self.assertEqual(journal.removed_ids(), set(ids))

    def test_failed_delete_is_recorded_and_run_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(Path(tmp) / "removed.jsonl")
            flaky = {"7000000000000000002"}
            with FakeTikTok(total=5, flaky_ids=flaky) as server:
                report = cleanup(
                    client_for(server),
                    FAKE_SEC_UID,
                    dry_run=False,
                    delay=0,
                    verify=False,
                    journal=journal,
                )
                self.assertEqual(report.failed, 1)
                self.assertEqual(report.deleted, 4)
                self.assertEqual(report.failures[0][0], "7000000000000000002")
                # The failed one is not in the "done" set, so a retry will try it again.
                self.assertNotIn("7000000000000000002", journal.removed_ids())
                self.assertEqual(len(journal.removed_ids()), 4)

    def test_expired_session_aborts_instead_of_burning_through_the_list(self):
        with FakeTikTok(total=5) as server:
            client = TikTokClient(
                cookies={"sessionid": "stale"},
                base_url=server.url,
                min_interval=0.0,
                sleep=lambda _s: None,
            )
            with self.assertRaises(NotLoggedIn):
                cleanup(client, FAKE_SEC_UID, dry_run=False, delay=0)
            posts = [r for r in server.requests if r["method"] == "POST"]
            self.assertEqual(len(posts), 1)

    def test_events_are_emitted_in_order(self):
        events: list[tuple[str, dict]] = []
        with FakeTikTok(total=2) as server:
            cleanup(
                client_for(server),
                FAKE_SEC_UID,
                dry_run=False,
                delay=0,
                on_event=lambda kind, **data: events.append((kind, data)),
            )
        kinds = [kind for kind, _ in events]
        self.assertEqual(kinds[0], "scan_start")
        self.assertIn("scan_page", kinds)
        self.assertIn("deleted", kinds)
        self.assertEqual(kinds[-1], "verified")
        self.assertIn("verify_page", kinds)


if __name__ == "__main__":
    unittest.main()
