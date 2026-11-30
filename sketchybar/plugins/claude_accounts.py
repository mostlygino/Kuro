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
"""

import datetime
import fcntl
import json
import os
import pathlib
import re
import subprocess
import sys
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
    args = []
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
