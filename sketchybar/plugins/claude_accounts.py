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
read the live account's usage from Clonk too (`usage.quotas`, live_usage below),
so the pink row and the numbers above it are always the same account. Without
Clonk, claude_usage.sh reads Claude Code's own login, as it always has.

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
ROWS = 3                 # claude.acct1..3, made by sketchybarrc
ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
# The CLI's path is baked into each row's click_script (a click script does not
# inherit local.sh), so only a plain absolute path without quotes or spaces.
PLAIN_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
CACHE = pathlib.Path.home() / ".cache" / "sketchybar"
LOCK = CACHE / "claude-accounts.lock"
LAST_ACTIVE = CACHE / "claude-accounts-active"   # an account id, nothing else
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
    line = f"Claude now runs on {labels[current]}"
    if old.get("status") == "limitReached":
        when = back_at(old.get("quotaExhaustedUntil"), now)
        line += f": {labels[previous_id]} reached its limit" + (f", back {when}" if when else "")
    return line


def notify(line):
    """A macOS notification, the text passed as an argument and never as script."""
    try:
        subprocess.run(["/usr/bin/osascript", "-e", "on run argv",
                        "-e", 'display notification (item 1 of argv) with title "Kuro"',
                        "-e", "end run", line], timeout=5, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


def remember_active(status):
    """Notice a change of live account once, then remember the new one (its id only)."""
    current = active_id(status, accounts_of(status))
    if not current:
        return
    try:
        previous = LAST_ACTIVE.read_text(encoding="utf-8").strip()
    except OSError:
        previous = ""
    if current == previous:
        return
    line = switch_notice(previous, status)
    try:
        LAST_ACTIVE.parent.mkdir(parents=True, exist_ok=True)
        LAST_ACTIVE.write_text(current + "\n", encoding="utf-8")
    except OSError:
        return  # without a memory, a notice would repeat on every refresh
    if line:
        notify(line)


def clonk_running():
    """Whether the Clonk app is up, read from the process list: pgrep cannot see
    it from here, ps can."""
    try:
        names = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True,
                               text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any(n.endswith("/Clonk.app/Contents/MacOS/clonk") for n in names.splitlines())


def run_action(cli, action, payload=None):
    argv = [cli, "action", "run", action, "--json"]
    if payload is not None:
        argv += ["--input", json.dumps(payload)]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=20,
                          stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise RuntimeError(f"{action} exited {done.returncode}")
    output = json.loads(done.stdout).get("output")
    return output if isinstance(output, dict) else {}


def usage_from_quotas(output):
    """Clonk's `usage.quotas` answer for Claude, in the shape the usage endpoint
    answers in ({"five_hour": {"utilization", "resets_at"}, "seven_day": ...}),
    so claude_usage.sh draws the live account's usage the way it draws its own.
    None when Claude is not in it or not ok: the caller keeps its last reading."""
    providers = output.get("providers") if isinstance(output, dict) else None
    claude = next((p for p in providers or [] if isinstance(p, dict) and p.get("provider") == "claude"), None)
    if not claude or claude.get("status") != "ok" or claude.get("stale"):
        return None
    usage = {}
    for window in claude.get("windows") or []:
        if not isinstance(window, dict) or not isinstance(window.get("usedPct"), (int, float)):
            continue
        key = {"5h": "five_hour", "weekly": "seven_day"}.get(str(window.get("label", "")).lower())
        if not key:
            continue
        resets = window.get("resetsAt")
        usage[key] = {
            "utilization": float(window["usedPct"]),
            "resets_at": (datetime.datetime.fromtimestamp(resets / 1000, datetime.timezone.utc).isoformat()
                          if isinstance(resets, (int, float)) else None),
        }
    # Both windows or nothing: a missing week would read as 0% used, and a
    # spent week is what turns the burst into its blocked cross.
    return usage if {"five_hour", "seven_day"} <= usage.keys() else None


def live_usage(cli):
    """The live account's usage, from Clonk, or None to fall back."""
    if not PLAIN_PATH.fullmatch(cli or "") or not os.access(cli, os.X_OK) or not clonk_running():
        return None
    try:
        return usage_from_quotas(run_action(cli, "usage.quotas", {"providers": ["claude"]}))
    except Exception:   # an odd answer (an absurd reset time included) is no reading
        return None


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


def refresh(cli, plugin):
    status = {}
    if clonk_running():
        try:
            status = run_action(cli, "accounts.claude_status")
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError):
            status = {}
    found, _ = rows(status)
    remember_active(status)
    try:
        terminals = sync_terminals(status)
    except Exception:   # the terminals row must never take the account rows down with it
        terminals = None
    args = []
    if terminals is None:
        args += ["--set", "claude.terms", "drawing=off"]
    else:
        label, colour, note = terminals
        context = "Terminals" + (f"  \u00b7  {note}" if note else "")
        args += ["--set", "claude.terms", "drawing=on", f"icon={context}", f"label={label}",
                 f"label.color={colour}"]
    for n in range(1, ROWS + 1):
        row = next((r for r in found if r[0] == f"claude.acct{n}"), None)
        if row is None:
            args += ["--set", f"claude.acct{n}", "drawing=off"]
            continue
        item, context, value, colour, target = row
        click = (f"CLAUDE_ACCOUNTS_CLI='{cli}' /usr/bin/python3 -I '{plugin}' switch '{target}'"
                 if target else "")
        args += ["--set", item, "drawing=on", f"icon={context}", f"label={value}",
                 f"label.color={colour}", f"click_script={click}"]
    sketchybar(args)


def switch(cli, plugin, account_id):
    if not ACCOUNT_ID.fullmatch(account_id) or not clonk_running():
        return 1
    try:
        run_action(cli, "accounts.claude_activate", {"accountId": account_id})
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError):
        pass  # refused in Clonk's window, or Clonk went away: the rows say which is live
    refresh(cli, plugin)
    return 0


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
           == f"Claude now runs on .nl: .com reached its limit, back {hhmm}", "a failover says why")
    expect(switch_notice("acc-2", before, now) == "Claude now runs on .com", "a hand switch says only where")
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
    # One run at a time: a refresh finding another under way leaves it to that
    # one, a switch waits for it, so an older answer never lands over a newer.
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if argv[1:] == ["refresh"] else 0))
    except BlockingIOError:
        return 0
    if argv[1:] == ["refresh"]:
        refresh(cli, plugin)
        return 0
    if len(argv) == 3 and argv[1] == "switch":
        return switch(cli, plugin, argv[2])
    print("usage: claude_accounts.py refresh | switch <id> | --self-test", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
