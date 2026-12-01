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

import fcntl
import hashlib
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
ROWS = 18                               # card slots: project headers, agents, their doing lines
AGENT_CHARS, DOING_CHARS = 44, 64       # what fits the 300 pt name column and the 410 pt doing line
DOING_CACHE = CACHE / "agents-doing"    # what each agent last said it was doing, ids to one line
TEXT = "0xfff5f5f7"
PAD_END, PAD_BETWEEN = 14, 9           # pill end to mark (rounder than the clock: a short pill); count to next mark (Gino, 2026-11-30)
RENDERER = PLUGIN.parent.parent / "assets" / "agentsmark"
MARKS = CACHE / "agents-marks"
MUTED = "0xff8e8e93"
PINK = "0xffff6ac1"                     # Kuro's pink, as in the Claude card
RED = "0xffff453a"
ERROR_WINDOW = 3600                     # seconds a failed chat stays in the card
FADE_IN, FADE_OUT = 220, 160            # ms: the badge coming and going
BADGES = ("pim", "orbstack", "caffeinate", "vitals", "claude", "tailscale", "wifi", "battery")   # left to right
ITEM_GAP = 16                           # colors.sh's gap between pills, as badge_gap
CHAT_ID = re.compile(r"[0-9a-fA-F-]{8,64}")
PLAIN_PATH = re.compile(r"/[A-Za-z0-9._/-]+")
CONTEXT_CHARS = 28                      # the old 176 pt column, for fit()'s default
_FONT = "Avenir Next"
STYLES = {   # per row kind: font, column widths; label off where a row has no status
    "head": [f"icon.font={_FONT}:Bold:10.5", "icon.width=300", "label.drawing=off", "icon.y_offset=-3"],
    "agent": [f"icon.font={_FONT}:Demi Bold:12.5", "icon.width=300", "label.drawing=on", "icon.y_offset=0"],
    "doing": [f"icon.font={_FONT}:Medium:11.5", "icon.width=410", "label.drawing=off", "icon.y_offset=3"],
}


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
    its last message, project), waiting longest first, failed only within ERROR_WINDOW."""
    busy, waiting, failed = [], [], []
    for chat in chats if isinstance(chats, list) else []:
        if not isinstance(chat, dict) or not CHAT_ID.fullmatch(str(chat.get("id", ""))):
            continue
        last = finite(chat.get("lastMessageAt"), 0, 1e14)
        since = now - last / 1000 if last else 0
        row = (chat["id"], plain(chat.get("godName") or ""), plain(chat.get("name") or ""), max(0, since),
               project_of(chat.get("projectPath")))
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


def doing_line(text):
    """The first line of an agent's latest message, as plain text: what it says
    it is doing. Markdown marks, links and control characters go."""
    for line in str(text or "").splitlines():
        line = re.sub(r"`([^`]*)`", r"\1", line)
        line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"^[#>*\-\s]+|[*_]{1,3}", "", line).strip()
        if line:
            return fit(line, DOING_CHARS)
    return ""


# One colour per project, from the bar's own palette, never pink or red: those
# already mean "waits for you" and "failed". Picked from the name, so a project
# keeps its colour from one look to the next.
PROJECT_COLOURS = ("0xffff9f0a", "0xff64d2ff", "0xffbf5af2", "0xff32d74b",
                   "0xffffd60a", "0xff66d4cf", "0xff7d7aff", "0xffff8a65")


def project_colour(project):
    """A project's own colour, before it has to give way to another."""
    digest = hashlib.md5(project.lower().encode("utf-8")).digest()
    return PROJECT_COLOURS[digest[0] % len(PROJECT_COLOURS)]


def project_colours(projects):
    """{project: colour} with no two projects in one card the same: each takes
    its own colour, or the next free one, in name order so the same projects
    always come out the same."""
    taken, out = set(), {}
    for project in sorted(projects, key=str.lower):
        i = PROJECT_COLOURS.index(project_colour(project))
        for step in range(len(PROJECT_COLOURS)):
            colour = PROJECT_COLOURS[(i + step) % len(PROJECT_COLOURS)]
            if colour not in taken or step == len(PROJECT_COLOURS) - 1:
                break
        taken.add(colour)
        out[project] = colour
    return out


def project_of(path):
    name = pathlib.PurePosixPath(str(path or "")).name
    return plain(name) or "no project"


def card(busy, waiting, failed, doing=None):
    """The card's rows as {item: state}: a header per project, then per agent its
    row (name, title, status) and, when known, a dimmer line with what it is
    doing. Projects with someone waiting come first, then failures, then busy;
    inside a project the same order, the longest wait first."""
    doing = doing or {}
    agents = ([(r, f"waits {ago(r[3])}", PINK, 0) for r in waiting]
              + [(r, "failed", RED, 1) for r in failed]
              + [(r, "busy", TEXT, 2) for r in busy])
    projects = {}
    for entry in agents:
        projects.setdefault(entry[0][4], []).append(entry)
    order = sorted(projects, key=lambda p: (min(e[3] for e in projects[p]), p.lower()))
    colours = project_colours(projects)
    lines = []
    for project in order:
        members = projects[project]
        lines.append(("head", {"icon": f"{project.upper()}  ·  {len(members)}", "label": "",
                               "color": MUTED, "icon_color": colours[project], "click": ""}))
        for (cid, god, name, _, _), value, colour, _ in members:
            click = f"/usr/bin/python3 -I '{PLUGIN}' open '{cid}'"
            lines.append(("agent", {"icon": fit(f"{god} · {name}" if god else name, AGENT_CHARS),
                                    "label": value, "color": colour, "icon_color": TEXT, "click": click}))
            if doing.get(cid):
                lines.append(("doing", {"icon": doing[cid], "label": "", "color": MUTED,
                                        "icon_color": MUTED, "click": click}))
    if len(lines) > ROWS:
        hidden = sum(1 for kind, _ in lines[ROWS - 1:] if kind == "agent")
        lines = lines[: ROWS - 1] + [("head", {"icon": f"and {hidden} more", "label": "", "color": MUTED,
                                                "icon_color": MUTED, "click": ""})]
    rows = {}
    for n in range(1, ROWS + 1):
        item = f"agents.row{n}"
        if n <= len(lines):
            kind, row = lines[n - 1]
            rows[item] = {"drawing": True, "kind": kind, **row}
        else:
            rows[item] = {"drawing": False}
    return rows


def style_args(rows, previous):
    """Fonts and widths for rows whose kind changed: a header small and spaced,
    an agent in the card's own size, its doing line smaller across the full width."""
    args = []
    for item, row in rows.items():
        kind = row.get("kind")
        if not row.get("drawing") or kind == (previous.get(item) or {}).get("kind"):
            continue
        args += ["--set", item, *STYLES[kind]]
    return args


def fetch_doing(rows_source):
    """What each shown agent says it is doing, from its chat (about 40 ms each)."""
    doing = {}
    for cid, *_ in rows_source:
        try:
            done = subprocess.run([str(CLONK), "chat", "status", cid, "--json"], capture_output=True, text=True,
                                  timeout=4, stdin=subprocess.DEVNULL)
            doing[cid] = doing_line(json.loads(done.stdout).get("lastAssistantText"))
        except Exception:
            continue
    return doing


def card_open():
    try:
        done = subprocess.run(["sketchybar", "--query", "agents"], capture_output=True, text=True, timeout=3)
        return json.loads(done.stdout).get("popup", {}).get("drawing") == "on"
    except Exception:
        return False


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


def gap_args(gap):
    """The spacer's room as padding around nothing, not as width. An item's
    width is its own window on the bar, and a 118pt spacer window lay over the
    OrbStack, keep-awake and vitals badges, so their clicks went to it and did
    nothing (2026-12-01). The spacer is now 0pt wide with dynamic width (a
    fixed width ignores padding) and its room is padding, which has no window,
    as the badges' own large paddings do."""
    return ["--set", "agents_gap", f"padding_left={int(gap)}"]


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
            args += ["--set", item, "drawing=on", *STYLES.get(row.get("kind"), []), f"icon={row['icon']}",
                     f"label={row['label']}", f"icon.color={row.get('icon_color', MUTED)}",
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


def refresh(details=False):
    if not PLAIN_PATH.fullmatch(str(PLUGIN)) or not os.access(CLONK, os.X_OK):
        return
    shown, rows = {"drawing": False}, card([], [], [])
    if clonk_running():
        try:
            busy, waiting, failed = sort_out(chat_list(), time.time())
        except Exception:
            return              # an odd answer leaves the badge as it was
        try:
            doing = json.loads(DOING_CACHE.read_text(encoding="utf-8"))
            doing = {k: plain(v)[:DOING_CHARS] for k, v in doing.items() if CHAT_ID.fullmatch(str(k))} \
                if isinstance(doing, dict) else {}
        except (OSError, ValueError, RecursionError, AttributeError):
            doing = {}
        if details or card_open():
            fresh = fetch_doing(waiting + failed + busy)
            if fresh != {k: doing.get(k) for k in fresh}:
                doing = fresh
                write_private(DOING_CACHE, json.dumps(doing))
        shown, rows = badge(busy, waiting), card(busy, waiting, failed, doing)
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
        now_args = gap_args(gap) + now_args
    old_rows = {k: v for k, v in previous.items() if k.startswith("agents.row")}
    row_now, row_tweens = render_rows(rows, old_rows)
    apply(now_args + style_args(rows, old_rows) + row_now, tweens + row_tweens, final_args(shown, rows, drawn))
    write_private(STATE, json.dumps(new))


def relayout(edge=None, previous=None, send=None, persist=True):
    """Only the spacer, right away, when the leftmost badge came or went
    (orbstack.sh sends badges_moved): no Clonk call, nothing else redrawn. Left
    to the 10 s refresh, the two pills sat 28pt apart, or 4pt, until then."""
    send = send or (lambda args: subprocess.run(["sketchybar", *args], timeout=5))
    if previous is None:
        try:
            previous = json.loads(STATE.read_text(encoding="utf-8"))
            previous = previous if isinstance(previous, dict) else {}
        except (OSError, ValueError, RecursionError):
            previous = {}
    edge = edge if edge is not None else leftmost_badge()
    if not edge:
        return previous
    gap = gap_width(*edge)
    if gap == previous.get("gap"):
        return previous
    send(gap_args(gap))
    updated = {**previous, "gap": gap}
    if persist:
        write_private(STATE, json.dumps(updated))
    return updated


def one_at_a_time(wait):
    """One run of this plugin at a time, so two refreshes never interleave their
    fades; a run that finds another under way waits up to `wait` seconds, then
    leaves it to that one. The lock lives as long as the process."""
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        handle = os.open(CACHE / "agents.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError:
        return True
    deadline = time.time() + wait
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.time() >= deadline:
                return False
            time.sleep(0.05)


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
        {"id": "aaaaaaaa-1", "godName": "Zeus", "name": "Deploy", "projectPath": "/x/api", "status": "working", "lastMessageAt": ms(5)},
        {"id": "bbbbbbbb-2", "godName": "Hera", "name": "Asks a question", "projectPath": "/x/ops", "status": "awaitingInput",
         "lastMessageAt": ms(240)},
        {"id": "bbbbbbbb-3", "godName": "Iris", "name": "Asks earlier", "projectPath": "/x/ops", "status": "awaitingInput",
         "lastMessageAt": ms(4000)},
        {"id": "cccccccc-3", "godName": "Ares", "name": "Done", "status": "idle", "lastMessageAt": ms(10)},
        {"id": "dddddddd-4", "godName": "Pan", "name": "Broke just now", "projectPath": "/x/web", "status": "errored", "lastMessageAt": ms(60)},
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
    doing = {"bbbbbbbb-3": "Asks which branch to deploy", "aaaaaaaa-1": "Running the tests"}
    rows = card(busy, waiting, failed, doing)
    seq = [(r.get("kind"), r.get("icon"), r.get("label")) for r in rows.values() if r.get("drawing")]
    expect(seq[0] == ("head", "OPS  \u00b7  2", ""), "the project with a waiting agent comes first, with a count")
    heads = [r for r in rows.values() if r.get("kind") == "head"]
    expect(all(h["icon_color"] in PROJECT_COLOURS for h in heads)
           and heads[0]["icon_color"] == project_colour("ops") and PINK not in PROJECT_COLOURS
           and RED not in PROJECT_COLOURS, "each project header in its own colour, never pink or red")
    names = ("kuro", "homelab", "macos", "personal", "website", "dotfiles")
    expect(len(set(project_colours(names).values())) == len(names), "no two projects in one card share a colour")
    expect(project_colours(names) == project_colours(reversed(names))
           and project_colour("Homelab") == project_colour("homelab"), "the same projects always get the same colours")
    expect(seq[1] == ("agent", "Iris \u00b7 Asks earlier", "waits 1 h 6 min")
           and seq[2] == ("doing", "Asks which branch to deploy", ""), "the longest wait first, with what it is doing")
    expect([s[2] for s in seq if s[0] == "agent"] == ["waits 1 h 6 min", "waits 4 min", "failed", "busy"],
           "inside and across projects: waiting, failed, busy")
    agent_rows = [r for r in rows.values() if r.get("kind") == "agent"]
    expect(agent_rows[0]["icon_color"] == TEXT and agent_rows[0]["color"] == PINK, "names bright, waiting pink")
    expect(all(r["click"].endswith(f"open '{c}'") for r, c in
               zip(agent_rows, ["bbbbbbbb-3", "bbbbbbbb-2", "dddddddd-4", "aaaaaaaa-1"])), "each agent opens its chat")
    expect(rows[f"agents.row{ROWS}"] == {"drawing": False}, "unused rows are hidden")
    many = card([(f"eeeeeeee-{i}", "Odin", "A very long chat title that will not fit in the name column", 0, f"p{i % 3}")
                 for i in range(20)], [], [])
    shown_rows = [r for r in many.values() if r.get("drawing")]
    expect(len(shown_rows) == ROWS and shown_rows[-1]["icon"].startswith("and ") and shown_rows[-1]["click"] == "",
           "past the slots, the last says how many more")
    expect(all(len(r["icon"]) <= AGENT_CHARS for r in shown_rows if r.get("kind") == "agent"), "titles cut to the column")
    expect(doing_line("## **Bezig** met `checks` op [repo](http://x)\nmeer") == "Bezig met checks op repo",
           "the doing line is plain text, first line only")
    expect(doing_line("") == "" and doing_line(None) == "", "nothing said: no doing line")
    styled = style_args(rows, {})
    expect(styled.count("--set") == sum(1 for r in rows.values() if r.get("drawing")) and "icon.width=410" in styled,
           "every new row gets its kind's font and width")
    expect(style_args(rows, rows) == [], "same kinds: no restyle")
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
    expect(gap_args(118) == ["--set", "agents_gap", "padding_left=118"] and "width" not in " ".join(gap_args(118)),
           "the spacer is padding, never a window over the badges that eats their clicks")
    sent = []
    state = relayout(edge=(8, 82), previous={"gap": 118, "agents": {"drawing": True}}, send=sent.append, persist=False)
    expect(sent == [gap_args(106)] and state["gap"] == 106, "OrbStack gone: the spacer follows at once")
    sent.clear()
    relayout(edge=(8, 82), previous={"gap": 106}, send=sent.append, persist=False)
    expect(sent == [], "nothing moved: nothing sent")
    expect(relayout(edge=False, previous={"gap": 118}, send=sent.append, persist=False) == {"gap": 118} and sent == [],
           "no badge to read: the spacer stays")
    expect(gap_width(8, 94) == 118 and gap_width(8, 82) == 106,
           "the spacer follows the leftmost badge: OrbStack's padding, or the capsule's when it is gone")
    expect(sort_out({"chats": 1}, now) == ([], [], []) and sort_out(None, now) == ([], [], []),
           "an odd list is no agents")
    return failures


def main(argv):
    if argv[1:] == ["--self-test"]:
        return 1 if self_test() else 0
    if argv[1:] in (["refresh"], ["refresh", "--details"]):
        if os.environ.get("SENDER") == "badges_moved":
            if one_at_a_time(2):
                relayout()
            return 0
        if one_at_a_time(0 if argv[1:] == ["refresh"] else 3):
            refresh(details=argv[1:] == ["refresh", "--details"])
        return 0
    if argv[1:] == ["jump"]:
        return jump()
    if len(argv) == 3 and argv[1] == "open":
        return open_chat(argv[2])
    print("usage: agents.py refresh | open <chat id> | jump | --self-test", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
