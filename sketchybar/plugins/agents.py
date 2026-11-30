"""The agents badge: how many Clonk agents are busy, and how many wait for you.

    agents.py refresh      the badge and its card, from Clonk's chat list
    agents.py open <id>    show that chat in Clonk (a card row's click)
    agents.py jump         show the chat that has waited longest (right-click)
    agents.py --self-test  the rules below, checked

Clonk keeps every chat's sidebar status; its command line answers the whole
list in one local call (`clonk chats --json`, about 30 ms): `working` is busy,
`awaitingInput` is an agent asking you something (a question or a permission),
`errored` is one that stopped on an error.

On the bar, in a pill of its own: a robot and the busy count in white; when
anything waits for you, the count in a filled pink capsule (dark digits on
pink, 7:1), which pulses once, gently, each time the number goes up. Errors are not counted
there: a chat that failed hours ago would keep the badge up for good. The badge
goes away when nothing is busy and nothing waits.

The card is in order of what needs you: waiting chats first, with how long
they have waited, then chats that failed in the last ERROR_WINDOW, then the
busy ones. A row opens its chat; a right-click on the badge opens the one that
has waited longest, so the usual case is one click from the bar.

Everything moves the way the Claude card does: the badge fades in and out, a
count that changes crossfades, the rows crossfade only what changed (through
claude_accounts.render_rows and motionwatch's tween engine), and a tick that
changes nothing sends nothing. The bar never starts Clonk: its CLI opens the
app when it is not running, so it is only called while Clonk runs.
"""

import json
import os
import pathlib
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
sys.path.append(str(pathlib.Path(__file__).resolve().parent))
from claude_accounts import clear, finite, render_rows, write_private  # noqa: E402

CLONK = pathlib.Path.home() / ".clonk" / "bin" / "clonk"
CACHE = pathlib.Path.home() / ".cache" / "sketchybar"
STATE = CACHE / "agents-shown"          # what the badge and card show now (sketchybarrc clears it)
PLUGIN = pathlib.Path(__file__).resolve()
MOTION = PLUGIN.parent.parent / "assets" / "motionwatch"
ROWS = 5
TEXT = "0xfff5f5f7"
PAD_END, PAD_BETWEEN = 14, 12          # pill end to mark (rounder than the clock: a short pill); count to next mark
RENDERER = PLUGIN.parent.parent / "assets" / "agentsmark"
MARKS = CACHE / "agents-marks"
MUTED = "0xff8e8e93"
PINK = "0xffff6ac1"                     # Kuro's pink, as in the Claude card
RED = "0xffff453a"
ERROR_WINDOW = 3600                     # seconds a failed chat stays in the card
FADE_IN, FADE_OUT = 220, 160            # ms: the badge coming and going
BADGES = ("orbstack", "caffeinate", "vitals", "claude", "tailscale", "wifi", "battery")   # left to right
ITEM_GAP = 16                           # colors.sh's gap between pills, as badge_gap
CHAT_ID = re.compile(r"[0-9a-fA-F-]{8,64}")
PLAIN_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
CONTEXT_CHARS = 28                      # what fits the card's 176 pt context column


def plain(text):
    return "".join(c for c in str(text) if c.isprintable())


def fit(text, width=CONTEXT_CHARS):
    text = plain(text).strip()
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def ago(seconds):
    """"now", "4 min", "1 h", "1 h 20 min"."""
    minutes = int(max(0, seconds) // 60)
    if minutes < 1:
        return "now"
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h" + (f" {rest} min" if rest else "")


def sort_out(chats, now):
    """(busy, waiting, failed), each a list of (id, god name, title, seconds since
    its last message), waiting longest first, failed only within ERROR_WINDOW."""
    busy, waiting, failed = [], [], []
    for chat in chats if isinstance(chats, list) else []:
        if not isinstance(chat, dict) or not CHAT_ID.fullmatch(str(chat.get("id", ""))):
            continue
        last = finite(chat.get("lastMessageAt"), 0, 1e14)
        since = now - last / 1000 if last else 0
        row = (chat["id"], plain(chat.get("godName") or ""), plain(chat.get("name") or ""), max(0, since))
        status = chat.get("status")
        if status == "awaitingInput":
            waiting.append(row)
        elif status == "working":
            busy.append(row)
        elif status == "errored" and last and since <= ERROR_WINDOW:
            failed.append(row)
    waiting.sort(key=lambda r: -r[3])
    failed.sort(key=lambda r: r[3])
    return busy, waiting, failed


def card(busy, waiting, failed):
    """The card's rows as {item: state}, in order of what needs you."""
    entries = [(cid, god, name, f"waits {ago(since)}", PINK) for cid, god, name, since in waiting]
    entries += [(cid, god, name, "failed", RED) for cid, god, name, _ in failed]
    entries += [(cid, god, name, "busy", TEXT) for cid, god, name, _ in busy]
    rows = {}
    for n in range(1, ROWS + 1):
        item = f"agents.row{n}"
        if n > len(entries):
            rows[item] = {"drawing": False}
        elif n == ROWS and len(entries) > ROWS:
            rows[item] = {"drawing": True, "icon": f"and {len(entries) - ROWS + 1} more", "label": "",
                          "color": TEXT, "click": ""}
        else:
            cid, god, name, value, colour = entries[n - 1]
            rows[item] = {"drawing": True, "icon": fit(f"{god} · {name}" if god else name),
                          "label": value, "color": colour,
                          "click": f"/usr/bin/python3 -I '{PLUGIN}' open '{cid}'"}
    return rows


def badge(busy, waiting):
    """What the pill shows: the bot and how many are busy, the pink bubble and
    how many wait for you; {"drawing": False} when neither."""
    if not busy and not waiting:
        return {"drawing": False}
    return {"drawing": True, "busy": len(busy), "waiting": len(waiting)}


def layout(shown):
    """Each item's on/off and paddings, so the pill keeps PAD_END at both ends
    and PAD_BETWEEN between the two marks, whichever are there."""
    busy_on, ask_on = shown["busy"] > 0, shown["waiting"] > 0
    return {
        "agents": {"drawing": busy_on, "padding_left": PAD_END,
                   "padding_right": PAD_BETWEEN if ask_on else PAD_END},
        "agents_ask": {"drawing": ask_on, "padding_left": 0 if busy_on else PAD_END,
                       "padding_right": PAD_END},
    }


def badge_motion(new, old, marks):
    """(--set arguments now, tween groups) from `old` to `new`: the pill and
    each mark's count fade in and out, a changed count crossfades, and the
    bubble pulses once (its count lifting to white and back) when more wait."""
    now_args, tweens = [], []
    counts = {"agents": "busy", "agents_ask": "waiting"}
    if not new.get("drawing"):
        if old.get("drawing"):
            for item in counts:
                tweens += [item, "label.color", "-", clear(TEXT), "0", str(FADE_OUT), "out",
                           item, "drawing", "=", "off", str(FADE_OUT), "0", "linear"]
            tweens += ["agents", "popup.drawing", "=", "off", "0", "0", "linear",
                       "agents_gap", "drawing", "=", "off", str(FADE_OUT), "0", "linear"]
        return now_args, tweens
    was = layout(old) if old.get("drawing") else {}
    now_layout = layout(new)
    if not old.get("drawing"):
        now_args += ["--set", "agents_gap", "drawing=on"]
    for item, key in counts.items():
        place = now_layout[item]
        before = was.get(item, {"drawing": False})
        if not place["drawing"]:
            if before.get("drawing"):
                tweens += [item, "label.color", "-", clear(TEXT), "0", str(FADE_OUT), "out",
                           item, "drawing", "=", "off", str(FADE_OUT), "0", "linear"]
            continue
        paddings = [f"{k}={v}" for k, v in place.items() if k != "drawing" and before.get(k) != v]
        value = str(new[key])
        if not before.get("drawing"):
            now_args += ["--set", item, "drawing=on", f"icon.background.image={marks[item]}",
                         f"label={value}", f"label.color={clear(TEXT)}", *paddings]
            tweens += [item, "label.color", clear(TEXT), TEXT, "0", str(FADE_IN), "out"]
            if item == "agents_ask":
                tweens += pulse(item, FADE_IN)
            continue
        if paddings:
            now_args += ["--set", item, *paddings]
        if value != str(old.get(key)):
            tweens += [item, "label.color", "-", clear(TEXT), "0", "110", "out",
                       item, "label", "=", value, "110", "0", "linear",
                       item, "label.color", clear(TEXT), TEXT, "110", "200", "out"]
            if item == "agents_ask" and new[key] > (old.get(key) or 0):
                tweens += pulse(item, 310)
    return now_args, tweens


def pulse(item, start):
    """One soft lift of the waiting count to pink and back, ease-in-out: seen,
    not nagging, and over in 0.7 s."""
    return [item, "label.color", TEXT, PINK, str(start), "300", "inout",
            item, "label.color", PINK, TEXT, str(start + 300), "400", "inout"]


def gap_width(padding_left, padding_right):
    """agents_gap's width that leaves ITEM_GAP between the two pills.

    The item left of the badges is placed from the leftmost badge's image plus
    its padding_right (the badges slide their images inside fixed slots), while
    the badge pill starts its padding_left left of that image. So the spacer
    covers both paddings and then the gap, measured on the bar 2026-11-30."""
    return int(padding_right + padding_left + ITEM_GAP)


def leftmost_badge():
    """(padding_left, padding_right) of the leftmost badge on the bar now, or None."""
    for name in BADGES:
        try:
            done = subprocess.run(["sketchybar", "--query", name], capture_output=True, text=True, timeout=3)
            geometry = json.loads(done.stdout).get("geometry", {})
        except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
            continue
        if geometry.get("drawing") == "on":
            left, right = finite(geometry.get("padding_left"), -500, 500), finite(geometry.get("padding_right"), -500, 500)
            if left is not None and right is not None:
                return left, right
    return None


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


def apply(now_args, tweens, final_args):
    if now_args:
        subprocess.run(["sketchybar", *now_args], timeout=5)
    if tweens:
        try:
            ok = subprocess.run([str(MOTION), "tween", *tweens], timeout=5, capture_output=True).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if not ok:      # no motionwatch: the end state, without the motion
            subprocess.run(["sketchybar", *final_args], timeout=5)


def final_args(shown, rows, marks):
    """The end state as plain --set arguments, for when there is no motion."""
    if not shown.get("drawing"):
        args = ["--set", "agents", "drawing=off", "popup.drawing=off",
                "--set", "agents_ask", "drawing=off", "--set", "agents_gap", "drawing=off"]
    else:
        args = ["--set", "agents_gap", "drawing=on"]
        for item, key in (("agents", "busy"), ("agents_ask", "waiting")):
            place = layout(shown)[item]
            args += ["--set", item, f"drawing={'on' if place['drawing'] else 'off'}",
                     f"icon.background.image={marks[item]}", f"label={shown[key]}", f"label.color={TEXT}",
                     *[f"{k}={v}" for k, v in place.items() if k != "drawing"]]
    for item, row in rows.items():
        if row.get("drawing"):
            args += ["--set", item, "drawing=on", f"icon={row['icon']}", f"label={row['label']}",
                     f"label.color={row['color']}", f"click_script={row.get('click', '')}"]
        else:
            args += ["--set", item, "drawing=off"]
    return args


def marks():
    """The two marks' PNGs, built and drawn on first use and when the renderer's
    source changes, as every badge here does."""
    source = RENDERER.with_suffix(".swift")
    if not RENDERER.exists() or source.stat().st_mtime > RENDERER.stat().st_mtime:
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-O", str(source), "-o", str(RENDERER)],
                       capture_output=True, timeout=180)
        for old in MARKS.glob("*.png") if MARKS.exists() else []:
            old.unlink(missing_ok=True)
    MARKS.mkdir(parents=True, exist_ok=True)
    paths = {"agents": MARKS / "bot.png", "agents_ask": MARKS / "ask.png"}
    for item, mark in (("agents", "bot"), ("agents_ask", "ask")):
        if not paths[item].exists():
            subprocess.run([str(RENDERER), "--mark", mark, "--out", str(paths[item])], capture_output=True, timeout=10)
    return {item: str(path) for item, path in paths.items()}


def refresh():
    if not PLAIN_PATH.fullmatch(str(PLUGIN)) or not os.access(CLONK, os.X_OK):
        return
    shown, rows = {"drawing": False}, card([], [], [])
    if clonk_running():
        try:
            busy, waiting, failed = sort_out(chat_list(), time.time())
        except Exception:
            return              # an odd answer leaves the badge as it was
        shown, rows = badge(busy, waiting), card(busy, waiting, failed)
    try:
        previous = json.loads(STATE.read_text(encoding="utf-8"))
        previous = previous if isinstance(previous, dict) else {}
    except (OSError, ValueError, RecursionError):
        previous = {}
    badge_edge = leftmost_badge() if shown.get("drawing") else None
    gap = gap_width(*badge_edge) if badge_edge else previous.get("gap")
    new = {"agents": shown, **rows, "gap": gap}
    if new == previous:
        return                  # nothing changed: nothing sent
    drawn = marks()
    now_args, tweens = badge_motion(shown, previous.get("agents") or {}, drawn)
    if gap is not None and gap != previous.get("gap"):
        now_args = ["--set", "agents_gap", f"width={gap}"] + now_args
    row_now, row_tweens = render_rows(rows, {k: v for k, v in previous.items() if k.startswith("agents.row")})
    apply(now_args + row_now, tweens + row_tweens, final_args(shown, rows, drawn))
    write_private(STATE, json.dumps(new))


def open_chat(chat_id):
    if not CHAT_ID.fullmatch(chat_id) or not os.access(CLONK, os.X_OK):
        return 1
    subprocess.run(["sketchybar", "--set", "agents", "popup.drawing=off"], timeout=5)
    subprocess.run([str(CLONK), "action", "run", "chat.open", "--input", json.dumps({"chat": chat_id})],
                   capture_output=True, timeout=10, stdin=subprocess.DEVNULL)
    return 0


def jump():
    """Open the chat that has waited longest; 1 when nothing waits."""
    if not os.access(CLONK, os.X_OK) or not clonk_running():
        return 1
    try:
        _, waiting, _ = sort_out(chat_list(), time.time())
    except Exception:
        return 1
    return open_chat(waiting[0][0]) if waiting else 1


def self_test():
    failures = 0

    def expect(ok, name):
        nonlocal failures
        if not ok:
            failures += 1
            print(f"agents: self-test failed: {name}", file=sys.stderr)

    now = 1_800_000_000
    ms = lambda seconds_ago: (now - seconds_ago) * 1000
    chats = [
        {"id": "aaaaaaaa-1", "godName": "Zeus", "name": "Deploy", "status": "working", "lastMessageAt": ms(5)},
        {"id": "bbbbbbbb-2", "godName": "Hera", "name": "Asks a question", "status": "awaitingInput",
         "lastMessageAt": ms(240)},
        {"id": "bbbbbbbb-3", "godName": "Iris", "name": "Asks earlier", "status": "awaitingInput",
         "lastMessageAt": ms(4000)},
        {"id": "cccccccc-3", "godName": "Ares", "name": "Done", "status": "idle", "lastMessageAt": ms(10)},
        {"id": "dddddddd-4", "godName": "Pan", "name": "Broke just now", "status": "errored", "lastMessageAt": ms(60)},
        {"id": "dddddddd-5", "godName": "Eris", "name": "Broke yesterday", "status": "errored",
         "lastMessageAt": ms(90000)},
        {"id": "x'; rm -rf ~", "godName": "Evil", "name": "Bad id", "status": "working"},
        "junk",
    ]
    busy, waiting, failed = sort_out(chats, now)
    expect([c[0] for c in busy] == ["aaaaaaaa-1"], "busy is working; idle and odd ids do not count")
    expect([c[0] for c in waiting] == ["bbbbbbbb-3", "bbbbbbbb-2"], "waiting, longest first")
    expect([c[0] for c in failed] == ["dddddddd-4"], "a failure from the last hour shows, yesterday's does not")
    expect(badge([], []) == {"drawing": False}, "nothing busy, nothing waiting: the pill goes away")
    expect(badge(busy, waiting) == {"drawing": True, "busy": 1, "waiting": 2}, "the two counts")
    rows = card(busy, waiting, failed)
    order = [rows[f"agents.row{n}"]["label"] for n in range(1, 5)]
    expect(order == ["waits 1 h 6 min", "waits 4 min", "failed", "busy"], "what needs you first, with how long")
    expect(rows["agents.row1"]["color"] == PINK and rows["agents.row3"]["color"] == RED, "waiting pink, failed red")
    expect(rows["agents.row1"]["click"] == f"/usr/bin/python3 -I '{PLUGIN}' open 'bbbbbbbb-3'", "a row opens its chat")
    expect(rows["agents.row5"] == {"drawing": False}, "unused rows are hidden")
    many = card([(f"eeeeeeee-{i}", "Odin", "A very long chat title that will not fit", 0) for i in range(7)], [], [])
    expect(many["agents.row5"]["icon"] == "and 3 more" and many["agents.row5"]["click"] == "",
           "past five rows, the last says how many more and opens nothing")
    expect(all(len(r["icon"]) <= CONTEXT_CHARS for r in many.values()), "titles are cut to the column")
    expect(fit("Line\nbreak‮") == "Linebreak", "no control characters in the card")
    expect([ago(s) for s in (5, 61, 3600, 4000)] == ["now", "1 min", "1 h", "1 h 6 min"], "durations read short")

    # Motion and layout: in, a count crossfades, the bubble comes, pulses and goes, out.
    marks_ = {"agents": "/m/bot.png", "agents_ask": "/m/ask.png"}
    groups = lambda tw: [tw[i:i + 7] for i in range(0, len(tw), 7)]
    shown = badge(busy, [])
    now_args, tweens = badge_motion(shown, {}, marks_)
    expect("icon.background.image=/m/bot.png" in now_args and "agents_ask" not in now_args
           and f"padding_right={PAD_END}" in now_args, "busy only: the bot, ending the pill evenly")
    expect(badge_motion(shown, shown, marks_) == ([], []), "nothing changed: nothing moves")
    asking = badge(busy, waiting)
    now_args, tweens = badge_motion(asking, shown, marks_)
    expect("icon.background.image=/m/ask.png" in now_args and f"padding_right={PAD_BETWEEN}" in now_args
           and tweens[-14:] == pulse("agents_ask", FADE_IN), "the bubble comes in beside the bot and pulses once")
    _, tweens = badge_motion(badge(busy, waiting + waiting), asking, marks_)
    expect(tweens[-14:] == pulse("agents_ask", 310), "one more waiting: the count crossfades, then one pulse")
    _, tweens = badge_motion(badge(busy, waiting[:1]), asking, marks_)
    expect(PINK not in tweens, "fewer waiting: no pulse")
    only_ask = badge([], waiting)
    now_args, tweens = badge_motion(only_ask, asking, marks_)
    expect(f"padding_left={PAD_END}" in now_args and ["agents", "drawing", "=", "off", str(FADE_OUT), "0", "linear"]
           in groups(tweens), "the bot goes, the bubble takes the pill's start")
    _, tweens = badge_motion({"drawing": False}, asking, marks_)
    expect(["agents_gap", "drawing", "=", "off", str(FADE_OUT), "0", "linear"] in groups(tweens),
           "the pill fades out and goes with its gap")
    expect(all(g[6] in ("out", "inout", "linear") for g in groups(tweens)), "no bounce anywhere")
    expect(gap_width(8, 94) == 118 and gap_width(8, 82) == 106,
           "the spacer follows the leftmost badge: OrbStack's padding, or the capsule's when it is gone")
    expect(sort_out({"chats": 1}, now) == ([], [], []) and sort_out(None, now) == ([], [], []),
           "an odd list is no agents")
    return failures


def main(argv):
    if argv[1:] == ["--self-test"]:
        return 1 if self_test() else 0
    if argv[1:] == ["refresh"]:
        refresh()
        return 0
    if argv[1:] == ["jump"]:
        return jump()
    if len(argv) == 3 and argv[1] == "open":
        return open_chat(argv[2])
    print("usage: agents.py refresh | open <chat id> | jump | --self-test", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
