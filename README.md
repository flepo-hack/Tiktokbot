# TikTok Repost Cleaner

Removes the reposts from **your own** TikTok profile, using the session cookies
of a browser where you are already logged in. The menu can also follow one
account, like one video and post one comment - exactly one real action each.

No password prompt. No bulk engagement bots: TikTok stores one like per account
per video and one follow per account, so "like this video 500 times" is not
something any script can do. A tool that promises it is lying.

```
$ repost-cleaner list --cookies ~/tiktok-cookies.txt
47 reposts on @yourhandle:
  1. 7711479669622639886  2026-11-23  @bobby_flay_  Who caught @tiktoklive_us today...
  2. 7710205091849923854  2026-11-21  @nasa  A new look at an old friend...

$ repost-cleaner delete --cookies ~/tiktok-cookies.txt          # dry run
Dry run: nothing will be removed. Re-run with --yes to delete.
...
Reposts found  : 47
Would remove   : 47

$ repost-cleaner delete --cookies ~/tiktok-cookies.txt --yes
[1/47] removed 7711479669622639886 (@bobby_flay_)
[2/47] removed 7710205091849923854 (@nasa)
...
Removed        : 47
Failed         : 0
Still on profile: 0
```

## What was wrong with the old version

The previous file (`JzTt`) could not do anything it claimed. Verified on
2026-11-28:

| Old claim | Reality |
| --- | --- |
| Login with e-mail + password via `api.tiktok.com/v1/auth/login` | Endpoint does not exist: **HTTP 404**. TikTok has no public password login API. |
| `POST /v1/video/{id}/like`, `/v1/user/follow`, `/v1/video/{id}/comment` | Invented endpoints (HTTP 404). The real routes are `/api/commit/item/digg/`, `/api/commit/follow/user/` and `/api/comment/publish/`, and each performs **one** action per account - an "amount" loop has nothing to do. |
| `DELETE /v1/repost/{id}` for the "delete repost bot" | Invented endpoint. A repost has no such id and no such route. |
| "Re-enter your password to confirm" | The tool never sent the password anywhere: it only compared it with the copy it already had in memory. Pure theatre, and a bad habit that trains people to type passwords into unknown scripts. |

All of that is gone. What is left uses the real endpoints and reports what
TikTok actually answered instead of printing invented success lines.

## How it actually works

TikTok's own web bundle contains the calls the website makes. Extracted from
`webapp-desktop` JavaScript and verified against the live site:

| Purpose | Endpoint | Observed without a session |
| --- | --- | --- |
| Read a profile's Reposts tab | `GET https://www.tiktok.com/api/repost/item_list/?secUid=…&count=30&cursor=…` | `200`, `statusCode: 0`, `itemList`, `hasMore`, `cursor` |
| Remove one repost | `POST https://www.tiktok.com/tiktok/v1/upvote/delete?item_id=…&aid=1988` | `{"status_code": 8, "status_msg": "Login expired"}` |
| Identify the logged-in account | `GET https://www.tiktok.com/api/user/detail/self/?aid=1988` | `statusCode: 10234, "User not logged in"` |

So the removal request is one the website itself sends; the only thing it needs
from you is the `sessionid` cookie. `status_code: 0` means the repost is gone.

The listing endpoint is public, so `list` works even with no cookies at all.
`delete` needs a session and refuses to start without one.

## Interactive menu

`bash Run` installs the dependency and starts the menu (this is the "1-5"
screen):

```
1. Follow an account      (one follow)
2. Like a video           (one like)
3. Comment on a video     (one comment)
4. Delete my reposts      (all of them)
5. Close
```

- **1-3** ask for the target, show it, ask for a `y/N` confirmation and then
  perform a single real request. They tell you the truth when it fails: an empty
  answer from TikTok means the request was refused, not that it worked.
- **4** asks for your cookies (a `cookies.txt` path, or a hidden `Cookie:`
  header paste - never a password), reads the whole repost list, and only
  deletes after you type `delete`.
- **5** closes.

The same actions are available non-interactively:

```bash
repost-cleaner follow --user nasa --cookies FILE          # one follow
repost-cleaner like   --video https://... --cookies FILE  # one like
repost-cleaner comment --video https://... --text "hi" --cookies FILE
```

These three routes expect TikTok's `tt-csrf-token` header. The tool sends the
`tt_csrf_token` cookie value automatically; if your export does not include that
cookie, copy the token from DevTools and pass `--csrf-token`. Without it TikTok
answers an empty body, and the tool says so instead of pretending.

## Install

Python 3.10+ and one dependency (`requests`).

Linux / macOS / Windows:

```bash
pip install requests
# or, to get the `repost-cleaner` command:
pip install .
```

Termux:

```bash
bash Run
```

## Get the cookies (no password)

1. Open <https://www.tiktok.com> in a browser and log in normally.
2. Get the cookies for `tiktok.com`, any of these ways:
   - DevTools → **Application** → **Cookies** → `https://www.tiktok.com`, then copy
     `sessionid` (and `ttwid` if present);
   - or export `cookies.txt` with a cookie-export extension (Netscape format);
   - or from a Playwright login, save the storage state JSON.
3. Keep the value private. `sessionid` is a live login token for your account;
   treat it like a password.

Then either point the tool at the file:

```bash
repost-cleaner whoami --cookies ~/tiktok-cookies.txt
```

or pass the header directly:

```bash
repost-cleaner whoami --cookie "sessionid=…; ttwid=…"
```

or set `TIKTOK_COOKIES` to a file path or header. Accepted formats: Netscape
`cookies.txt`, JSON (`{"cookies":[…]}` or `{"sessionid": "…"}`), or a raw
`Cookie:` header. `#HttpOnly_` lines are handled.

## Usage

```bash
repost-cleaner whoami   --cookies FILE     # which account is this?
repost-cleaner list     --cookies FILE     # what would be removed
repost-cleaner delete   --cookies FILE     # dry run: prints the plan only
repost-cleaner delete   --cookies FILE --yes
repost-cleaner selftest --live tiktok      # prove it, live, read-only

# public reading needs no cookies at all:
repost-cleaner list --user nasa --limit 10
```

Useful options:

| Option | Meaning |
| --- | --- |
| `--user HANDLE` | operate on another **public** profile's list (deleting still only works on your own account) |
| `--limit N` | stop after N reposts |
| `--yes` | actually delete. Without it every run is a dry run |
| `--delay 1.5` | base pause between deletes (jittered upward) |
| `--no-verify` | skip the final re-read of the profile |
| `--journal FILE` / `--no-journal` | where successes are recorded (default `~/.cache/tiktok-repost-cleaner/removed.jsonl`) |

Safety behaviour:

- the whole list is read **before** anything is deleted, so paging cannot skip items;
- `sessionid` expiry aborts the run instead of hammering TikTok;
- HTTP 429/5xx are retried with exponential backoff and `Retry-After`;
- every removed id is written to the journal, so an interrupted run resumes
  where it stopped and never deletes the same thing twice;
- the final re-read reports what is still on the profile.

Exit codes: `0` success, `1` error, `3` session not logged in.

## Test it on your own account, safely

`delete` needs your `sessionid`, so only you can run the deleting half. The
cheapest honest check is: remove exactly one repost and look at your profile.

```bash
repost-cleaner whoami --cookies FILE                 # 1. does the session work?
repost-cleaner list   --cookies FILE --limit 5       # 2. is this really my list?
repost-cleaner delete --cookies FILE                 # 3. dry run: shows the plan
repost-cleaner delete --cookies FILE --yes --limit 1 --no-verify
                                                     # 4. removes ONE repost
```

Open your profile's **Reposts** tab. If that one item is gone, the tool works on
your account. Then run it without `--limit` for the rest.

Big accounts: the scan reads every page (TikTok returns ~25-30 per page), so an
account with thousands of reposts takes minutes to scan and much longer to
clean. Progress is printed while scanning, `--limit` cuts both, and the journal
lets you stop (Ctrl+C) and continue later without repeating work. Deletion runs
at `--delay` seconds per item on purpose.

## Prove it works

```bash
python -m unittest discover -s tests -t .     # 90 tests, no network
python -m tiktok_repost_cleaner selftest      # 32 end-to-end checks
```

`selftest` starts a local server that speaks the same three endpoints and drives
the real client against it: pagination, deletes, verification, journal resume,
429/500 retries, expired sessions. It is HTTP, not a mock object.

The network tests are opt-in and read-only:

```bash
TT_LIVE_HANDLE=tiktok python -m unittest tests.test_live -v
```

They resolve a real profile, page its reposts through the real endpoint, and
confirm that `upvote/delete` answers with a TikTok status code (it answers
`status_code: 8` without cookies, which is how you know the route is real).

## Limitations, honestly

- These are private endpoints of a website, not a supported API. They can change
  without notice; the request shape lives in `tiktok_repost_cleaner/api.py` so a
  change is a small fix.
- The read path is verified live against a real account holding 4,917 reposts
  (222 pages, 4,917 unique ids, no gaps or repeats). The delete call is the same
  request the website makes and is verified to reach TikTok and answer with a
  status code, but a successful delete can only be verified from an account you
  own, because it needs that account's session cookie.
- TikTok's risk control may demand a browser-generated signature (`X-Bogus`) or
  show a captcha. This tool does not forge signatures; if TikTok starts refusing
  the calls, remove the reposts in the app until a new approach is published.
- A `sessionid` expires (weeks, sometimes days). `whoami` tells you when it did.
- Deleting many reposts quickly can get your account rate limited. Keep `--delay`
  sane; the default is deliberately slow.
- "Reposts" here means videos you reposted onto your profile. It does not undo
  likes, and it does not touch other people's videos.

## Rules and responsibility

- Only run this against **your own** account. `delete` proves the account with
  `whoami` and refuses to start otherwise.
- Automating your own account still interacts with TikTok in ways their terms do
  not promise to support. You accept the risk of rate limits or account flags.
- This project is not affiliated with, endorsed by, or supported by TikTok.
  Use at your own risk, under GPL-3.0 (see `LICENSE`).
