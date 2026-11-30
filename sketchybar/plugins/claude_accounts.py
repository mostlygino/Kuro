"""Which Claude account is live, and a switch between them, in the Claude card.

    claude_accounts.py refresh       the card's account rows, the live one on the bar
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

The bar never starts Clonk. Its CLI opens the app when it cannot find it, so the
CLI is only called while Clonk is already running; otherwise the rows and the
label are taken away until it is back.

The burst itself still reads Claude Code's own login (claude_usage.sh), which is
not necessarily the account Clonk runs on, so the row of that account says it is
the one the usage above is about.
"""

import fcntl
import json
import os
import pathlib
import re
import subprocess
import sys

PINK = "0xffff6ac1"      # Kuro's pink: the Wi-Fi badge's second colour
TEXT = "0xfff5f5f7"
MUTED = "0xff8e8e93"
ROWS = 3                 # claude.acct1..3, made by sketchybarrc
ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
# The CLI's path is baked into each row's click_script (a click script does not
# inherit local.sh), so only a plain absolute path without quotes or spaces.
PLAIN_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
LOCK = pathlib.Path.home() / ".cache" / "sketchybar" / "claude-accounts.lock"


def short_labels(emails):
    """`.com` and `.nl` for two addresses that differ there; when that would
    not tell them apart, the part before the @, cut to twelve characters, so a
    whole address never sits on the bar."""
    def tail(email):
        domain = email.rpartition("@")[2]
        return "." + domain.rpartition(".")[2] if "." in domain else email
    tails = [tail(e) for e in emails]
    return tails if len(set(tails)) == len(tails) else [e.partition("@")[0][:12] for e in emails]


def rows(status, usage_email=""):
    """(row item, context, value, colour, click) per account, and the live label.

    The active account is pink, on the bar and in the card, and has no click:
    activating it again would clear its usage-limit cooldown for nothing."""
    listed = status.get("accounts") if isinstance(status, dict) else None
    accounts = [a for a in listed if isinstance(a, dict)
                and ACCOUNT_ID.fullmatch(str(a.get("id", "")))][:ROWS] if isinstance(listed, list) else []
    labels = short_labels([str(a.get("label") or "") for a in accounts])
    out, live = [], ""
    for n, (account, label) in enumerate(zip(accounts, labels), start=1):
        state = account.get("status")
        context = f"Account {label}"
        if usage_email and str(account.get("label") or "").lower() == usage_email.lower():
            context += "  ·  usage above"
        if state == "active":
            out.append((f"claude.acct{n}", context, "active", PINK, ""))
            live = label
        elif state == "limitReached":
            out.append((f"claude.acct{n}", context, "at limit", MUTED, account["id"]))
        else:
            out.append((f"claude.acct{n}", context, "switch", TEXT, account["id"]))
    return out, live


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


def claude_code_email():
    """The address Claude Code itself is signed in with: the usage the burst shows."""
    try:
        data = json.loads((pathlib.Path.home() / ".claude.json").read_text(encoding="utf-8"))
        return str((data.get("oauthAccount") or {}).get("emailAddress") or "")
    except (OSError, ValueError):
        return ""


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
    found, live = rows(status, claude_code_email())
    args = ["--set", "claude_acct", f"drawing={'on' if live else 'off'}", f"label={live}"]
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
    found, live = rows(status, "ME@work.example.nl")
    expect(live == ".com", "the active account is on the bar")
    expect(len(found) == 2, "an id that is not plain is dropped")
    expect(found[0] == ("claude.acct1", "Account .com", "active", PINK, ""), "active is pink, with no click")
    expect(found[1][2:] == ("switch", TEXT, "acc-2"), "a standby switches to its own id")
    expect(found[1][1].endswith("usage above"), "the row of Claude Code's own login says the usage is its")
    limited, _ = rows({"accounts": [{"id": "acc-3", "label": "a@b.c", "status": "limitReached"}]})
    expect(limited[0][2] == "at limit", "a spent account says so")
    expect(rows({}) == ([], ""), "no answer, no rows and no label")
    expect(PLAIN_PATH.fullmatch("/Users/me/.clonk/bin/clonk") and not PLAIN_PATH.fullmatch("/tmp/x'; rm -rf ~")
           and not PLAIN_PATH.fullmatch("relative/clonk") and not PLAIN_PATH.fullmatch("/a/b\n"),
           "only a plain absolute CLI path is baked in")
    expect(not ACCOUNT_ID.fullmatch("acc-1\n"), "a trailing newline is not a plain id")
    expect(short_labels(["someone.long@x.com", "b@y.com"]) == ["someone.long", "b"], "never a whole address")
    expect(rows({"accounts": "nope"}) == ([], "") and rows([]) == ([], "")
           and rows({"accounts": [{"id": "a", "label": None, "status": "active"}]}, "x@y")[1] == "",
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
