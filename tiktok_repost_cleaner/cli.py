"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys

from . import __version__
from .api import BASE_URL, DEFAULT_USER_AGENT, TikTokClient, extract_video_id
from .cookies import COOKIE_ENV, load_cookies, session_cookie
from .errors import CleanerError, NotLoggedIn, TikTokError
from .models import Account
from .runner import cleanup
from .state import Journal

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NOT_LOGGED_IN = 3


def _add_connection_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cookies",
        metavar="FILE",
        help="cookies.txt / JSON export of a logged-in tiktok.com tab",
    )
    parser.add_argument(
        "--cookie",
        metavar="HEADER",
        help="raw Cookie header, e.g. 'sessionid=...; ttwid=...'",
    )
    parser.add_argument("--user-agent", default=DEFAULT_USER_AGENT, help=argparse.SUPPRESS)
    parser.add_argument("--base-url", default=BASE_URL, help=argparse.SUPPRESS)
    parser.add_argument(
        "--csrf-token",
        default=None,
        help="value of TikTok's tt_csrf_token cookie, if you have to paste it by hand",
    )
    parser.add_argument("--timeout", type=float, default=25.0)
    parser.add_argument("--retries", type=int, default=4)
    parser.add_argument("--min-interval", type=float, default=0.7, help="seconds between requests")
    parser.add_argument("-v", "--verbose", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repost-cleaner",
        description=(
            "Remove reposts from your own TikTok account. It uses the session "
            "cookies of a browser where you are already logged in - it never "
            "asks for a password."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    _add_connection_options(common)

    sub = parser.add_subparsers(dest="command", required=True)

    whoami = sub.add_parser(
        "whoami", parents=[common], help="show which account the cookies belong to"
    )
    whoami.set_defaults(func=cmd_whoami)

    listing = sub.add_parser(
        "list", parents=[common], help="print the reposts without touching them"
    )
    listing.add_argument("--user", help="profile to inspect (default: your own account)")
    listing.add_argument("--limit", type=int, default=None, help="stop after N reposts")
    listing.add_argument("--json", action="store_true", help="machine readable output")
    listing.set_defaults(func=cmd_list)

    delete = sub.add_parser("delete", parents=[common], help="remove reposts")
    delete.add_argument("--user", help="profile to clean (default: your own account)")
    delete.add_argument("--limit", type=int, default=None, help="remove at most N reposts")
    delete.add_argument(
        "--yes",
        action="store_true",
        help="really delete; without this flag the command only prints a plan",
    )
    delete.add_argument("--delay", type=float, default=1.5, help="base pause between deletes")
    delete.add_argument("--no-verify", action="store_true", help="skip the final re-read")
    delete.add_argument("--journal", metavar="FILE", help="where to record removed ids")
    delete.add_argument("--no-journal", action="store_true", help="do not record anything")
    delete.set_defaults(func=cmd_delete)

    follow = sub.add_parser("follow", parents=[common], help="follow one account once")
    follow.add_argument("--user", required=True, help="account to follow")
    follow.set_defaults(func=cmd_follow)

    like = sub.add_parser("like", parents=[common], help="like one video once")
    like.add_argument("--video", required=True, help="video URL or numeric id")
    like.set_defaults(func=cmd_like)

    comment = sub.add_parser("comment", parents=[common], help="post one comment")
    comment.add_argument("--video", required=True, help="video URL or numeric id")
    comment.add_argument("--text", required=True, help="comment text")
    comment.set_defaults(func=cmd_comment)

    menu = sub.add_parser(
        "menu", parents=[common], help="interactive menu (what Run starts)"
    )
    menu.set_defaults(func=cmd_menu)

    selftest = sub.add_parser(
        "selftest", parents=[common], help="prove the tool works against a local fake TikTok"
    )
    selftest.add_argument(
        "--live",
        metavar="HANDLE",
        help="also read that public profile from the real tiktok.com (read-only)",
    )
    selftest.set_defaults(func=cmd_selftest)

    return parser


def _client(
    args: argparse.Namespace, base_url: str | None = None, *, require_session: bool = True
) -> TikTokClient:
    source = args.cookies or args.cookie
    if source:
        cookies = load_cookies(source)
    elif require_session:
        cookies = load_cookies(None)
    else:
        # Reading a public profile needs no identity at all.
        cookies = {}
    if require_session and session_cookie(cookies) is None:
        raise CleanerError(
            "no sessionid cookie found. Export the cookies of a logged-in "
            f"tiktok.com tab (or set {COOKIE_ENV})."
        )
    return TikTokClient(
        cookies=cookies,
        user_agent=args.user_agent,
        timeout=args.timeout,
        retries=args.retries,
        min_interval=args.min_interval,
        base_url=base_url or args.base_url,
        csrf_token=args.csrf_token,
    )


def _print_account(account: Account) -> None:
    print(f"Account : @{account.unique_id} ({account.nickname})")
    print(f"User id : {account.user_id}")
    print(f"SecUid  : {account.sec_uid}")
    if account.follower_count or account.video_count:
        print(
            f"Stats   : {account.follower_count} followers, "
            f"{account.video_count} videos"
        )


def _resolve_sec_uid(
    client: TikTokClient, user: str | None, *, quiet: bool = False
) -> tuple[str, str]:
    if user:
        return client.resolve_profile(user)
    account = client.whoami()
    if not quiet:
        _print_account(account)
    return account.unique_id, account.sec_uid


def cmd_whoami(args: argparse.Namespace) -> int:
    client = _client(args)
    _print_account(client.whoami())
    return EXIT_OK


def cmd_list(args: argparse.Namespace) -> int:
    client = _client(args, require_session=args.user is None)
    unique_id, sec_uid = _resolve_sec_uid(client, args.user, quiet=args.json)
    progress = _Progress("reading")
    try:
        reposts = client.list_reposts(sec_uid, limit=args.limit, on_page=progress)
    finally:
        progress.done()
    if args.json:
        payload = [
            {
                "item_id": repost.item_id,
                "author": repost.author,
                "desc": repost.desc,
                "created_at": repost.created_at.isoformat() if repost.created_at else None,
                "url": repost.url,
                "play_count": repost.play_count,
            }
            for repost in reposts
        ]
        json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
        return EXIT_OK
    print(f"{len(reposts)} reposts on @{unique_id}:")
    for index, repost in enumerate(reposts, start=1):
        print(f"{index:3d}. {repost.summary()}")
    return EXIT_OK


class _Progress:
    """Page counter: rewrites one line on a TTY, logs every 5th page otherwise."""

    def __init__(self, label: str) -> None:
        self.label = label
        self.tty = sys.stderr.isatty()

    def __call__(self, page: int, seen: int) -> None:
        if not self.tty and page % 5 and page != 1:
            return
        line = f"  {self.label}: page {page}, {seen} reposts"
        if self.tty:
            sys.stderr.write("\r" + line.ljust(72))
        else:
            sys.stderr.write(line + "\n")
        sys.stderr.flush()

    def done(self) -> None:
        if self.tty:
            sys.stderr.write("\n")
            sys.stderr.flush()


def _event_printer(args: argparse.Namespace):
    scan = _Progress("reading")
    verify = _Progress("verifying")

    def emit(kind: str, **data: object) -> None:
        if kind == "scan_start":
            print("Reading the repost list...")
        elif kind == "scan_page":
            scan(int(data["page"]), int(data["seen"]))
        elif kind == "scan_done":
            scan.done()
            print(f"Found {data.get('count')} reposts.")
            if args.verbose:
                for repost in data.get("reposts", []):  # type: ignore[union-attr]
                    print(f"  {repost.summary()}")
        elif kind == "verify_page":
            verify(int(data["page"]), int(data["seen"]))
        elif kind == "skipped":
            print(f"Skipping {data.get('count')} reposts recorded as already removed.")
        elif kind == "deleted":
            repost = data["repost"]
            print(f"[{data['index']}/{data['total']}] removed {repost.item_id} (@{repost.author})")
        elif kind == "delete_failed":
            print(f"[{data['index']}/{data['total']}] FAILED {data['repost'].item_id}: {data['error']}")
        elif kind == "verified":
            verify.done()
            print(f"Reposts left on the profile: {data['remaining']}")

    return emit


def cmd_delete(args: argparse.Namespace) -> int:
    client = _client(args)
    account = client.whoami()
    _print_account(account)
    if args.user and args.user.strip().lstrip("@") not in (account.unique_id, account.sec_uid):
        raise CleanerError(
            f"--user {args.user} is not the account these cookies belong to "
            f"(@{account.unique_id}). Deleting reposts only works on your own account."
        )
    unique_id, sec_uid = account.unique_id, account.sec_uid
    journal = None if args.no_journal else Journal(args.journal)
    dry_run = not args.yes

    if dry_run:
        print("Dry run: nothing will be removed. Re-run with --yes to delete.")

    report = cleanup(
        client,
        sec_uid,
        limit=args.limit,
        dry_run=dry_run,
        verify=not args.no_verify,
        delay=args.delay,
        journal=journal,
        on_event=_event_printer(args),
    )

    print()
    print(f"Profile        : @{unique_id}")
    print(f"Reposts found  : {report.found}")
    if report.skipped:
        print(f"Already removed: {report.skipped}")
    if dry_run:
        print("Would remove   : " + str(report.found - report.skipped))
        return EXIT_OK
    print(f"Removed        : {report.deleted}")
    print(f"Failed         : {report.failed}")
    if report.remaining is not None:
        print(f"Still on profile: {report.remaining}")
    if report.failures:
        print("Failures:")
        for item_id, error in report.failures:
            print(f"  {item_id}: {error}")
        return EXIT_ERROR
    return EXIT_OK


def cmd_follow(args: argparse.Namespace) -> int:
    client = _client(args)
    _print_account(client.whoami())
    profile = client.fetch_profile(args.user)
    if not profile.user_id:
        raise CleanerError(f"could not read the numeric user id of @{profile.unique_id}")
    client.follow_user(profile.user_id)
    print(f"Followed @{profile.unique_id} (user_id {profile.user_id}).")
    print("TikTok stores one follow per account; repeating it changes nothing.")
    return EXIT_OK


def cmd_like(args: argparse.Namespace) -> int:
    client = _client(args)
    _print_account(client.whoami())
    try:
        item_id = extract_video_id(args.video)
    except ValueError as exc:
        raise CleanerError(str(exc)) from exc
    client.like_video(item_id)
    print(f"Liked video {item_id}. One like per account per video; extra likes do nothing.")
    return EXIT_OK


def cmd_comment(args: argparse.Namespace) -> int:
    client = _client(args)
    _print_account(client.whoami())
    try:
        item_id = extract_video_id(args.video)
    except ValueError as exc:
        raise CleanerError(str(exc)) from exc
    text = args.text.strip()
    if not text:
        raise CleanerError("comment text is empty")
    client.comment_video(item_id, text)
    print(f"Commented on {item_id}.")
    return EXIT_OK


def cmd_menu(args: argparse.Namespace) -> int:
    from .menu import Menu

    client = None
    if args.cookies or args.cookie:
        try:
            client = _client(args)
            account = client.whoami()
            print(f"Logged in as @{account.unique_id} ({account.nickname})")
        except (CleanerError, TikTokError) as exc:
            print(f"[!] Cookies did not work: {exc}")
            client = None
    return Menu(client=client, base_url=args.base_url).run()


def cmd_selftest(args: argparse.Namespace) -> int:
    from .selftest import run_selftest

    return EXIT_OK if run_selftest(live_handle=args.live) else EXIT_ERROR


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["menu"]
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except NotLoggedIn as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_NOT_LOGGED_IN
    except TikTokError as exc:
        print(f"tiktok error: {exc}", file=sys.stderr)
        if exc.body:
            print(f"response: {exc.body}", file=sys.stderr)
        return EXIT_ERROR
    except CleanerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
