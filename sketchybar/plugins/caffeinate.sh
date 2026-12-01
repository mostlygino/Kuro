#!/bin/zsh

# Keep this Mac awake: a capsule at the left end of the badge pill.
#
#   caffeinate.sh               poll: draw the capsule and fill its card
#   caffeinate.sh toggle        the capsule's right-click and the card's first
#                               button: on if off, off if on (off ends lid-closed too)
#   caffeinate.sh lid           the card's second button: awake with the lid closed,
#                               on (keep-awake too) or off
#   caffeinate.sh --self-test   the battery and lid rules, on made-up readings
#
# The card, on hover, says how long the Mac has been kept awake and since
# when, with a name for the session that grows with it, and a row to switch it.
#
# On means two things, because one of them alone was not a promise this could
# make. `caffeinate -d -i` holds assertions against display and idle sleep. The
# screen saver, though, runs off its own idle timer, and whether it defers to a
# display assertion is not something macOS documents. So while the capsule is on,
# the screen saver's idle time is also set to never, and the old value is put
# back when it goes off. The value is saved to disk first, so a restart, a
# killed caffeinate or a reload can never leave the screen saver disabled: the
# next poll notices caffeinate is gone and restores it.
#
# An empty grey capsule when off, an amber and white one when on, the pill
# Amphetamine made the keep-awake icon, drawn by assets/capsulemark: switching
# on snaps its halves together and fills them, switching off drains it.
#
# Awake with the lid closed (KEEPAWAKE_LID=1 in local.sh, off by default) is
# a second promise caffeinate cannot make: closing the lid sleeps the Mac
# whatever assertions are held. Its colour is indigo, on the capsule and in the card. `pmset -a disablesleep 1` stops that, and it
# is root's, so the card's button runs the real command through sudo, which
# asks as sudo always does on this Mac (KEEPAWAKE_TAP_CARD names a program to
# show while it waits, a security-key card, say). Kuro installs no sudoers rule and
# keeps no secret; `sudo -n` is tried first, so an off-only rule you add
# (local.sh.example) lets the battery floor and Restore turn lid sleep back on
# with nobody there to tap. The capsule's amber half turns indigo while it holds.
#
# It is a setting that outlives everything, a reboot included, so it is never
# left behind: the file `lid` says Kuro turned it on (written before asking,
# removed when it is off), and every poll holds pmset to that. Kuro's lid on
# with keep-awake gone (a kill, a reboot) is turned off; a second ask that is
# not answered is not repeated, the card shows a button for it instead.
#
# The one automatic switch-off, with the lid feature on: on battery at
# KEEPAWAKE_MIN_BATTERY percent or less (20 unless local.sh says), both go off,
# keep-awake and lid-closed, with one notification. Charging, nothing does.
# No time limit: agents run as long as they need.

ASSETS="${CONFIG_DIR:-$HOME/.config/sketchybar}/assets"
RENDERER="$ASSETS/capsulemark"
CACHE_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/sketchybar/caffeinate"
PID_FILE="$CACHE_DIR/pid"
# The last session: when it started and when it ended, for the card while off.
LAST_SESSION="$CACHE_DIR/last-session"
DETAIL_FILE="$CACHE_DIR/detail"
# The screen saver's idle time from before the capsule went on, or "unset" when
# there was none, so it can be put back exactly.
SAVED_IDLE="$CACHE_DIR/screensaver-idle"

# Kuro turned `pmset disablesleep` on; see above.
LID_FILE="$CACHE_DIR/lid"
# An off that was asked for and not given (no tap): asked once, then a button.
LID_STUCK="$CACHE_DIR/lid-stuck"
SUDO_LOCK="$CACHE_DIR/sudo.lock"

ON_COLOR=0xffff9f0a
OFF_COLOR=0xff8e8e93
RED=0xffff453a
# Lid-closed's colour, on the capsule and in the card alike (assets/capsulemark).
LID_COLOR=0xff7d7aff

# Captured here: inside a function zsh's $0 is the function's name.
PLUGINS="${0:A:h}"

# --- The rules, pure: readings in, a decision out. ---------------------------

# pmset -g batt on stdin: "<percent> battery|ac", or nothing when unreadable.
battery_reading() {
  /usr/bin/awk '
    /drawing from .Battery Power./ { source = "battery" }
    /drawing from .AC Power./      { source = "ac" }
    /InternalBattery/ && match($0, /[0-9]+%/) { pct = substr($0, RSTART, RLENGTH - 1) }
    END { if (pct != "" && source != "") print pct, source }'
}

# What a poll does, from: keep-awake on (1/0), Kuro's lid on (1/0), pmset's
# SleepDisabled (1/0), the lid feature on (1/0), battery percent, its source
# (battery/ac/""), the floor. One of: both-off, lid-off, forget-lid, none.
lid_decision() {
  local awake=$1 mine=$2 disabled=$3 feature=$4 pct=$5 source=$6 floor=$7
  if [[ "$disabled" != [01] ]]; then
    # pmset did not answer: the battery floor still holds, the rest waits.
    disabled=$mine
  fi
  if (( feature )) && (( awake || mine )) && [[ "$source" == battery && "$pct" == <-> ]] && (( pct <= floor )); then
    print both-off
  elif (( mine && disabled && ! (awake && feature) )); then
    print lid-off            # Kuro's, and nothing to hold it for any more
  elif (( mine && ! disabled )); then
    print forget-lid         # turned off some other way: nothing left to undo
  else
    print none
  fi
}

if [[ "$1" == --self-test ]]; then
  failures=0
  expect() { [[ "$1" == "$2" ]] || { print -u2 "caffeinate: self-test failed: $3 (got $1)"; (( failures++ )); }; }
  expect "$(print "Now drawing from 'Battery Power'
 -InternalBattery-0 (id=1)	21%; discharging; 1:02 remaining present: true" | battery_reading)" "21 battery" "reads battery"
  expect "$(print "Now drawing from 'AC Power'
 -InternalBattery-0 (id=1)	15%; charging; 1:30 until full" | battery_reading)" "15 ac" "reads AC"
  expect "$(print "garbage" | battery_reading)" "" "nothing readable, nothing said"
  expect "$(lid_decision 1 1 1 1 21 battery 20)" none "21% on battery: both stay on"
  expect "$(lid_decision 1 1 1 1 20 battery 20)" both-off "20% on battery: both off"
  expect "$(lid_decision 1 0 0 1 20 battery 20)" both-off "20% on battery: keep-awake alone goes off too"
  expect "$(lid_decision 1 1 1 1 15 ac 20)" none "charging at 15%: stays on"
  expect "$(lid_decision 1 1 1 1 5 battery 4)" none "the floor is a setting"
  expect "$(lid_decision 1 1 1 0 10 battery 20)" lid-off "lid feature off: the old keep-awake, no battery rule, and Kuro's lid undone"
  expect "$(lid_decision 1 0 0 0 10 battery 20)" none "lid feature off: keep-awake is left alone at any battery"
  expect "$(lid_decision 0 1 1 1 80 battery 20)" lid-off "keep-awake gone, lid still off-limits to sleep: undone"
  expect "$(lid_decision 1 1 0 1 80 battery 20)" forget-lid "turned off outside Kuro: forgotten"
  expect "$(lid_decision 0 0 1 1 80 battery 20)" none "SleepDisabled someone else set: not Kuro's to touch"
  expect "$(lid_decision 1 1 1 1 80 '' 20)" none "no battery reading: nothing switched off"
  expect "$(lid_decision 1 1 unknown 1 80 battery 20)" none "pmset unanswered: Kuro's lid is not forgotten"
  expect "$(lid_decision 0 1 unknown 1 80 battery 20)" lid-off "pmset unanswered, keep-awake gone: still undone"
  expect "$(lid_decision 1 1 unknown 1 19 battery 20)" both-off "pmset unanswered: the battery floor still holds"
  expect "$(print "Now drawing from 'Battery Power'
 -InternalBattery-0 (id=1)	64%; discharging; present: true
 -SomeUPS (id=2)	9%; discharging" | battery_reading)" "64 battery" "the internal battery, not a UPS"
  # No time limit: the rule takes no clock, so a day-long session is the same as a minute.
  expect "$(lid_decision 1 1 1 1 90 battery 20)" none "hours on, battery fine: stays on"
  exit $(( failures > 0 ))
fi

source "${CONFIG_DIR:-$HOME/.config/sketchybar}/colors.sh"
source "$PLUGINS/motion.sh"
umask 077
mkdir -p "$CACHE_DIR" && chmod 700 "$CACHE_DIR"

LID_FEATURE=$([[ "$KEEPAWAKE_LID" == 1 ]] && print 1 || print 0)
FLOOR=${KEEPAWAKE_MIN_BATTERY:-20}
[[ "$FLOOR" == <-> ]] && (( FLOOR <= 100 )) || FLOOR=20

sleep_disabled() {
  local out
  out=$(/usr/bin/pmset -g 2>/dev/null | /usr/bin/awk '$1 == "SleepDisabled" { print $2 }')
  [[ "$out" == [01] ]] && print -r -- "$out" || print unknown
}

# One sudo ask at a time. The lock holds its owner's pid, so one left behind
# by a kill (a reload while sudo waited) is taken back rather than blocking
# every later ask: the owner is gone, or it is older than any ask can be.
lock_busy() {
  [[ -d "$SUDO_LOCK" ]] || return 1
  local owner age
  [[ -r "$SUDO_LOCK/pid" ]] && owner=$(<"$SUDO_LOCK/pid")
  age=$(( $(date +%s) - $(/usr/bin/stat -f %m "$SUDO_LOCK" 2>/dev/null || date +%s) ))
  if (( age > 120 )) || [[ "$owner" != <-> ]] || ! kill -0 "$owner" 2>/dev/null; then
    rm -rf "$SUDO_LOCK"
    return 1
  fi
  return 0
}

take_lock() {
  lock_busy && return 1
  /bin/mkdir "$SUDO_LOCK" 2>/dev/null || return 1
  print -r -- $$ > "$SUDO_LOCK/pid"
}

# Only ever our own lock. Set once, out here: in zsh an EXIT trap set inside a
# function runs when that function returns.
drop_lock() { [[ -r "$SUDO_LOCK/pid" && "$(<"$SUDO_LOCK/pid")" == $$ ]] && rm -rf "$SUDO_LOCK"; return 0; }
trap drop_lock EXIT
trap 'drop_lock; exit 1' INT TERM HUP

# pmset disablesleep 0|1 as root, the real command so sudo's prompt (and the
# tap card) names it. The lock is the caller's. `sudo -n` asks nothing: with
# no rule or fresh ticket it exits at once, before any PAM prompt.
set_lid() {
  local want=$1 state="" rc
  [[ "$want" == [01] ]] || return 1
  /usr/bin/sudo -n /usr/bin/pmset -a disablesleep "$want" </dev/null >/dev/null 2>&1 && return 0
  if [[ -n "$KEEPAWAKE_TAP_CARD" && -x "$KEEPAWAKE_TAP_CARD" ]]; then
    state=$(/usr/bin/mktemp -t kuro-tap) && print touch > "$state"
    "$KEEPAWAKE_TAP_CARD" --state "$state" --pid $$ --what sudo \
      --detail "/usr/bin/pmset -a disablesleep $want" --action "${TAP_REASON:-for sudo}" \
      --done "sudo approved" --failed "sudo denied" </dev/null >/dev/null 2>&1 &!
  fi
  /usr/bin/sudo /usr/bin/pmset -a disablesleep "$want" </dev/null >/dev/null 2>&1
  rc=$?
  if [[ -n "$state" ]]; then
    (( rc == 0 )) && print ok > "$state" || print 'fail:No tap in time' > "$state"
    { sleep 1; rm -f "$state"; } &!
  fi
  return $rc
}

# 0 done, 1 refused (no tap), 2 another ask is already waiting: nothing touched.
lid_on() {
  take_lock || return 2
  : > "$LID_FILE"                      # intent first, inside the lock: a crash mid-ask is still undone
  rm -f "$LID_STUCK"
  if set_lid 1; then : > "$LID_FILE"; drop_lock; return 0; fi
  rm -f "$LID_FILE"; drop_lock; return 1
}

lid_off() {
  take_lock || return 2
  if set_lid 0; then rm -f "$LID_FILE" "$LID_STUCK"; drop_lock; return 0; fi
  : > "$LID_STUCK"; drop_lock; return 1
}

# Our caffeinate, and only ours: the pid must still be a caffeinate process.
running() {
  local pid
  [[ -r "$PID_FILE" ]] || return 1
  pid=$(<"$PID_FILE")
  [[ "$pid" == <-> ]] && [[ "$(ps -p "$pid" -o comm= 2>/dev/null)" == *caffeinate ]]
}

screensaver_off() {
  if [[ ! -e "$SAVED_IDLE" ]]; then
    defaults -currentHost read com.apple.screensaver idleTime > "$SAVED_IDLE" 2>/dev/null \
      || print -r -- unset > "$SAVED_IDLE"
  fi
  defaults -currentHost write com.apple.screensaver idleTime -int 0
}

screensaver_restore() {
  [[ -e "$SAVED_IDLE" ]] || return 0
  local saved=$(<"$SAVED_IDLE")
  if [[ "$saved" == <-> ]]; then
    defaults -currentHost write com.apple.screensaver idleTime -int "$saved"
  else
    defaults -currentHost delete com.apple.screensaver idleTime 2>/dev/null
  fi
  rm -f "$SAVED_IDLE"
}

render_mark() {
  case "$1" in
    still) "$RENDERER" --state "$2" --out "$3" ;;
    transition) "$RENDERER" --state "$2" --from-state "$4" --transition "$3" ;;
  esac
}

awake_off() {
  print -r -- "$(/usr/bin/stat -f %m "$PID_FILE") $(date +%s)" > "$LAST_SESSION"
  kill "$(<"$PID_FILE")" 2>/dev/null
  rm -f "$PID_FILE"
  screensaver_restore
}

awake_on() {
  screensaver_off
  /usr/bin/caffeinate -d -i >/dev/null 2>&1 &!
  print -r -- "$!" > "$PID_FILE"
}

case "$1" in
  toggle)
    if running; then
      awake_off
      [[ -e "$LID_FILE" ]] && lid_off      # keep-awake off takes lid-closed with it (busy: the poll does it)
    else
      awake_on
    fi
    ;;
  lid)
    if [[ -e "$LID_FILE" || -e "$LID_STUCK" ]]; then
      lid_off                              # off is always allowed, feature or not
    elif (( ! LID_FEATURE )); then
      exit 0
    elif lid_on; then
      running || awake_on                  # lid-closed is keep-awake and more
    fi
    ;;
esac

if [[ ! -x "$RENDERER" || "$ASSETS/capsulemark.swift" -nt "$RENDERER" ]]; then
  /usr/bin/xcrun swiftc -O "$ASSETS/capsulemark.swift" -o "$RENDERER" 2>/dev/null || exit 0
  motion_purge "$CACHE_DIR"
fi

# The pid file is written the moment caffeinate starts, so its age is how long
# the Mac has been kept awake.
session_name() {
  local minutes=$(( $1 / 60 ))
  if (( minutes < 15 )); then print -r -- "Just taken"
  elif (( minutes < 60 )); then print -r -- "Kicking in"
  elif (( minutes < 180 )); then print -r -- "Wide awake"
  elif (( minutes < 480 )); then print -r -- "Long haul"
  else print -r -- "All-nighter"; fi
}

duration() {
  /usr/bin/python3 "$PLUGINS/since.py" ago "$1"
}

# 08:12 today, Mon 08:12 on an earlier day, the same as since.py.
clock() {
  if [[ "$(date -r "$1" +%Y%m%d)" == "$(date +%Y%m%d)" ]]; then date -r "$1" +%H:%M
  else date -r "$1" '+%a %H:%M'; fi
}

# The lid row: what lid-closed is doing and its button. Drawn only with the
# feature on, or while Kuro still has something of its own to undo.
lid_row() {
  local tab=$'\t'
  if [[ -e "$LID_STUCK" ]]; then
    print -r -- "caffeinate.lid${tab}Lid sleep is still off${tab}Restore${tab}$RED${tab}button"
  elif (( ! LID_FEATURE )); then
    return
  elif [[ -e "$LID_FILE" ]]; then
    print -r -- "caffeinate.lid${tab}Turns off at ${FLOOR}% battery${tab}Turn off${tab}$LID_COLOR${tab}button"
  else
    print -r -- "caffeinate.lid${tab}Also with the lid closed${tab}Turn on${tab}$LID_COLOR${tab}button"
  fi
}

card() {
  local tab=$'\t' lid
  lid=$(lid_row)
  sketchybar --set caffeinate.lid drawing=$([[ -n "$lid" ]] && print on || print off)
  if [[ "$1" == on ]]; then
    local started=$(/usr/bin/stat -f %m "$PID_FILE") elapsed
    elapsed=$(( $(date +%s) - started ))
    local held=$([[ -e "$LID_FILE" && "$(sleep_disabled)" == 1 ]] && print 1)
    print -r -- "caffeinate.state${tab}$(session_name $elapsed)${held:+  ·  lid closed}${tab}awake $(duration $elapsed)${tab}$([[ -n $held ]] && print $LID_COLOR || print $ON_COLOR)
caffeinate.since${tab}Since${tab}$(clock "$started")
caffeinate.screen${tab}Screen saver${tab}held off
caffeinate.toggle${tab}Awake${tab}Let it sleep${tab}0xffff453a${tab}button${lid:+
$lid}" > "$DETAIL_FILE"
    sketchybar --set caffeinate.since drawing=on --set caffeinate.screen drawing=on
  else
    local began ended
    [[ -r "$LAST_SESSION" ]] && read -r began ended < "$LAST_SESSION"
    if [[ "$began" == <-> && "$ended" == <-> ]]; then
      # The last cup, so decaf still says something: how long it kept the
      # Mac up, and when it was put down.
      print -r -- "caffeinate.state${tab}Off${tab}sleeps as usual${tab}$OFF_COLOR
caffeinate.since${tab}Last session${tab}$(duration $(( ended - began ))), till $(clock "$ended")${tab}$OFF_COLOR
caffeinate.toggle${tab}Awake${tab}Keep awake${tab}$ON_COLOR${tab}button${lid:+
$lid}" > "$DETAIL_FILE"
      sketchybar --set caffeinate.since drawing=on --set caffeinate.screen drawing=off
    else
      print -r -- "caffeinate.state${tab}Off${tab}sleeps as usual${tab}$OFF_COLOR
caffeinate.toggle${tab}Awake${tab}Keep awake${tab}$ON_COLOR${tab}button${lid:+
$lid}" > "$DETAIL_FILE"
      sketchybar --set caffeinate.since drawing=off --set caffeinate.screen drawing=off
    fi
  fi
  "$PLUGINS/popup_rows.sh" "$DETAIL_FILE"
}

# Hold pmset to Kuro's own state, and the battery floor, on every poll. While
# an ask waits (the lock), the lid is left to it; keep-awake still goes at the floor.
awake=$(running && print 1 || print 0)
mine=$([[ -e "$LID_FILE" ]] && print 1 || print 0)
disabled=$(sleep_disabled)
busy=$(lock_busy && print 1 || print 0)
read -r pct source <<< "$(/usr/bin/pmset -g batt 2>/dev/null | battery_reading)"
case "$(lid_decision "$awake" "$mine" "$disabled" "$LID_FEATURE" "$pct" "$source" "$FLOOR")" in
  both-off)
    said=""
    (( awake )) && { awake_off; said="Keep-awake is off"; }
    # The lid's off asks for a tap: once, then again every 10 minutes while the
    # battery stays low, never every poll.
    if (( mine && ! busy )) && [[ ! -e "$LID_STUCK" || -n "$(/usr/bin/find "$LID_STUCK" -mmin +10 2>/dev/null)" ]]; then
      if TAP_REASON="battery at ${pct}%" lid_off; then
        said="Keep-awake and lid-closed awake are off"
      else
        said="Lid-closed awake is still on: tap Restore in the keep-awake card"
      fi
    fi
    [[ -n "$said" ]] && /usr/bin/osascript -e "display notification \"$said. Battery at ${pct}%.\" with title \"Kuro\"" >/dev/null 2>&1
    ;;
  lid-off)
    # Once: an ask nobody answers is not repeated every 10 s; the card has a button.
    (( busy )) || [[ -e "$LID_STUCK" ]] || TAP_REASON="Kuro left it on" lid_off
    ;;
  forget-lid) (( busy )) || rm -f "$LID_FILE" "$LID_STUCK" ;;
esac
[[ "$(sleep_disabled)" == 0 ]] && rm -f "$LID_STUCK"

if running; then
  # The laptop only once pmset holds it: not while the ask is still waiting.
  motion_show caffeinate $([[ -e "$LID_FILE" && "$(sleep_disabled)" == 1 ]] && print lid || print on) render_mark "$CACHE_DIR"
  card on
else
  # Gone without being switched off, a reboot or a kill: undo what on did.
  rm -f "$PID_FILE"
  screensaver_restore
  motion_show caffeinate off render_mark "$CACHE_DIR"
  card off
fi
