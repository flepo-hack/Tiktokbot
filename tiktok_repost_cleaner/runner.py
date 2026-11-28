"""Orchestration: collect the reposts, then remove them one by one."""

from __future__ import annotations

import random
from typing import Callable

from .api import TikTokClient
from .errors import NotLoggedIn, TikTokError
from .models import CleanupReport, Repost
from .state import Journal

Event = Callable[..., None]


def _noop(*_: object, **__: object) -> None:
    return None


def cleanup(
    client: TikTokClient,
    sec_uid: str,
    *,
    limit: int | None = None,
    dry_run: bool = True,
    verify: bool = True,
    delay: float = 1.0,
    journal: Journal | None = None,
    on_event: Event = _noop,
) -> CleanupReport:
    """Remove reposts of one profile.

    The whole list is collected before anything is deleted. Deleting while
    paging would shift the cursor and skip items.
    """
    report = CleanupReport(dry_run=dry_run)
    rng = random.Random()

    on_event("scan_start")
    reposts: list[Repost] = client.list_reposts(
        sec_uid,
        limit=limit,
        on_page=lambda page, seen: on_event("scan_page", page=page, seen=seen),
    )
    report.found = len(reposts)
    on_event("scan_done", count=len(reposts), reposts=reposts)

    already = journal.removed_ids() if journal else set()
    pending = [r for r in reposts if r.item_id not in already]
    report.skipped = len(reposts) - len(pending)
    if report.skipped:
        on_event("skipped", count=report.skipped)

    if dry_run:
        return report

    for index, repost in enumerate(pending, start=1):
        try:
            client.delete_repost(repost.item_id)
        except NotLoggedIn:
            raise
        except TikTokError as exc:
            report.failed += 1
            report.failures.append((repost.item_id, str(exc)))
            if journal:
                journal.record(repost.item_id, False, str(exc))
            on_event("delete_failed", index=index, total=len(pending), repost=repost, error=str(exc))
        else:
            report.deleted += 1
            if journal:
                journal.record(repost.item_id, True)
            on_event("deleted", index=index, total=len(pending), repost=repost)

        if index < len(pending) and delay > 0:
            client.sleep(delay + rng.uniform(0.0, delay * 0.5))

    if verify:
        remaining = client.list_reposts(
            sec_uid,
            on_page=lambda page, seen: on_event("verify_page", page=page, seen=seen),
        )
        if limit is None:
            report.remaining = len(remaining)
        else:
            pending_ids = {repost.item_id for repost in pending}
            report.remaining = sum(1 for repost in remaining if repost.item_id in pending_ids)
        on_event("verified", remaining=report.remaining)

    return report
