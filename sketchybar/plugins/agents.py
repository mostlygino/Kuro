"""The agents badge: how many Clonk agents are busy, and how many wait for you.

    agents.py refresh      the badge and its card, from Clonk's chat list
    agents.py open <id>    show that chat in Clonk (a card row's click)
    agents.py --self-test  the rules below, checked

Clonk keeps every chat's sidebar status; its command line answers the whole
list in one local call (`clonk chats --json`, about 30 ms): `working` is busy,
`awaitingInput` is an agent asking you something (a question or a permission).
Finished, idle and errored chats are not counted: the badge is what needs you
or is still going, nothing else.

On the bar: a robot glyph and the busy count in white, then a pink dot and the
waiting count when anything waits. The badge goes away when nothing is busy
and nothing waits (absent beats idle), and only redraws when a number or a
chat in the card changed. The card lists the waiting chats first, in pink,
then the busy ones; a click on a row opens that chat in Clonk.

The bar never starts Clonk: its CLI opens the app when it is not running, so
it is only called while Clonk runs.
"""

import json
import os
import pathlib
import re
import subprocess
import sys

CLONK = pathlib.Path.home() / ".clonk" / "bin" / "clonk"
STATE = pathlib.Path.home() / ".cache" / "sketchybar" / "agents-shown"
PLUGIN = pathlib.Path(__file__).resolve()
ROWS = 5
GLYPH = "\U000F06A9"            # nf-md-robot, from Hack Nerd Font
DOT = "●"
TEXT = "0xfff5f5f7"
PINK = "0xffff6ac1"             # Kuro's pink, as in the Claude card
CHAT_ID = re.compile(r"[0-9a-fA-F-]{8,64}")
PLAIN_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
CONTEXT_CHARS = 28              # what fits the card's 176 pt context column


def counts(chats):
    """(busy chats, waiting chats), each a list of (id, god name, title)."""
    busy, waiting = [], []
    for chat in chats if isinstance(chats, list) else []:
        if not isinstance(chat, dict) or not CHAT_ID.fullmatch(str(chat.get("id", ""))):
            continue
        row = (chat["id"], str(chat.get("godName") or ""), str(chat.get("name") or ""))
        if chat.get("status") == "awaitingInput":
            waiting.append(row)
        elif chat.get("status") == "working":
            busy.append(row)
    return busy, waiting


def plain(text):
    return "".join(c for c in text if c.isprintable())


def fit(text, width=CONTEXT_CHARS):
    text = plain(text).strip()
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def badge(busy, waiting):
    """The bar item: None to hide it, else {icon, label, label_on}."""
    if not busy and not waiting:
        return None
    icon = GLYPH + (f" {len(busy)}" if busy else "")
    return {"icon": icon, "label": f"{DOT} {len(waiting)}", "label_on": bool(waiting)}


def card(busy, waiting):
    """The card's rows: (item, context, value, colour, chat id), waiting first."""
    rows = [(cid, god, name, "waits", PINK) for cid, god, name in waiting]
    rows += [(cid, god, name, "busy", TEXT) for cid, god, name in busy]
    out = []
    for n, (cid, god, name, value, colour) in enumerate(rows[:ROWS], start=1):
        context = fit(f"{god} · {name}" if god else name)
        out.append((f"agents.row{n}", context, value, colour, cid))
    if len(rows) > ROWS:
        last = out[-1]
        out[-1] = (last[0], f"and {len(rows) - ROWS + 1} more", "", TEXT, "")
    return out


def sketchybar_args(shown, card_rows):
    """All of it as one `sketchybar` call."""
    if shown is None:
        return ["--set", "agents", "drawing=off", "popup.drawing=off"]
    args = ["--set", "agents", "drawing=on", f"icon={shown['icon']}", f"label={shown['label']}",
            f"label.drawing={'on' if shown['label_on'] else 'off'}"]
    for n in range(1, ROWS + 1):
        row = next((r for r in card_rows if r[0] == f"agents.row{n}"), None)
        if row is None:
            args += ["--set", f"agents.row{n}", "drawing=off"]
            continue
        item, context, value, colour, cid = row
        click = f"/usr/bin/python3 -I '{PLUGIN}' open '{cid}'" if cid else ""
        args += ["--set", item, "drawing=on", f"icon={context}", f"label={value}",
                 f"label.color={colour}", f"click_script={click}"]
    return args


def clonk_running():
    try:
        names = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any(n.endswith("/Clonk.app/Contents/MacOS/clonk") for n in names.splitlines())


def chat_list():
    done = subprocess.run([str(CLONK), "chats", "--json"], capture_output=True, text=True,
                          timeout=6, stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise RuntimeError("clonk chats failed")
    data = json.loads(done.stdout)
    return data if isinstance(data, list) else data.get("chats", [])


def refresh():
    if not PLAIN_PATH.fullmatch(str(PLUGIN)) or not os.access(CLONK, os.X_OK):
        return
    shown, card_rows = None, []
    if clonk_running():
        try:
            busy, waiting = counts(chat_list())
        except Exception:
            return              # an odd answer leaves the badge as it was
        shown, card_rows = badge(busy, waiting), card(busy, waiting)
    args = sketchybar_args(shown, card_rows)
    digest = json.dumps(args)
    try:
        if STATE.read_text(encoding="utf-8") == digest:
            return              # nothing changed: nothing sent
    except OSError:
        pass
    try:
        subprocess.run(["sketchybar", *args], timeout=5)
    except (OSError, subprocess.SubprocessError):
        return
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE.with_name(f".{STATE.name}.{os.getpid()}")
        tmp.write_text(digest, encoding="utf-8")
        os.replace(tmp, STATE)
    except OSError:
        pass


def open_chat(chat_id):
    if not CHAT_ID.fullmatch(chat_id) or not os.access(CLONK, os.X_OK):
        return 1
    subprocess.run(["sketchybar", "--set", "agents", "popup.drawing=off"], timeout=5)
    subprocess.run([str(CLONK), "action", "run", "chat.open", "--input", json.dumps({"chat": chat_id})],
                   capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
    return 0


def self_test():
    failures = 0

    def expect(ok, name):
        nonlocal failures
        if not ok:
            failures += 1
            print(f"agents: self-test failed: {name}", file=sys.stderr)

    chats = [
        {"id": "aaaaaaaa-1", "godName": "Zeus", "name": "Deploy", "status": "working"},
        {"id": "bbbbbbbb-2", "godName": "Hera", "name": "Asks a question", "status": "awaitingInput"},
        {"id": "cccccccc-3", "godName": "Ares", "name": "Done", "status": "idle"},
        {"id": "dddddddd-4", "godName": "Pan", "name": "Broke", "status": "errored"},
        {"id": "x'; rm -rf ~", "godName": "Evil", "name": "Bad id", "status": "working"},
        "junk",
    ]
    busy, waiting = counts(chats)
    expect([c[0] for c in busy] == ["aaaaaaaa-1"] and [c[0] for c in waiting] == ["bbbbbbbb-2"],
           "busy is working, waiting is awaitingInput; idle, errored and odd ids do not count")
    expect(badge([], []) is None, "nothing busy, nothing waiting: the badge goes away")
    expect(badge(busy, []) == {"icon": f"{GLYPH} 1", "label": f"{DOT} 0", "label_on": False},
           "busy only: the robot and the count, no pink")
    expect(badge([], waiting) == {"icon": GLYPH, "label": f"{DOT} 1", "label_on": True},
           "waiting only: the robot and the pink count")
    rows = card(busy, waiting)
    expect(rows[0][2:4] == ("waits", PINK) and rows[1][2:4] == ("busy", TEXT), "waiting first, in pink")
    expect(rows[0][1] == "Hera · Asks a question", "god name and title")
    long = card([(f"eeeeeeee-{i}", "Odin", "A very long chat title that will not fit") for i in range(7)], [])
    expect(len(long) == ROWS and long[-1][1] == "and 3 more" and long[-1][4] == "",
           "past five rows, the last says how many more and opens nothing")
    expect(all(len(r[1]) <= CONTEXT_CHARS for r in long), "titles are cut to the column")
    expect(fit("Line\nbreak‮") == "Linebreak", "no control characters in the card")
    args = sketchybar_args(badge(busy, waiting), rows)
    expect("label.drawing=on" in args and f"click_script=/usr/bin/python3 -I '{PLUGIN}' open 'bbbbbbbb-2'" in args,
           "a row opens its own chat")
    expect(sketchybar_args(None, []) == ["--set", "agents", "drawing=off", "popup.drawing=off"],
           "hidden badge, closed card")
    expect(counts({"chats": 1}) == ([], []) and counts(None) == ([], []), "an odd list is no agents")
    return failures


def main(argv):
    if argv[1:] == ["--self-test"]:
        return 1 if self_test() else 0
    if argv[1:] == ["refresh"]:
        refresh()
        return 0
    if len(argv) == 3 and argv[1] == "open":
        return open_chat(argv[2])
    print("usage: agents.py refresh | open <chat id> | --self-test", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
