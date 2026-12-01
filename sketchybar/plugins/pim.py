"""The admin-role badge: a crown, gold while your Entra admin role (PIM) is active.

    pim.py refresh       read the role's state with az and draw the crown and card
    pim.py open on|off   open the PIM page to activate or deactivate (a card row)
    pim.py flip          the right-click: the page for whatever the role is not now
    pim.py --self-test   the rules below, checked

Off unless sketchybar/local.sh names the role (and the badge is in KURO_BADGES):

    export PIM_ROLE="Global Administrator"
    export PIM_AZ=/opt/homebrew/bin/az              # optional, the az to ask

The state is read with the Azure CLI you are signed in to, as you: the active
directory roles of the signed-in user, held directly or through a group
(`GET /me/transitiveMemberOf/microsoft.graph.directoryRole`), which the CLI's own
Graph access may read. It cannot tell a PIM activation from a permanent
assignment: both are "active". Entra can take a minute or so to show an
activation or its expiry, so the crown may trail it by a poll. Turning the role on or off is not
done here: Azure CLI's Graph token carries no PIM scope, so activation goes
through Entra's own PIM page in your browser, where you confirm with MFA, and a
new app with a PIM scope would be a tenant change this badge does not need. No
token is read, printed or kept; `az` keeps its own.

Every 30 s, and when the card opens; the crown only redraws when the state
changes. A check that fails (no network, az busy) keeps what is shown; signed
out is its own state, a grey crown with a red dot.
"""

import fcntl
import json
import os
import pathlib
import re
import subprocess
import sys

CACHE = pathlib.Path.home() / ".cache" / "sketchybar" / "pim"
STATE = CACHE / "shown"
PLUGIN = pathlib.Path(__file__).resolve()
RENDERER = PLUGIN.parent.parent / "assets" / "crownmark"
# Entra's "My roles" for directory roles: an Eligible tab to activate and an
# Active tab to deactivate, so both rows open it and say which tab.
MY_ROLES = "https://entra.microsoft.com/#view/Microsoft_Azure_PIMCommon/ActivationMenuBlade/~/aadmigratedroles"
ACTIVATE = ACTIVE = MY_ROLES
GOLD, TEXT, MUTED, RED = "0xffffd60a", "0xfff5f5f7", "0xff8e8e93", "0xffff453a"
ROLE_NAME = re.compile(r"[A-Za-z0-9 .()&'-]{2,80}")
PLAIN_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
ROLES_URL = ("https://graph.microsoft.com/v1.0/me/transitiveMemberOf/microsoft.graph.directoryRole"
             "?$select=displayName")


def state_of(answer, role):
    """"on", "off", "out" (not signed in) or None (no answer to trust) from
    what `az rest` said: (exit code, stdout, stderr)."""
    code, out, err = answer
    if code == 0:
        try:
            listed = json.loads(out).get("value")
        except (ValueError, AttributeError):
            return None
        if not isinstance(listed, list):
            return None             # an answer without a role list is no answer
        names = [str(v.get("displayName", "")) for v in listed if isinstance(v, dict)]
        return "on" if role.lower() in (n.lower() for n in names) else "off"
    text = (err or "").lower()
    if "az login" in text or "aadsts" in text or "refresh token" in text or "not logged in" in text:
        return "out"
    return None


# Buttons in the cards' one style: the text's colour on a 20% tint of it.
GOLD_BUTTON, RED_BUTTON = "0x33ffd60a", "0x33ff453a"
IDLE_BUTTON, IDLE_TEXT = "0x14ffffff", "0xff8e8e93"


def card(state, role):
    """The card's rows: the role and its state, then the two buttons. The one
    that applies is lit (gold to activate, red to deactivate), the other one
    quiet; both open Entra's PIM page."""
    now = {"on": ("\u25cf  Active", GOLD), "off": ("Off", TEXT), "out": ("az signed out", RED)}[state]
    lit_on, lit_off = state != "on", state == "on"
    return {
        "pim.state": {"icon": role, "label": now[0], "color": now[1]},
        "pim.on": {"icon": "Turn it on in Entra", "label": "Activate",
                   "color": GOLD if lit_on else IDLE_TEXT, "button": GOLD_BUTTON if lit_on else IDLE_BUTTON},
        "pim.off": {"icon": "Turn it off in Entra", "label": "Deactivate",
                    "color": RED if lit_off else IDLE_TEXT, "button": RED_BUTTON if lit_off else IDLE_BUTTON},
    }


def page_for_flip(state):
    """The right-click: deactivate while active, activate otherwise."""
    return ACTIVE if state == "on" else ACTIVATE


def ask_az(az):
    try:
        done = subprocess.run([az, "rest", "--method", "GET", "--url", ROLES_URL, "-o", "json"],
                              capture_output=True, text=True, timeout=25, stdin=subprocess.DEVNULL)
        return done.returncode, done.stdout, done.stderr
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""


def config():
    role = os.environ.get("PIM_ROLE", "")
    az = os.environ.get("PIM_AZ", "/opt/homebrew/bin/az")
    if not ROLE_NAME.fullmatch(role) or not PLAIN_PATH.fullmatch(az) or not os.access(az, os.X_OK):
        return None, None
    return role, az


def mark(state):
    """The crown's PNG for a state, or None when it cannot be drawn."""
    source = RENDERER.with_suffix(".swift")
    try:
        if not RENDERER.exists() or source.stat().st_mtime > RENDERER.stat().st_mtime:
            built = subprocess.run(["/usr/bin/xcrun", "swiftc", "-O", str(source), "-o", str(RENDERER)],
                                   capture_output=True, timeout=180)
            if built.returncode != 0 and not RENDERER.exists():
                return None
            for old in CACHE.glob("crown-*.png") if CACHE.exists() else []:
                old.unlink(missing_ok=True)
        CACHE.mkdir(parents=True, exist_ok=True)
        path = CACHE / f"crown-{state}.png"
        if not path.exists():
            subprocess.run([str(RENDERER), "--state", state, "--out", str(path)], capture_output=True, timeout=10)
        return str(path) if path.exists() else None
    except (OSError, subprocess.SubprocessError):
        return None


def one_at_a_time():
    """One check at a time: a poll that finds another under way leaves it to that one."""
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        handle = os.open(CACHE / "check.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (OSError, BlockingIOError):
        return False


def refresh():
    role, az = config()
    if not role or not one_at_a_time():
        return
    state = state_of(ask_az(az), role)
    if state is None:
        return                      # nothing to trust: keep what is shown
    try:
        if STATE.read_text(encoding="utf-8") == state:
            return                  # nothing changed: nothing sent
    except OSError:
        pass
    image = mark(state)
    if not image:
        return                      # no crown to draw: keep what is shown, try again next poll
    args = ["--set", "pim", "drawing=on", f"background.image={image}"]
    for item, row in card(state, role).items():
        args += ["--set", item, f"icon={row['icon']}", f"label={row['label']}", f"label.color={row['color']}"]
        if "button" in row:
            args += [f"label.background.color={row['button']}"]
    subprocess.run(["sketchybar", *args], timeout=5)
    CACHE.mkdir(parents=True, exist_ok=True)
    STATE.write_text(state, encoding="utf-8")


def open_page(url):
    subprocess.run(["sketchybar", "--set", "pim", "popup.drawing=off"], timeout=5)
    subprocess.run(["/usr/bin/open", url], timeout=10)
    # Ask again soon after the browser is up, once however many clicks: one
    # pending re-check, a newer click only moves its time.
    pending = CACHE / "recheck"
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        fresh = not pending.exists()
        pending.write_text("", encoding="utf-8")
    except OSError:
        fresh = False
    if fresh:
        subprocess.Popen(["/bin/sh", "-c", 'sleep 45; rm -f "$1"; sketchybar --trigger pim_now', "sh", str(pending)],
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    return 0


def self_test():
    failures = 0

    def expect(ok, name):
        nonlocal failures
        if not ok:
            failures += 1
            print(f"pim: self-test failed: {name}", file=sys.stderr)

    roles = json.dumps({"value": [{"displayName": "Global Administrator"}, {"displayName": "Global Reader"}]})
    expect(state_of((0, roles, ""), "Global Administrator") == "on", "the role among the active ones: on")
    expect(state_of((0, roles, ""), "global administrator") == "on", "names compare without case")
    expect(state_of((0, json.dumps({"value": [{"displayName": "Global Reader"}]}), ""), "Global Administrator")
           == "off", "a reader is not an administrator: off")
    expect(state_of((1, "", "ERROR: Please run 'az login' to setup account."), "Global Administrator") == "out",
           "signed out: its own state")
    expect(state_of((1, "", "AADSTS700082: The refresh token has expired"), "Global Administrator") == "out",
           "an expired token is signed out")
    expect(state_of((0, "{}", ""), "Global Administrator") is None
           and state_of((0, json.dumps({"value": "x"}), ""), "Global Administrator") is None,
           "an answer without a role list keeps the last state")
    expect("transitiveMemberOf" in ROLES_URL, "roles held through a group count too")
    expect(state_of((1, "", "Connection reset"), "Global Administrator") is None
           and state_of((0, "not json", ""), "Global Administrator") is None, "a failed check is no answer")
    rows = card("on", "Global Administrator")
    expect(rows["pim.state"]["color"] == GOLD and rows["pim.on"]["button"] == IDLE_BUTTON
           and rows["pim.off"]["button"] == RED_BUTTON, "active: gold state, Deactivate lit, Activate quiet")
    off = card("off", "Global Administrator")
    expect(off["pim.on"]["button"] == GOLD_BUTTON and off["pim.on"]["color"] == GOLD
           and off["pim.off"]["button"] == IDLE_BUTTON, "not active: Activate lit gold")
    expect(page_for_flip("on") == MY_ROLES and page_for_flip("off") == MY_ROLES, "the right-click opens My roles")
    expect(not ROLE_NAME.fullmatch("x'; rm -rf ~") and ROLE_NAME.fullmatch("Global Administrator"),
           "only a plain role name is used")
    expect(ACTIVATE.startswith("https://entra.microsoft.com/") and ACTIVE.startswith("https://entra.microsoft.com/"),
           "only Entra's own pages are opened")
    return failures


def main(argv):
    if argv[1:] == ["--self-test"]:
        return 1 if self_test() else 0
    if argv[1:] == ["refresh"]:
        refresh()
        return 0
    if argv[1:] in (["open", "on"], ["open", "off"]):
        return open_page(ACTIVATE if argv[2] == "on" else ACTIVE)
    if argv[1:] == ["flip"]:
        try:
            state = STATE.read_text(encoding="utf-8").strip()
        except OSError:
            state = "off"
        return open_page(page_for_flip(state))
    print("usage: pim.py refresh | open on|off | flip | --self-test", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
