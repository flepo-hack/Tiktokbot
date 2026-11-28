"""Interactive menu shown by ``Run`` / ``python -m tiktok_repost_cleaner``.

The menu is honest about what a single account can do: TikTok counts one like
per video and one follow per account, so "like this video 500 times" is not a
thing any script can do. Every action here performs exactly one real request.
"""

from __future__ import annotations

import getpass
import os
import sys

from .api import TikTokClient, extract_video_id
from .cookies import COOKIE_ENV, ensure_session, load_cookies, session_cookie
from .errors import CleanerError, NotLoggedIn, TikTokError
from .runner import cleanup
from .state import Journal

BANNER = r"""
     _  ______ _   _ _    _ _    _
    | |/ /_  / | | (_)  | | | _| |_
 _  | ' / / /| |_| | |__| |__|  _| |_
| |_| . \/ /_|  _  |____|____|_|  |_|
|___|_|\_\___|_|  \_\   \_\   \_\  \_\
        [ JzTikTok Bot Suite ]
"""

MENU = """1. Follow an account      (one follow)
2. Like a video           (one like)
3. Comment on a video     (one comment)
4. Delete my reposts      (all of them)
5. Close"""

HONEST_NOTE = (
    "A like is one per account per video and a follow is one per account, so\n"
    "asking for an amount would be a lie. Each option below does one real action."
)


class Menu:
    def __init__(
        self,
        client: TikTokClient | None = None,
        *,
        ask=None,
        say=None,
        secret_ask=None,
        clear_screen: bool = True,
        base_url: str | None = None,
        journal: Journal | None = None,
    ) -> None:
        self.client = client
        self.base_url = base_url
        self.journal = journal
        # Resolve the interactive hooks at call time so tests can patch them.
        self.ask = ask or input
        self.say = say or print
        self.secret_ask = secret_ask or getpass.getpass
        self.clear_screen = clear_screen

    # --------------------------------------------------------------- plumbing

    def _clear(self) -> None:
        if self.clear_screen and sys.stdout.isatty():
            os.system("cls" if os.name == "nt" else "clear")

    def _screen(self) -> None:
        self._clear()
        self.say(BANNER)
        if self.client is not None:
            self.say("Session: logged in")
        else:
            self.say("Session: not loaded (option 4 asks for the cookies)")
        self.say(HONEST_NOTE)
        self.say("")
        self.say(MENU)

    def login(self) -> bool:
        """Load session cookies, asking for a file or a hidden header."""
        try:
            source = os.environ.get(COOKIE_ENV)
            if source:
                cookies = load_cookies(source)
            else:
                path = self.ask("Cookies file path (Enter = paste Cookie header): ").strip()
                if path:
                    cookies = load_cookies(path)
                else:
                    header = self.secret_ask("Cookie header (hidden): ").strip()
                    cookies = load_cookies(header)
            ensure_session(cookies)
            if session_cookie(cookies) is None:
                raise CleanerError("no sessionid cookie in that input")
            client = TikTokClient(
                cookies=cookies,
                min_interval=0.7,
                **({"base_url": self.base_url} if self.base_url else {}),
            )
            account = client.whoami()
        except (CleanerError, TikTokError) as exc:
            self.say(f"[!] Login failed: {exc}")
            return False
        self.client = client
        self.say(f"[+] Logged in as @{account.unique_id} ({account.nickname})")
        return True

    def _need_client(self) -> bool:
        return self.client is not None or self.login()

    def _confirm(self, question: str) -> bool:
        return self.ask(question).strip().lower() in {"y", "yes", "kyllä", "k"}

    # ----------------------------------------------------------------- actions

    def follow(self) -> None:
        if not self._need_client():
            return
        handle = self.ask("Username to follow: ").strip()
        if not handle:
            self.say("[!] No username given.")
            return
        try:
            profile = self.client.fetch_profile(handle)
        except TikTokError as exc:
            self.say(f"[!] {exc}")
            return
        self.say(f"Target: @{profile.unique_id} {profile.nickname} (user_id={profile.user_id})")
        if not profile.user_id:
            self.say("[!] Could not read the numeric user id from the profile.")
            return
        if not self._confirm("Follow this account? [y/N] "):
            self.say("Cancelled.")
            return
        try:
            self.client.follow_user(profile.user_id)
        except NotLoggedIn as exc:
            self.say(f"[!] Session expired: {exc}")
            self.client = None
            return
        except TikTokError as exc:
            self.say(f"[!] Follow failed: {exc}")
            return
        self.say(f"[+] Followed @{profile.unique_id}.")
        self.say("    TikTok stores one follow per account; repeating it changes nothing.")

    def like(self) -> None:
        if not self._need_client():
            return
        raw = self.ask("Video URL or id: ").strip()
        try:
            item_id = extract_video_id(raw)
        except ValueError as exc:
            self.say(f"[!] {exc}")
            return
        if not self._confirm(f"Like video {item_id}? [y/N] "):
            self.say("Cancelled.")
            return
        try:
            self.client.like_video(item_id)
        except NotLoggedIn as exc:
            self.say(f"[!] Session expired: {exc}")
            self.client = None
            return
        except TikTokError as exc:
            self.say(f"[!] Like failed: {exc}")
            return
        self.say(f"[+] Liked {item_id}.")
        self.say("    One like per account per video; a number of likes cannot be applied.")

    def comment(self) -> None:
        if not self._need_client():
            return
        raw = self.ask("Video URL or id: ").strip()
        try:
            item_id = extract_video_id(raw)
        except ValueError as exc:
            self.say(f"[!] {exc}")
            return
        text = self.ask("Comment text: ").strip()
        if not text:
            self.say("[!] Empty comment, nothing sent.")
            return
        self.say(f"Comment on {item_id}: {text}")
        if not self._confirm("Post this comment? [y/N] "):
            self.say("Cancelled.")
            return
        try:
            self.client.comment_video(item_id, text)
        except NotLoggedIn as exc:
            self.say(f"[!] Session expired: {exc}")
            self.client = None
            return
        except TikTokError as exc:
            self.say(f"[!] Comment failed: {exc}")
            return
        self.say("[+] Comment posted.")

    def delete_reposts(self) -> None:
        if not self._need_client():
            return
        try:
            account = self.client.whoami()
        except NotLoggedIn as exc:
            self.say(f"[!] Session expired: {exc}")
            self.client = None
            return
        except TikTokError as exc:
            self.say(f"[!] {exc}")
            return
        self.say(f"Account: @{account.unique_id} ({account.nickname})")
        self.say("Reading the repost list...")
        try:
            reposts = self.client.list_reposts(
                account.sec_uid,
                on_page=lambda page, seen: self.say(f"  page {page}: {seen} reposts")
                if page % 5 == 0 or page == 1
                else None,
            )
        except TikTokError as exc:
            self.say(f"[!] Could not read the list: {exc}")
            return
        if not reposts:
            self.say("[+] There are no reposts to delete.")
            return
        self.say(f"Found {len(reposts)} reposts.")
        confirmation = self.ask(
            f"Delete ALL {len(reposts)} reposts? Type 'delete' to confirm: "
        ).strip()
        if confirmation != "delete":
            self.say("Cancelled. Nothing was deleted.")
            return
        report = cleanup(
            self.client,
            account.sec_uid,
            dry_run=False,
            verify=False,
            delay=1.5,
            journal=self.journal or Journal(),
            on_event=lambda kind, **data: self.say(
                f"[{data['index']}/{data['total']}] removed {data['repost'].item_id}"
            )
            if kind == "deleted"
            else (
                f"[{data['index']}/{data['total']}] FAILED {data['repost'].item_id}: {data['error']}"
                if kind == "delete_failed"
                else None
            ),
        )
        self.say("")
        self.say(f"Removed: {report.deleted}")
        self.say(f"Failed : {report.failed}")
        for item_id, error in report.failures[:5]:
            self.say(f"  {item_id}: {error}")
        self.say("Already removed ids are remembered, so a re-run continues where this stopped.")

    # -------------------------------------------------------------------- loop

    def run(self) -> int:
        handlers = {
            "1": self.follow,
            "2": self.like,
            "3": self.comment,
            "4": self.delete_reposts,
        }
        while True:
            self._screen()
            try:
                choice = self.ask("Select option: ").strip()
            except EOFError:
                self.say("")
                return 0
            if choice == "5":
                self.say("Closing.")
                return 0
            handler = handlers.get(choice)
            if handler is None:
                self.say("[!] Unknown option.")
            else:
                try:
                    handler()
                except NotLoggedIn as exc:
                    self.say(f"[!] Session expired: {exc}")
                    self.client = None
                except TikTokError as exc:
                    self.say(f"[!] {exc}")
                except CleanerError as exc:
                    self.say(f"[!] {exc}")
            try:
                self.ask("Press Enter to return to the menu...")
            except EOFError:
                return 0


def run_menu(client: TikTokClient | None = None, *, base_url: str | None = None) -> int:
    return Menu(client=client, base_url=base_url).run()
