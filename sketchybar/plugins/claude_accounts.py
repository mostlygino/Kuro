"""Which Claude account is live, and a switch between them, in the Claude card.

    claude_accounts.py refresh       the card's account rows, the live one in pink
    claude_accounts.py switch <id>   make that account the live one
    claude_accounts.py --self-test   the rules below, checked

Off unless sketchybar/local.sh names the switcher:

    export CLAUDE_ACCOUNTS_CLI="$HOME/.clonk/bin/clonk"

Clonk is the one tool here that holds more than one Claude login and switches
between them itself: its accounts sit in the macOS keychain, the active one
runs every new Claude turn, and the rest stand by. This asks it through its own
command line, `clonk action run accounts.claude_status` and
`accounts.claude_activate`, and nothing else. The status answer carries emails,
ids and states, never a token, and this file never reads a credential: no
keychain, no Clonk files. Switching is Clonk's own account action, so Clonk asks
for a yes in its window first, and running chats move at their next turn.

Clonk also switches by itself: when the active account reaches its usage limit
it moves to a standby. That is the auto-switch, and this file does not run a
second one, which would race Clonk's and clear the cooldown it keeps on a spent
account. What it does is show it: an account at its limit says when it comes back, and when the
live account changes, a single notice says so (and why, when the old one ran
out). Only the account id is remembered for that, in the cache.

The bar never starts Clonk. Its CLI opens the app when it cannot find it, so the
CLI is only called while Clonk is already running; otherwise the rows are taken
away until it is back.

The live account is shown in the card and not as a label on the bar: the badges
are laid out by a measured chain of ink margins (sketchybarrc), and a text item
dropped into it landed on the next badge (2026-11-30).

With the switcher on and Clonk running, the burst and the card's usage rows
are the live account's, from Clonk (`usage.quotas`), and every reading is kept
per account (USAGE_DIR). A reading is filed under an account only when Clonk
named that account live both before and after asking, and the answer is newer
than the ask; so account A's numbers are never shown while B is live. After a
switch the burst shows B's last known reading in grey, or a dim grey burst
when there is none, until B's own fresh reading arrives (`usage cached`, then
`usage fresh`, run by claude_usage.sh). Without Clonk, claude_usage.sh reads
Claude Code's own login, as it always has.

With CLAUDE_AUTO_SWITCH=1 (local.sh) the watch also covers what Clonk's own
failover does not: Clonk moves accounts only when one of its chats hits the
limit, so terminals running out move nothing. When Kuro's own reading says the
live account is out (session or week spent) and Clonk has not moved within
AUTO_WAIT seconds, and another account has room, Kuro asks Clonk once
(`accounts.claude_activate`, in the background) and posts a notice; Clonk's
confirmation is the one click (Clonk cannot always-allow an Account action).
Once per limit event: a denied or ignored ask is not repeated until the next
limit or a switch, and asks are AUTO_COOLDOWN apart. Both out: nothing.

A switch is seen within WATCH_EVERY seconds wherever it happened (the card,
Clonk's window, Clonk's own failover): `refresh` runs that often, one local
status call, and on a new live account it triggers claude_usage_now at once.

New terminals follow the live account too, when ~/.config/kuro/claude-accounts
maps each account to a Claude Code config folder (`email=/path`, one per line,
written by hand; the default ~/.claude is one of them). Claude Code keeps one
login per folder (CLAUDE_CONFIG_DIR), signed in once with its own
`CLAUDE_CONFIG_DIR=<folder> claude auth login`, so a switch copies no token.
Every refresh writes ~/.config/kuro/claude-terminal.zsh for the live account,
which the shell's rc sources: a `claude` function that sets the folder, not an
exported variable, so an app that reads the login shell's environment (Clonk's
own chats) is never moved. Shells already open keep their account; a folder
that is not signed in as its account yet is never pointed at, and the card says
so. The card's terminals row is read back from that file.
"""

import datetime
import fcntl
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time

PINK = "0xffff6ac1"      # Kuro's pink: the Wi-Fi badge's second colour
TEXT = "0xfff5f5f7"
MUTED = "0xff8e8e93"
# A row you can switch to is a button (card_button in sketchybarrc): a 20% white
# capsule behind "switch"; the live and spent rows draw none.
BUTTON, NO_BUTTON = "0x33f5f5f7", "0x00000000"


def align_for(button):
    """Centred in its capsule; without one, on the right like the values above."""
    return "right" if button == NO_BUTTON else "center"
ROWS = 3                 # claude.acct1..3, made by sketchybarrc
ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
# The CLI's path is baked into each row's click_script (a click script does not
# inherit local.sh), so only a plain absolute path without quotes or spaces.
PLAIN_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
CACHE = pathlib.Path.home() / ".cache" / "sketchybar"
LOCK = CACHE / "claude-accounts.lock"
LAST_ACTIVE = CACHE / "claude-accounts-active"   # "<id> <since> <previous id>", nothing else
USAGE_DIR = CACHE / "claude-usage" / "accounts"  # one reading per account id: percentages and resets
ROWS_DIGEST = CACHE / "claude-accounts-rows"     # what each card row last showed (sketchybarrc clears it)
MOTION = pathlib.Path(__file__).resolve().parent.parent / "assets" / "motionwatch"
FADE_OUT, FADE_IN, RECOLOUR = 110, 200, 300   # ms: a row crossfades out, swaps, fades in
AUTO_STATE = CACHE / "claude-auto-switch"   # the last limit event seen and asked about: ids and times only
AUTO_WAIT = 30            # seconds Clonk gets to switch by itself first
AUTO_COOLDOWN = 600       # seconds between two asks, whatever happens
WATCH_EVERY = 10          # seconds; the acct1 row's update_freq in sketchybarrc
STALE_AFTER = 1200        # as claude_usage.sh: older than this and nothing fresh is an error
CLAUDE_ORANGE = "0xffd97757"
LOW = "0xffff453a"
STALE_GREY = "0xff8e8e93"     # the right account's reading, not fresh yet
LOADING_GREY = "0x738e8e93"   # no reading for this account yet: a dim, neutral burst
KURO = pathlib.Path.home() / ".config" / "kuro"
ACCOUNT_DIRS = KURO / "claude-accounts"        # email=/config/folder, by hand
TERMINAL_FILE = KURO / "claude-terminal.zsh"   # sourced by new shells, written here
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+")


def short_labels(emails):
    """`.com` and `.nl` for two addresses that differ there; when that would
    not tell them apart, the part before the @, cut to twelve characters, so a
    whole address never sits on the bar."""
    def tail(email):
        domain = email.rpartition("@")[2]
        return "." + domain.rpartition(".")[2] if "." in domain else email
    tails = [tail(e) for e in emails]
    return tails if len(set(tails)) == len(tails) else [e.partition("@")[0][:12] for e in emails]


def accounts_of(status):
    """The listed accounts with a plain id, at most ROWS, whatever else came back."""
    listed = status.get("accounts") if isinstance(status, dict) else None
    if not isinstance(listed, list):
        return []
    return [a for a in listed if isinstance(a, dict) and ACCOUNT_ID.fullmatch(str(a.get("id", "")))][:ROWS]


def active_id(status, accounts):
    """Clonk's activeId when it is one of the listed accounts, else the one marked active."""
    wanted = status.get("activeId") if isinstance(status, dict) else None
    ids = [a["id"] for a in accounts]
    if wanted in ids:
        return wanted
    return next((a["id"] for a in accounts if a.get("status") == "active"), "")


def back_at(until_ms, now=None):
    """When a spent account comes back: "14:30", or "Tue 14:30" past the day."""
    try:
        until = int(until_ms) / 1000
    except (TypeError, ValueError):
        return ""
    now = now if now is not None else time.time()
    if until <= now:
        return ""
    return time.strftime("%H:%M" if until - now < 20 * 3600 else "%a %H:%M", time.localtime(until))


def rows(status, now=None):
    """(row item, context, value, colour, click) per account, and the live label.

    The live account is pink and has no click: activating it again would clear
    its usage-limit cooldown for nothing. An account at its limit says when it
    is back; when every one is, they all say so and nothing moves."""
    accounts = accounts_of(status)
    live_id = active_id(status, accounts)
    labels = short_labels([str(a.get("label") or "") for a in accounts])
    out, live = [], ""
    for n, (account, label) in enumerate(zip(accounts, labels), start=1):
        context = f"Account {label}"
        limited = account.get("status") == "limitReached"
        value = "active"
        if limited:
            when = back_at(account.get("quotaExhaustedUntil"), now)
            value = f"limit · {when}" if when else "at limit"
        if account["id"] == live_id:
            out.append((f"claude.acct{n}", context, value, PINK, ""))
            live = label
        else:
            out.append((f"claude.acct{n}", context, value if limited else "switch",
                        MUTED if limited else TEXT, account["id"]))
    return out, live


def switch_notice(previous_id, status, now=None):
    """The one line to say when the live account changed since `previous_id`,
    or "" when it did not, or when there is nothing to compare with."""
    accounts = accounts_of(status)
    current = active_id(status, accounts)
    ids = [a["id"] for a in accounts]
    if not previous_id or not current or current == previous_id or previous_id not in ids:
        return ""
    labels = dict(zip(ids, short_labels([str(a.get("label") or "") for a in accounts])))
    old = next(a for a in accounts if a["id"] == previous_id)
    line = f"Claude switched to {labels[current]}"
    if old.get("status") == "limitReached":
        when = back_at(old.get("quotaExhaustedUntil"), now)
        line += f": {labels[previous_id]} is out" + (f" until {when}" if when else "")
    return line


def notify(line):
    """A macOS notification, the text passed as an argument and never as script."""
    try:
        subprocess.run(["/usr/bin/osascript", "-e", "on run argv",
                        "-e", 'display notification (item 1 of argv) with title "Kuro"',
                        "-e", "end run", line], timeout=5, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def finite(value, low=-1e15, high=1e15):
    """A plain number inside sane bounds, or None: NaN, infinities and absurd
    times from a tampered or odd answer never reach arithmetic or the screen."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and low <= value <= high else None


def write_private(path, text):
    """Write a small cache file by a fresh private name and a rename, so a link
    planted at `path` is replaced, never written through."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".")
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(tmp, path)
        return True
    except OSError:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return False


def read_active():
    """(id, since, previous id) as last seen live; empty when never seen."""
    try:
        parts = LAST_ACTIVE.read_text(encoding="utf-8").split()
    except (OSError, ValueError):
        parts = []
    current = parts[0] if parts and ACCOUNT_ID.fullmatch(parts[0]) else ""
    since = int(parts[1]) if len(parts) > 1 and parts[1].isascii() and parts[1].isdigit() else 0
    since = min(since, int(time.time()))   # a moment from the future would pin the view
    previous = parts[2] if len(parts) > 2 and ACCOUNT_ID.fullmatch(parts[2]) else ""
    return current, since, previous


def remember_active(status, now=None):
    """Notice a change of live account once and remember it with the moment it
    was seen. True when the live account changed."""
    current = active_id(status, accounts_of(status))
    if not current:
        return False
    previous, _, _ = read_active()
    if current == previous:
        return False
    line = switch_notice(previous, status)
    if not write_private(LAST_ACTIVE, f"{current} {int(now or time.time())} {previous}\n"):
        return False  # without a memory, a notice would repeat on every refresh
    if line:
        notify(line)
    return True


def clonk_running():
    """Whether the Clonk app is up, read from the process list: pgrep cannot see
    it from here, ps can."""
    try:
        names = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True,
                               text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any(n.endswith("/Clonk.app/Contents/MacOS/clonk") for n in names.splitlines())


def run_action(cli, action, payload=None, timeout=None):
    argv = [cli, "action", "run", action, "--json"]
    if payload is not None:
        argv += ["--input", json.dumps(payload)]
    # A status or usage ask is local and quick; only an account switch waits on
    # a person answering in Clonk's window.
    if timeout is None:
        timeout = 20 if action == "accounts.claude_activate" else 6
    done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise RuntimeError(f"{action} exited {done.returncode}")
    output = json.loads(done.stdout).get("output")
    return output if isinstance(output, dict) else {}


def usage_from_quotas(output):
    """Clonk's `usage.quotas` answer for Claude, in the shape the usage endpoint
    answers in ({"five_hour": {"utilization", "resets_at"}, "seven_day": ...}).
    None when Claude is not in it or not ok: the caller keeps its last reading."""
    return quotas_reading(output)[0]


def quotas_refused(output):
    """Clonk answered for Claude and the answer is an error (a rate limit, a
    signed-out login): asking again at once would only add to it."""
    providers = output.get("providers") if isinstance(output, dict) else None
    claude = next((p for p in providers or [] if isinstance(p, dict) and p.get("provider") == "claude"), None)
    return bool(claude) and claude.get("status") not in (None, "ok")


def quotas_reading(output):
    """(usage, when Clonk fetched it in epoch ms) from `usage.quotas`, or (None, 0)."""
    providers = output.get("providers") if isinstance(output, dict) else None
    claude = next((p for p in providers or [] if isinstance(p, dict) and p.get("provider") == "claude"), None)
    if not claude or claude.get("status") != "ok" or claude.get("stale"):
        return None, 0
    fetched = finite(claude.get("fetchedAt"), 0, 1e14) or 0
    usage = {}
    for window in claude.get("windows") or []:
        if not isinstance(window, dict) or finite(window.get("usedPct"), 0, 1000) is None:
            continue
        key = {"5h": "five_hour", "weekly": "seven_day"}.get(str(window.get("label", "")).lower())
        if not key:
            continue
        resets = finite(window.get("resetsAt"), 0, 1e14)
        usage[key] = {
            "utilization": float(window["usedPct"]),
            "resets_at": (datetime.datetime.fromtimestamp(resets / 1000, datetime.timezone.utc).isoformat()
                          if resets else None),
        }
    # Both windows or nothing: a missing week would read as 0% used, and a
    # spent week is what turns the burst into its blocked cross.
    return (usage, fetched) if {"five_hour", "seven_day"} <= usage.keys() else (None, 0)


# --- Usage per account -------------------------------------------------------

def reset_epoch(window):
    try:
        return int(datetime.datetime.fromisoformat(window.get("resets_at")).timestamp())
    except (TypeError, ValueError, OverflowError, OSError, AttributeError):
        return 0


def used_in(usage, key, now):
    """Percent used of a window, 0 once its reset has passed: a reading kept
    from before the reset is void for that window, not still spent."""
    window = usage.get(key) if isinstance(usage, dict) else None
    if not isinstance(window, dict):
        return 0.0
    reset = reset_epoch(window)
    if reset and reset <= now:
        return 0.0
    value = finite(window.get("utilization"), 0, 1000)
    return value if value is not None else 0.0


def burst_key(usage, now, stale=False):
    """What the burst draws: "loading", "blocked", or "<percent left> <colour>".
    A stale reading keeps its rays and goes grey; none at all is a dim, full,
    neutral burst, never another account's shape or colour."""
    if not usage:
        return f"100 {LOADING_GREY}"
    if used_in(usage, "seven_day", now) >= 100:
        return "blocked"
    left = round(max(0.0, min(100.0, 100.0 - used_in(usage, "five_hour", now))))
    return f"{left} {STALE_GREY if stale else (LOW if left <= 10 else CLAUDE_ORANGE)}"


def clock(epoch, now):
    """A reset time in local terms, the day only when it is not today."""
    if not epoch:
        return "unknown"
    moment = datetime.datetime.fromtimestamp(epoch + 30).astimezone()
    today = datetime.datetime.fromtimestamp(now).astimezone().date()
    return moment.strftime("%H:%M" if moment.date() == today else "%a %H:%M")


def usage_rows(usage, now, stale=False):
    """The card's Session and Week rows, as claude_usage.sh writes them."""
    out = []
    for item, name, key in (("claude.session", "Session", "five_hour"), ("claude.week", "Week", "seven_day")):
        if not usage:
            out.append((item, name, "updating", MUTED))
            continue
        colour = MUTED if stale else (CLAUDE_ORANGE if key == "five_hour" else TEXT)
        window = usage.get(key)
        reset = reset_epoch(window) if isinstance(window, dict) else 0
        if reset and reset <= now:
            reset = 0
        out.append((item, f"{name}  \u00b7  resets {clock(reset, now)}",
                    f"{round(used_in(usage, key, now))}% used", colour))
    return out


def view_for(usage, fetched, since, now):
    """"fresh", "stale" or "loading" for the live account's kept reading: fresh
    only when it was read after the account went live and is not too old."""
    if not usage:
        return "loading"
    return "fresh" if fetched >= since and now - fetched <= STALE_AFTER else "stale"


def judge(before, after, live, usage, fetched_ms, previous_usage, since, now):
    """"accept", "retry" or "reject" for one answer from Clonk.

    Rejected when the live account moved while asking: the answer could be
    either's. Retried when Clonk had nothing, when its reading was taken before
    this account went live (Clonk's cache, still the old login), or, within two
    minutes of a switch, when it is exactly what the account before last said."""
    if before != live or after != live:
        return "reject"
    if not usage:
        return "retry"
    if fetched_ms / 1000 < since + 1:
        return "retry"
    if previous_usage is not None and usage == previous_usage and now - since < 120:
        return "retry"
    return "accept"


def fetch_fresh(live, since, previous_usage, status_of, quotas, clock_now=time.time,
                sleep=time.sleep, delays=(0, 1, 2, 4)):
    """The live account's own fresh reading, (usage, fetched epoch) or None.

    `status_of()` answers the live id, `quotas(force)` Clonk's usage answer. The
    first ask takes Clonk's own minute-long cache; only a retry, for an answer
    from before the switch, makes Clonk go to the provider. An error from the
    provider (a rate limit) ends it: asking again at once would only add to it."""
    for attempt, delay in enumerate(delays):
        sleep(delay)
        try:
            before = status_of()
            answer = quotas(attempt > 0)
            after = status_of()
        except Exception:
            return None
        if quotas_refused(answer):
            return None
        usage, fetched_ms = quotas_reading(answer)
        verdict = judge(before, after, live, usage, fetched_ms, previous_usage, since, clock_now())
        if verdict == "accept":
            return usage, int(fetched_ms / 1000)
        if verdict == "reject":
            return None
    return None


def load_reading(account):
    """(usage, fetched epoch) kept for an account, or (None, 0)."""
    if not ACCOUNT_ID.fullmatch(account or ""):
        return None, 0
    path = USAGE_DIR / account
    try:
        if not path.is_file():   # never a pipe someone left there, which would hang the read
            return None, 0
        data = json.loads(path.read_text(encoding="utf-8"))
        usage, fetched = data.get("usage"), finite(data.get("fetched"), 0, 1e11)
        if not isinstance(usage, dict) or fetched is None:
            return None, 0
        return usage, int(min(fetched, time.time()))
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, OverflowError):
        return None, 0


def save_reading(account, usage, fetched):
    if not ACCOUNT_ID.fullmatch(account or ""):
        return
    write_private(USAGE_DIR / account, json.dumps({"usage": usage, "fetched": int(fetched)}))


def parse_account_dirs(text, home):
    """{email: config folder} from `email=/path` lines; `~/` is the home folder.
    Anything that is not a plain address and a plain absolute path is skipped,
    because the path goes into a file the shell sources."""
    dirs = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        email, _, path = (part.strip() for part in line.partition("="))
        if path.startswith("~/"):
            path = str(home) + path[1:]
        path = path.rstrip("/")
        if EMAIL.fullmatch(email) and PLAIN_PATH.fullmatch(path):
            dirs[email.lower()] = path
    return dirs


def default_dir(home):
    return str(pathlib.Path(home) / ".claude")


def signed_in_as(folder, home):
    """The address a Claude Code config folder is signed in with, from its
    .claude.json (the account's name and address only, never the credential).
    The default folder keeps that file in the home folder instead."""
    config = (pathlib.Path(home) / ".claude.json" if folder == default_dir(home)
              else pathlib.Path(folder) / ".claude.json")
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
        return str((data.get("oauthAccount") or {}).get("emailAddress") or "").lower()
    except (OSError, ValueError, AttributeError, RecursionError):
        return ""


def private_folder(folder):
    """Owned by this user and writable by nobody else: a folder whose settings
    and hooks a new terminal is about to run."""
    try:
        info = os.stat(folder)
    except OSError:
        return False
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def terminal_text(folder, home):
    """What new shells source: nothing for the default folder, else a `claude`
    function that runs Claude Code on `folder`."""
    head = "# Written by Kuro (sketchybar/plugins/claude_accounts.py): the Claude Code account of new terminals.\n"
    if folder == default_dir(home):
        return head
    # An `alias claude` would make zsh refuse the function, so it goes first,
    # on a line of its own.
    return (head + "unalias claude 2>/dev/null\n"
            + f"claude() {{ CLAUDE_CONFIG_DIR='{folder}' command claude \"$@\"; }}\n")


def terminal_dir(text, home):
    """The folder a terminal file points new shells at, read back from it."""
    found = re.search(r"CLAUDE_CONFIG_DIR='(/[A-Za-z0-9._/-]+)'", text or "")
    return found.group(1) if found else default_dir(home)


def terminal_plan(live_email, dirs, current, signed_in):
    """(folder to point new terminals at or None, the live account's folder is
    not signed in yet). Nothing moves without a mapped, signed-in folder."""
    want = dirs.get((live_email or "").lower())
    if not want:
        return None, False
    if signed_in(want) != live_email.lower():
        return None, True
    return (want if want != current else None), False


def sync_terminals(status, home=None):
    """Point new terminals at the live account's folder, and say which account
    they are on: (row label, colour, note) or None when not set up."""
    home = home or pathlib.Path.home()
    try:
        dirs = parse_account_dirs(ACCOUNT_DIRS.read_text(encoding="utf-8"), home)
    except (OSError, ValueError):
        return None
    if not dirs:
        return None
    try:
        current = terminal_dir(TERMINAL_FILE.read_text(encoding="utf-8"), home)
    except (OSError, ValueError):
        current = default_dir(home)
    accounts = accounts_of(status)
    live = next((a for a in accounts if a["id"] == active_id(status, accounts)), None)
    live_email = str(live.get("label") or "").lower() if live else ""
    want, blocked = terminal_plan(live_email, dirs, current,
                                  lambda f: signed_in_as(f, home) if private_folder(f) else "")
    if want:
        tmp = None
        try:
            KURO.mkdir(parents=True, exist_ok=True)
            # A fresh private name, never a path someone could have put a link at.
            handle, tmp = tempfile.mkstemp(dir=KURO, prefix=".claude-terminal.")
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(terminal_text(want, home))
            os.chmod(tmp, 0o644)
            os.replace(tmp, TERMINAL_FILE)
            current = want
        except OSError:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    emails = sorted(dirs)
    labels = dict(zip(emails, short_labels(emails)))
    on = next((e for e, f in dirs.items() if f == current), "")
    label = labels.get(on, "default")
    note = f"sign in {labels.get(live_email, '')}" if blocked else ""
    return label, (PINK if on and on == live_email else TEXT), note


def sketchybar(args):
    try:
        subprocess.run(["sketchybar", *args], timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def status_now(cli):
    if not clonk_running():
        return {}
    try:
        return run_action(cli, "accounts.claude_status")
    except Exception:
        return {}


def live_id(cli):
    status = status_now(cli)
    return active_id(status, accounts_of(status))


def usage_row_state(rows_):
    return {item: {"drawing": True, "icon": context, "label": value, "color": colour}
            for item, context, value, colour in rows_}


def clear(colour):
    """The same colour at no opacity, to fade text out or in without a jump."""
    return "0x00" + colour[4:] if colour.startswith("0x") and len(colour) == 10 else colour


def render_rows(new, previous):
    """(--set arguments now, tween groups) taking the card's rows from what they
    showed to `new`. Only what changed moves: new text crossfades (out, swap, in),
    a colour alone eases across (the pink marker moving rows), a row that comes
    in fades in. Nothing that did not change is touched, so an idle watch sends
    nothing at all and the card never redraws in front of you."""
    now_args, tweens = [], []
    for item, row in new.items():
        old = previous.get(item) or {}
        if not row.get("drawing"):
            if old.get("drawing", True):
                now_args += ["--set", item, "drawing=off"]
            continue
        click = row.get("click")
        if click is not None and click != old.get("click"):
            now_args += ["--set", item, f"click_script={click}"]
        colour = row["color"]
        dim = row.get("icon_color", MUTED)   # the context column, grey unless a row says otherwise
        button = row.get("button")
        if not old.get("drawing"):
            now_args += ["--set", item, "drawing=on", f"icon={row['icon']}", f"label={row['label']}",
                         f"icon.color={clear(dim)}", f"label.color={clear(colour)}"]
            if button:
                now_args += [f"label.background.color={button}", f"label.align={align_for(button)}"]
            tweens += [item, "icon.color", clear(dim), dim, "0", str(FADE_IN), "out",
                       item, "label.color", clear(colour), colour, "0", str(FADE_IN), "out"]
        else:
            # Each half crossfades only if it changed: the context of a row that
            # only went from "switch" to "active" stays still.
            if row["icon"] != old.get("icon"):
                tweens += [item, "icon.color", "-", clear(dim), "0", str(FADE_OUT), "out",
                           item, "icon", "=", row["icon"], str(FADE_OUT), "0", "linear",
                           item, "icon.color", clear(dim), dim, str(FADE_OUT), str(FADE_IN), "out"]
            if row["label"] != old.get("label"):
                tweens += [item, "label.color", "-", clear(old.get("color", colour)), "0", str(FADE_OUT), "out",
                           item, "label", "=", row["label"], str(FADE_OUT), "0", "linear",
                           *([item, "label.background.color", "=", button, str(FADE_OUT), "0", "linear",
                              item, "label.align", "=", align_for(button), str(FADE_OUT), "0", "linear"]
                             if button and button != old.get("button") else []),
                           item, "label.color", clear(colour), colour, str(FADE_OUT), str(FADE_IN), "out"]
            elif colour != old.get("color"):
                tweens += [item, "label.color", "-", colour, "0", str(RECOLOUR), "inout"]
    return now_args, tweens


def show_rows(new):
    """Put `new` up from what the card showed last, in one beat."""
    try:
        previous = json.loads(ROWS_DIGEST.read_text(encoding="utf-8"))
        previous = previous if isinstance(previous, dict) else {}
    except (OSError, ValueError, RecursionError):
        previous = {}
    now_args, tweens = render_rows(new, previous)
    if now_args:
        sketchybar(now_args)
    if tweens:
        try:
            done = subprocess.run([str(MOTION), "tween", *tweens], timeout=5, capture_output=True)
            ok = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if not ok:   # no motionwatch: the end values, without the motion
            final = []
            for item, row in new.items():
                if row.get("drawing"):
                    final += ["--set", item, f"icon={row['icon']}", f"label={row['label']}",
                              f"icon.color={MUTED}", f"label.color={row['color']}"]
                    if row.get("button"):
                        final += [f"label.background.color={row['button']}", f"label.align={align_for(row['button'])}"]
            sketchybar(final)
    merged = {**previous, **new}
    write_private(ROWS_DIGEST, json.dumps(merged))


def refresh(cli, plugin):
    """The watch: every WATCH_EVERY seconds. A new live account hands over to
    claude_usage.sh at once, which redraws the rows, the card and the burst
    together; otherwise only rows that changed are set."""
    status = status_now(cli)
    if remember_active(status):
        sketchybar(["--trigger", "claude_usage_now"])
        return
    show_rows(account_rows(cli, plugin, status))
    try:
        auto_switch(cli, status)
    except Exception:
        pass   # the switch is a convenience: it never takes the watch down


def out_until(usage, now):
    """When a spent account comes back (the later reset of a spent session or
    week), or 0 when it is not out."""
    spent = [reset_epoch(usage.get(key)) for key in ("five_hour", "seven_day")
             if isinstance(usage, dict) and isinstance(usage.get(key), dict) and used_in(usage, key, now) >= 100]
    return max(spent) if spent else 0


def clean_state(state, now):
    """Only the four known fields, times as sane numbers (0 when not), events as
    text: a corrupt or edited state file can neither crash the watch nor skip
    the wait or the cooldown."""
    state = state if isinstance(state, dict) else {}
    clean = {}
    for key in ("out_event", "asked_event"):
        if isinstance(state.get(key), str):
            clean[key] = state[key]
    for key in ("out_since", "asked_at"):
        value = finite(state.get(key), 0, 1e11)
        clean[key] = min(value, now) if value is not None else 0   # never from the future
    if "out_event" not in clean:
        clean.pop("out_since", None)
    return clean


def auto_switch_plan(status, readings, state, now):
    """(account to ask Clonk for or None, the state to keep, the notice).

    `readings` is {account id: (usage, fetched)}, Kuro's own. The live account
    must be out by a reading taken while it was live and not too old; Clonk gets
    AUTO_WAIT seconds to move first; one ask per limit event; AUTO_COOLDOWN
    between asks; the account asked for must have room by Clonk and by Kuro."""
    accounts = accounts_of(status)
    live = active_id(status, accounts)
    state = clean_state(state, now)
    usage, fetched = readings.get(live, (None, 0))
    if not live or not usage or now - fetched > STALE_AFTER:
        return None, state, ""
    until = out_until(usage, now)
    if not until:
        state.pop("out_event", None)
        state.pop("out_since", None)
        return None, state, ""
    event = f"{live}:{until}"
    if state.get("asked_event") == event:
        return None, state, ""          # asked once already: denied or ignored, not again
    if state.get("out_event") != event or "out_since" not in state:
        state.update(out_event=event, out_since=now)
    if now - state["out_since"] < AUTO_WAIT or now - state.get("asked_at", 0) < AUTO_COOLDOWN:
        return None, state, ""
    def has_room(account):
        if account.get("status") == "limitReached":
            return False
        other, _ = readings.get(account["id"], (None, 0))
        return not (other and out_until(other, now))
    target = next((a for a in accounts if a["id"] != live and has_room(a)), None)
    if not target:
        return None, state, ""          # both out: nothing to switch to
    labels = dict(zip([a["id"] for a in accounts], short_labels([str(a.get("label") or "") for a in accounts])))
    plain = lambda s: "".join(c for c in s if c.isprintable())
    notice = (f"Claude: {plain(labels[live])} is out until {clock(until, now)}, "
              f"confirm the switch to {plain(labels[target['id']])} in Clonk")
    state.update(asked_event=event, asked_at=now)
    return target["id"], state, notice


def auto_switch(cli, status):
    """The watch's half of CLAUDE_AUTO_SWITCH: decide, re-check, ask once."""
    if os.environ.get("CLAUDE_AUTO_SWITCH") != "1":
        return
    try:
        loaded = json.loads(AUTO_STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        loaded = {}
    readings = {a["id"]: load_reading(a["id"]) for a in accounts_of(status)}
    target, state, notice = auto_switch_plan(status, readings, loaded, time.time())
    if target and live_id(cli) != active_id(status, accounts_of(status)):
        return                          # Clonk moved in the meantime: nothing to ask
    # Runs under main()'s lock, so two ticks never decide at once.
    if state != loaded and not write_private(AUTO_STATE, json.dumps(state)):
        return                          # without a memory an ask could repeat
    if not target:
        return
    notify(notice)
    try:   # in the background: it waits on Gino's click in Clonk, the watch does not
        subprocess.Popen([cli, "action", "run", "accounts.claude_activate", "--json",
                          "--input", json.dumps({"accountId": target})],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


def usage_phase(cli, plugin, phase, now=None):
    """claude_usage.sh's half: `cached` puts up what is known for the live
    account (rows, card, burst) in one go, `fresh` asks Clonk for its own
    reading. Prints the burst's key, or NOCLONK, or nothing to leave it."""
    now = now or time.time()
    if not clonk_running():
        print("NOCLONK")
        return
    try:
        key = account_usage(cli, plugin, phase, now)
    except Exception:
        key = None   # a bug here keeps what is up; it never falls back to the other login
    if key:
        print(key)


def account_usage(cli, plugin, phase, now):
    """The burst's key, prefixed with the account it belongs to, or None to
    leave the burst as it is."""
    status = status_now(cli)
    live = active_id(status, accounts_of(status))
    if not live:
        return None
    remember_active(status, now)
    current, since, previous = read_active()
    if current != live:
        since, previous = int(now), ""
    usage, fetched = load_reading(live)
    if phase == "fresh":
        got = fetch_fresh(live, since, load_reading(previous)[0] if previous else None, lambda: live_id(cli),
                          lambda force: run_action(cli, "usage.quotas",
                                                   {"providers": ["claude"], **({"force": True} if force else {})}))
        if not got:
            # Nothing this account can be sure of. Its own last reading stays up
            # (grey), or the dim burst, until that is too old to mean anything.
            if (now - fetched if usage else now - since) > STALE_AFTER:
                return f"{live} error"
            return None
        usage, fetched = got
        save_reading(live, usage, fetched)
        now = time.time()
    view = view_for(usage, fetched, since, now)
    rows_ = usage_row_state(usage_rows(usage, now, stale=view != "fresh"))
    if phase == "cached":
        rows_ = {**account_rows(cli, plugin, status), **rows_}
    show_rows(rows_)   # the marker, Terminals and the numbers move in one beat
    return f"{live} {burst_key(usage, now, stale=view != 'fresh')}"


def account_rows(cli, plugin, status):
    """The account rows and the Terminals row: {item: what it shows}."""
    found, _ = rows(status)
    try:
        terminals = sync_terminals(status)
    except Exception:   # the terminals row must never take the account rows down with it
        terminals = None
    state = {}
    if terminals is None:
        state["claude.terms"] = {"drawing": False}
    else:
        label, colour, note = terminals
        context = "Terminals" + (f"  \u00b7  {note}" if note else "")
        state["claude.terms"] = {"drawing": True, "icon": context, "label": label, "color": colour}
    for n in range(1, ROWS + 1):
        row = next((r for r in found if r[0] == f"claude.acct{n}"), None)
        if row is None:
            state[f"claude.acct{n}"] = {"drawing": False}
            continue
        item, context, value, colour, target = row
        click = (f"CLAUDE_ACCOUNTS_CLI='{cli}' /usr/bin/python3 -I '{plugin}' switch '{target}'"
                 if target else "")
        state[item] = {"drawing": True, "icon": context, "label": value, "color": colour, "click": click,
                       "button": BUTTON if value == "switch" else NO_BUTTON}
    return state


def activate(cli, account_id):
    """Ask Clonk to make an account live; Clonk asks the person first. Whatever
    the answer, the watch that runs next reads back which account is live."""
    if not ACCOUNT_ID.fullmatch(account_id) or not clonk_running():
        return
    try:
        run_action(cli, "accounts.claude_activate", {"accountId": account_id})
    except Exception:
        pass  # refused in Clonk's window, or Clonk went away


def self_test():
    failures = 0

    def expect(ok, name):
        nonlocal failures
        if not ok:
            failures += 1
            print(f"claude_accounts: self-test failed: {name}", file=sys.stderr)

    expect(short_labels(["a@x.example.com", "a@x.example.nl"]) == [".com", ".nl"], "two endings")
    expect(short_labels(["a@x.com", "b@y.com"]) == ["a", "b"], "same ending, the part before the @")
    status = {"accounts": [
        {"id": "acc-1", "label": "me@work.example.com", "status": "active"},
        {"id": "acc-2", "label": "me@work.example.nl", "status": "standby"},
        {"id": "bad id; rm", "label": "x@y.z", "status": "standby"},
    ]}
    found, live = rows(status)
    expect(live == ".com", "the active account is the live one")
    expect(len(found) == 2, "an id that is not plain is dropped")
    expect(found[0] == ("claude.acct1", "Account .com", "active", PINK, ""), "active is pink, with no click")
    expect(found[1][2:] == ("switch", TEXT, "acc-2"), "a standby switches to its own id")
    limited, _ = rows({"accounts": [{"id": "acc-3", "label": "a@b.c", "status": "limitReached"}]})
    expect(limited[0][2] == "at limit", "a spent account says so")

    # Clonk's own failover, as the card and the notice tell it. Fake usage data:
    # one hour from now, as Clonk's epoch milliseconds.
    now = 1_800_000_000
    back = (now + 3600) * 1000
    hhmm = time.strftime("%H:%M", time.localtime(now + 3600))
    before = {"activeId": "acc-1", "accounts": [
        {"id": "acc-1", "label": "me@w.example.com", "status": "active"},
        {"id": "acc-2", "label": "me@w.example.nl", "status": "standby"}]}
    failed_over = {"activeId": "acc-2", "accounts": [
        {"id": "acc-1", "label": "me@w.example.com", "status": "limitReached", "quotaExhaustedUntil": back},
        {"id": "acc-2", "label": "me@w.example.nl", "status": "active"}]}
    both_spent = {"activeId": "acc-2", "accounts": [
        {"id": "acc-1", "label": "me@w.example.com", "status": "limitReached", "quotaExhaustedUntil": back},
        {"id": "acc-2", "label": "me@w.example.nl", "status": "limitReached", "quotaExhaustedUntil": back}]}
    expect(switch_notice("", before, now) == "", "no notice on the first look, or after a reload")
    expect(switch_notice("acc-1", before, now) == "", "no notice while nothing changed")
    expect(switch_notice("acc-1", failed_over, now)
           == f"Claude switched to .nl: .com is out until {hhmm}", "a failover says why")
    expect(switch_notice("acc-2", before, now) == "Claude switched to .com", "a hand switch says only where")
    expect(switch_notice("acc-9", failed_over, now) == "", "an account that is gone is not a switch")
    found, live = rows(failed_over, now)
    expect(live == ".nl" and found[1][2:4] == ("active", PINK), "the account Clonk moved to is pink")
    expect(found[0][2:4] == (f"limit · {hhmm}", MUTED), "the spent one says when it is back")
    found, live = rows(both_spent, now)
    expect(live == ".nl" and found[1][2:4] == (f"limit · {hhmm}", PINK)
           and found[0][2] == f"limit · {hhmm}", "both spent: it stays put and both say so")
    expect(switch_notice("acc-2", both_spent, now) == "", "both spent is not a switch")
    expect(back_at(back, now + 7200) == "" and back_at("soon", now) == "", "a time past or unreadable is left out")

    # The live account's usage, from Clonk's usage.quotas (fake data).
    quotas = {"providers": [
        {"provider": "codex", "status": "ok", "windows": [{"label": "5h", "usedPct": 99}]},
        {"provider": "claude", "status": "ok", "windows": [
            {"label": "5h", "usedPct": 30.0, "resetsAt": 1796059200287},
            {"label": "Weekly", "usedPct": 5, "resetsAt": None}]}]}
    usage = usage_from_quotas(quotas)
    expect(usage and usage["five_hour"]["utilization"] == 30.0 and usage["seven_day"]["utilization"] == 5.0,
           "Claude's windows, not another provider's")
    expect(datetime.datetime.fromisoformat(usage["five_hour"]["resets_at"]).timestamp() == 1796059200.287,
           "the reset comes through as the endpoint's ISO time")
    expect(usage["seven_day"]["resets_at"] is None, "an unknown reset stays unknown")
    expect(usage_from_quotas({"providers": [{"provider": "claude", "status": "error", "windows": []}]}) is None
           and usage_from_quotas({"providers": [{"provider": "claude", "status": "ok", "stale": True,
                                                 "windows": [{"label": "5h", "usedPct": 1}]}]}) is None
           and usage_from_quotas({}) is None and usage_from_quotas([]) is None,
           "an error, a stale reading or nothing at all is no reading")
    expect(usage_from_quotas({"providers": [{"provider": "claude", "status": "ok",
                                             "windows": [{"label": "5h", "usedPct": 1}]}]}) is None,
           "a session without its week is no reading")

    # Switching: never one account's numbers while the other is live (fake data).
    t0 = 1_800_000_000
    iso = lambda s: datetime.datetime.fromtimestamp(s, datetime.timezone.utc).isoformat()
    def quota(session, week, fetched_s):
        return {"providers": [{"provider": "claude", "status": "ok", "fetchedAt": fetched_s * 1000, "windows": [
            {"label": "5h", "usedPct": session, "resetsAt": (t0 + 9000) * 1000},
            {"label": "Weekly", "usedPct": week, "resetsAt": (t0 + 400000) * 1000}]}]}
    a_usage = quotas_reading(quota(100, 42, t0 - 50))[0]          # A: session spent
    b_usage = quotas_reading(quota(30, 5, t0 - 900))[0]           # B: last seen 15 minutes ago
    expect(burst_key(a_usage, t0) == f"0 {LOW}" and burst_key(b_usage, t0) == f"70 {CLAUDE_ORANGE}",
           "a reading draws its own account's rays")

    # A -> B with nothing kept for B: a dim neutral burst, not A's empty orange one.
    expect(view_for(None, 0, t0, t0 + 1) == "loading" and burst_key(None, t0) == f"100 {LOADING_GREY}",
           "A to B, B unknown: loading, never A's numbers")
    expect(all(r[2] == "updating" and r[3] == MUTED for r in usage_rows(None, t0)), "and the card says updating")

    # B -> A with A kept: A's own reading at once, grey, then fresh.
    expect(view_for(a_usage, t0 - 50, t0, t0 + 1) == "stale"
           and burst_key(a_usage, t0, stale=True) == f"0 {STALE_GREY}", "B to A: A's last reading at once, grey")
    clock_ = iter(range(t0 + 1, t0 + 100))
    live_seq = iter(["acc-a"] * 2)
    got = fetch_fresh("acc-a", t0, b_usage, lambda: next(live_seq),
                      lambda force: quota(96, 42, t0 + 1), clock_now=lambda: next(clock_), sleep=lambda s: None)
    expect(got and got[0]["five_hour"]["utilization"] == 96.0
           and view_for(got[0], got[1], t0, t0 + 2) == "fresh", "then A's fresh reading, in A's colour")

    # Clonk not ready right after the switch: retried, then accepted.
    answers = iter([quota(30, 5, t0 - 900), {"providers": []}, quota(12, 3, t0 + 5)])
    clock_ = iter(range(t0 + 1, t0 + 100))
    slept = []
    got = fetch_fresh("acc-b", t0, a_usage, lambda: "acc-b", lambda force: next(answers),
                      clock_now=lambda: next(clock_), sleep=slept.append)
    expect(got and got[0]["five_hour"]["utilization"] == 12.0 and slept[:3] == [0, 1, 2],
           "an old or empty answer is asked again, a bit later each time")
    expect(judge("acc-b", "acc-b", "acc-b", a_usage, (t0 + 3) * 1000, a_usage, t0, t0 + 3) == "retry",
           "right after a switch, the old account's exact numbers are Clonk still reading the old login")
    expect(judge("acc-b", "acc-b", "acc-b", b_usage, (t0 - 4) * 1000, None, t0, t0 + 1) == "retry",
           "a reading taken before the switch, even a few seconds before, is not the new account's")
    expect(judge("acc-b", "acc-b", "acc-b", b_usage, (t0 + 600) * 1000, None, t0, t0 + 640) == "accept",
           "long after a switch, Clonk's own cached minute is fine")
    expect(fetch_fresh("acc-b", t0, None, lambda: "acc-b", lambda force: {"providers": []},
                       clock_now=lambda: t0 + 1, sleep=lambda s: None) is None,
           "nothing after the retries: no reading, the grey or dim burst stays")

    # An error mid-switch: the live account moved while asking, the answer is nobody's.
    live_seq = iter(["acc-a", "acc-b"])
    expect(fetch_fresh("acc-a", t0, None, lambda: next(live_seq), lambda force: quota(50, 5, t0 + 2),
                       clock_now=lambda: t0 + 2, sleep=lambda s: None) is None,
           "a switch during the ask throws the answer away")
    expect(judge("acc-a", "acc-a", "acc-b", b_usage, t0 * 1000, None, t0, t0) == "reject",
           "an answer while another account is live is rejected")

    # Clonk's own failover: A spent, B live. The same path as a hand switch.
    failover = {"activeId": "acc-b", "accounts": [
        {"id": "acc-a", "label": "me@w.example.com", "status": "limitReached", "quotaExhaustedUntil": (t0 + 3600) * 1000},
        {"id": "acc-b", "label": "me@w.example.nl", "status": "active"}]}
    expect(active_id(failover, accounts_of(failover)) == "acc-b"
           and switch_notice("acc-a", failover, t0).startswith("Claude switched to .nl: .com is out until "),
           "auto-switch: B is live and the notice says why")
    expect(view_for(b_usage, t0 - 900, t0, t0 + 1) == "stale", "and B's 15-minute-old reading shows grey until fresh")

    # Only retries go to the provider, and a provider error ends the asking.
    forced = []
    answers = iter([quota(30, 5, t0 - 900), quota(12, 3, t0 + 5)])
    fetch_fresh("acc-b", t0, None, lambda: "acc-b", lambda force: forced.append(force) or next(answers),
                clock_now=lambda: t0 + 5, sleep=lambda s: None)
    expect(forced == [False, True], "the first ask takes Clonk's cache, a retry forces")
    calls = []
    refused = {"providers": [{"provider": "claude", "status": "error", "error": "429", "windows": []}]}
    expect(fetch_fresh("acc-b", t0, None, lambda: "acc-b", lambda force: calls.append(force) or refused,
                       clock_now=lambda: t0 + 5, sleep=lambda s: None) is None and calls == [False],
           "a rate limit is not asked again at once")
    def boom(force):
        raise RuntimeError("clonk gone")
    expect(fetch_fresh("acc-b", t0, None, lambda: "acc-b", boom, clock_now=lambda: t0, sleep=lambda s: None) is None,
           "Clonk failing mid-ask is no reading, not a crash")

    # Odd or tampered numbers never reach the screen.
    nan = {"providers": [{"provider": "claude", "status": "ok", "fetchedAt": float("inf"), "windows": [
        {"label": "5h", "usedPct": float("nan"), "resetsAt": 1e20}, {"label": "Weekly", "usedPct": 5}]}]}
    expect(quotas_reading(nan) == (None, 0), "NaN, infinity or an absurd time is no reading")
    expect(burst_key({"five_hour": "x", "seven_day": None}, t0) == f"100 {CLAUDE_ORANGE}"
           and usage_rows({"five_hour": "x"}, t0)[0][2] == "0% used", "a garbled kept reading does not crash")

    # The card: only what changed moves, in one beat, and an idle tick sends nothing.
    shown = {"claude.acct1": {"drawing": True, "icon": "Account .com", "label": "active", "color": PINK, "click": ""},
             "claude.acct2": {"drawing": True, "icon": "Account .nl", "label": "switch", "color": TEXT, "click": "x"},
             "claude.session": {"drawing": True, "icon": "Session", "label": "30% used", "color": CLAUDE_ORANGE}}
    expect(render_rows(shown, shown) == ([], []), "nothing changed: nothing sent")
    moved = {"claude.acct1": {**shown["claude.acct1"], "label": "switch", "color": TEXT, "click": "y"},
             "claude.acct2": {**shown["claude.acct2"], "label": "active", "color": PINK, "click": ""},
             "claude.session": {**shown["claude.session"], "label": "9% used"}}
    now_args, tweens = render_rows(moved, shown)
    groups = [tweens[i:i + 7] for i in range(0, len(tweens), 7)]
    expect(len(tweens) % 7 == 0 and all(g[6] in ("out", "inout", "linear") for g in groups),
           "every tween is a whole group, eased without overshoot")
    expect(["claude.acct2", "label", "=", "active", str(FADE_OUT), "0", "linear"] in groups
           and ["claude.acct2", "label.color", clear(PINK), PINK, str(FADE_OUT), str(FADE_IN), "out"] in groups,
           "the pink marker fades out of one row and into the other")
    expect(["claude.session", "label", "=", "9% used", str(FADE_OUT), "0", "linear"] in groups,
           "the number crossfades to its new value")
    expect(not any(g[0] == "claude.acct2" and g[1].startswith("icon") for g in groups),
           "a row's unchanged context does not blink")
    expect(now_args == ["--set", "claude.acct1", "click_script=y", "--set", "claude.acct2", "click_script="],
           "only the clicks are set at once; everything seen moves")
    recolour = render_rows({"claude.session": {**shown["claude.session"], "color": MUTED}}, shown)
    expect(recolour == ([], ["claude.session", "label.color", "-", MUTED, "0", str(RECOLOUR), "inout"]),
           "a colour alone eases across")
    hidden = render_rows({"claude.acct2": {"drawing": False}}, shown)
    expect(hidden == (["--set", "claude.acct2", "drawing=off"], []), "a row that goes away just goes")
    fresh_in = render_rows({"claude.terms": {"drawing": True, "icon": "Terminals", "label": ".nl", "color": PINK}}, {})
    expect(fresh_in[0][:3] == ["--set", "claude.terms", "drawing=on"] and fresh_in[1][-3:] == ["0", str(FADE_IN), "out"]
           and fresh_in[0][-1] == f"label.color={clear(PINK)}", "a new row fades in from clear, not from black")
    standby = {"drawing": True, "icon": "Account .nl", "label": "switch", "color": TEXT, "click": "x", "button": BUTTON}
    went_live = render_rows({"claude.acct1": {**standby, "label": "active", "color": PINK, "click": "",
                                              "button": NO_BUTTON}}, {"claude.acct1": standby})[1]
    expect("label.align" in went_live and "right" in went_live and NO_BUTTON in went_live,
           "the switch capsule goes with its text, and the live row's value lines up right")
    expect(f"label.background.color={BUTTON}" in render_rows({"claude.acct1": standby}, {})[0],
           "a standby row comes in as a button")
    spent = account_rows("cli", "plugin", {"accounts": [
        {"id": "acc-1", "label": "me@work.example.com", "status": "active"},
        {"id": "acc-2", "label": "me@work.example.nl", "status": "limitReached"}]})
    expect(spent.get("claude.acct2", {}).get("button") == NO_BUTTON and spent.get("claude.acct1", {}).get("button") == NO_BUTTON,
           "neither the live row nor a spent standby draws a capsule")

    # Auto-switch is Clonk's: Kuro only sees it, says it once, and never switches itself.
    import inspect
    expect("claude_activate" not in inspect.getsource(account_usage)
           and 'os.environ.get("CLAUDE_AUTO_SWITCH") != "1"' in inspect.getsource(auto_switch),
           "the usage path never asks Clonk to switch, the watch only with CLAUDE_AUTO_SWITCH=1")
    both_out = {"activeId": "acc-b", "accounts": [
        {"id": "acc-a", "label": "me@w.example.com", "status": "limitReached", "quotaExhaustedUntil": back},
        {"id": "acc-b", "label": "me@w.example.nl", "status": "limitReached", "quotaExhaustedUntil": back}]}
    expect(switch_notice("acc-b", both_out, now) == "", "both out and nothing moved: no notice")

    # Kuro's own auto-switch (CLAUDE_AUTO_SWITCH), for when terminals run out.
    live_a = {"activeId": "acc-a", "accounts": [
        {"id": "acc-a", "label": "me@w.example.com", "status": "active"},
        {"id": "acc-b", "label": "me@w.example.nl", "status": "standby"}]}
    out_a = quotas_reading(quota(100, 40, t0 - 5))[0]
    room_b = quotas_reading(quota(20, 10, t0 - 300))[0]
    reads = {"acc-a": (out_a, t0 - 5), "acc-b": (room_b, t0 - 300)}
    target, st, note = auto_switch_plan(live_a, reads, {}, t0)
    expect(target is None and st["out_since"] == t0, "out: Clonk gets its 30 s first")
    target, st, note = auto_switch_plan(live_a, reads, st, t0 + AUTO_WAIT)
    expect(target == "acc-b" and note.startswith("Claude: .com is out until ")
           and note.endswith(", confirm the switch to .nl in Clonk"), "still out after 30 s: one ask, with the notice")
    again, st2, _ = auto_switch_plan(live_a, reads, st, t0 + AUTO_WAIT + 60)
    expect(again is None, "denied or ignored: the same limit is not asked again")
    later_event = {"acc-a": (quotas_reading(quota(100, 100, t0 + 100))[0], t0 + 100), "acc-b": (room_b, t0 - 300)}
    again, st3, _ = auto_switch_plan(live_a, later_event, st2, t0 + AUTO_WAIT + 200)
    again, st3, _ = auto_switch_plan(live_a, later_event, st3, t0 + AUTO_WAIT + 200 + AUTO_WAIT)
    expect(again is None, "a new limit event inside the cooldown waits")
    again, _, _ = auto_switch_plan(live_a, later_event, st3, t0 + AUTO_COOLDOWN + 400)
    expect(again == "acc-b", "after the cooldown a new limit event asks once more")
    moved = {"activeId": "acc-b", "accounts": [
        {"id": "acc-a", "label": "me@w.example.com", "status": "limitReached"},
        {"id": "acc-b", "label": "me@w.example.nl", "status": "active"}]}
    expect(auto_switch_plan(moved, reads, {}, t0 + 100)[0] is None,
           "Clonk already switched: the new live account has room, nothing to ask")
    both = {"acc-a": (out_a, t0 - 5), "acc-b": (quotas_reading(quota(100, 10, t0 - 60))[0], t0 - 60)}
    _, st4, _ = auto_switch_plan(live_a, both, {}, t0)
    expect(auto_switch_plan(live_a, both, st4, t0 + AUTO_WAIT + 5)[0] is None, "both out: nothing")
    limited_b = {"activeId": "acc-a", "accounts": [
        {"id": "acc-a", "label": "me@w.example.com", "status": "active"},
        {"id": "acc-b", "label": "me@w.example.nl", "status": "limitReached"}]}
    _, st5, _ = auto_switch_plan(limited_b, reads, {}, t0)
    expect(auto_switch_plan(limited_b, reads, st5, t0 + AUTO_WAIT)[0] is None, "Clonk says the other is spent: nothing")
    expect(auto_switch_plan(live_a, {"acc-a": (out_a, t0 - STALE_AFTER - 10)}, {}, t0)[0] is None,
           "an old reading never triggers a switch")
    expect(auto_switch_plan(live_a, {"acc-a": (room_b, t0)}, {"out_event": "x", "out_since": 1}, t0)[1]
           .get("out_event") is None, "back with room: the limit event is forgotten")
    for junk in ({"asked_at": "soon"}, {"out_event": "acc-a:9999999999", "out_since": None},
                 {"asked_at": float("nan"), "out_since": float("-inf")}, {"asked_at": 1e400}, [], "x"):
        target, st6, _ = auto_switch_plan(live_a, reads, junk, t0)
        expect(target is None and st6.get("out_since") == t0, f"a corrupt state waits its 30 s again: {junk!r}")

    # A reset that passed voids its window instead of keeping it spent.
    expect(burst_key(a_usage, t0 + 9001) == f"100 {CLAUDE_ORANGE}", "a passed session reset reads full")

    # New terminals: a folder per account, pointed at only once signed in as it.
    home = pathlib.Path("/Users/me")
    dirs = parse_account_dirs("# mine\nMe@W.example.com = ~/.claude-com/\nme@w.example.nl=/Users/me/.claude\n"
                              "x@y.z=/tmp/a b\nbad=/tmp/x\ny@y.z=/tmp/x';rm\n", home)
    expect(dirs == {"me@w.example.com": "/Users/me/.claude-com", "me@w.example.nl": "/Users/me/.claude"},
           "account folders: plain addresses and plain paths only, ~/ expanded")
    signed = {"/Users/me/.claude-com": "me@w.example.com", "/Users/me/.claude": "me@w.example.nl"}
    expect(terminal_plan("me@w.example.com", dirs, "/Users/me/.claude", signed.get)
           == ("/Users/me/.claude-com", False), "a switch to .com points new terminals at its folder")
    expect(terminal_plan("me@w.example.com", dirs, "/Users/me/.claude-com", signed.get) == (None, False),
           "already there: nothing written")
    expect(terminal_plan("me@w.example.com", dirs, "/Users/me/.claude", {}.get) == (None, True),
           "a folder not signed in yet is never pointed at, and says so")
    expect(terminal_plan("me@w.example.com", dirs, "/Users/me/.claude",
                         {"/Users/me/.claude-com": "me@w.example.nl"}.get) == (None, True),
           "a folder signed in as the other account counts as not signed in")
    expect(terminal_plan("other@x.example.org", dirs, "/Users/me/.claude", signed.get) == (None, False),
           "an account without a folder leaves terminals alone")
    text = terminal_text("/Users/me/.claude-com", home)
    expect("claude() { CLAUDE_CONFIG_DIR='/Users/me/.claude-com' command claude \"$@\"; }" in text
           and "export" not in text, "a shell function, never an exported variable")
    expect("\nunalias claude 2>/dev/null\nclaude() {" in text, "an alias is cleared first, on its own line")
    expect(terminal_dir(text, home) == "/Users/me/.claude-com", "read back from the file it wrote")
    expect(terminal_text("/Users/me/.claude", home).count("\n") == 1
           and terminal_dir(terminal_text("/Users/me/.claude", home), home) == "/Users/me/.claude",
           "the default folder writes no function")
    expect(terminal_dir("", home) == "/Users/me/.claude", "no file is the default folder")
    expect(rows({}) == ([], ""), "no answer, no rows and no label")
    expect(PLAIN_PATH.fullmatch("/Users/me/.clonk/bin/clonk") and not PLAIN_PATH.fullmatch("/tmp/x'; rm -rf ~")
           and not PLAIN_PATH.fullmatch("relative/clonk") and not PLAIN_PATH.fullmatch("/a/b\n"),
           "only a plain absolute CLI path is baked in")
    expect(not ACCOUNT_ID.fullmatch("acc-1\n"), "a trailing newline is not a plain id")
    expect(short_labels(["someone.long@x.com", "b@y.com"]) == ["someone.long", "b"], "never a whole address")
    expect(rows({"accounts": "nope"}) == ([], "") and rows([]) == ([], "")
           and rows({"accounts": [{"id": "a", "label": None, "status": "active"}]})[1] == "",
           "odd shapes give no rows instead of a crash")
    return failures


def main(argv):
    if argv[1:] == ["--self-test"]:
        return 1 if self_test() else 0
    cli = os.environ.get("CLAUDE_ACCOUNTS_CLI", "")
    plugin = str(pathlib.Path(__file__).resolve())
    if not PLAIN_PATH.fullmatch(cli) or not PLAIN_PATH.fullmatch(plugin) or not os.access(cli, os.X_OK):
        return 0
    if len(argv) == 3 and argv[1] == "switch":
        # The switch itself waits on a person in Clonk's window, so it holds no
        # lock; the watch that follows does.
        activate(cli, argv[2])
        argv = argv[:1] + ["refresh"]
    # One run at a time, so an older answer never lands over a newer. The watch
    # leaves it to a run under way; the usage phases wait at most three seconds
    # and then leave the burst as it is.
    try:
        LOCK.parent.mkdir(parents=True, exist_ok=True)
        lock = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError:
        return 0
    deadline = time.time() + (0 if argv[1:] == ["refresh"] else 3)
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.time() >= deadline:
                return 0
            time.sleep(0.2)
    if argv[1:] == ["refresh"]:
        refresh(cli, plugin)
        return 0
    if len(argv) == 3 and argv[1] == "usage" and argv[2] in ("cached", "fresh"):
        usage_phase(cli, plugin, argv[2])
        return 0
    print("usage: claude_accounts.py refresh | switch <id> | usage cached|fresh | --self-test",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
