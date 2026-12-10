#!/bin/zsh

# The spacing chain of the badge pill, in one place.
#
#   source badge_chain.sh          sketchybarrc: BADGE_ORDER, the ink margins and badge_chain()
#   badge_chain.sh apply [hidden]  lay the chain out again, the named badges left out
#   badge_chain.sh --self-test     the chain with OrbStack shown and hidden
#
# Each badge's padding_right leaves ITEM_GAP of clear desktop between its ink
# and its right neighbour's, so it is the neighbour's plus the gap less the two
# margins that face each other: it builds from the right edge. The rightmost
# carries the pill's inset; every badge's padding_left is the inset less its
# left margin, which only shows on whichever one is leftmost.
#
# The neighbour is the nearest badge that is *drawn*. The chain was worked out
# once, when the bar loaded, as if every badge were showing; OrbStack hides
# itself while nothing runs, and then the crown to its left kept the padding
# meant for a neighbour that was gone: 26pt from the capsule instead of 16
# (2026-12-01). orbstack.sh runs `apply`, with `orbstack` while hidden, when it
# shows or hides. A badge that
# is hidden still gets the padding it will need when it comes back, measured
# from the drawn badges to its right; only the badges to its left move.
# ponytail: only OrbStack calls apply; the other badges hide only when their
# hardware or tool is missing, which holds from the first poll on.

BADGE_ORDER=(pim orbstack caffeinate vitals claude tailscale wifi battery)
BADGE_INSET=10
# Where each mark's ink sits in its box, left and right, in points: the battery
# ring, the burst and the Wi-Fi dots (a 26pt box, the rest are 18) run edge to
# edge, the drawn shield from 2 to 16, the ghost 1pt in from the left and 2 from
# the right, the capsule 2 and 1, the orb 2 and 2, the crown 1 and 1 (its jewels). Measured on the
# bar rather than computed, because antialiased edges read differently at this size.
typeset -gA INK_L INK_R PAD_L PAD_R
INK_L=(pim 1 orbstack 2 caffeinate 2 vitals 1 claude 0 tailscale 2 wifi 0 battery 0)
INK_R=(pim 1 orbstack 2 caffeinate 1 vitals 2 claude 0 tailscale 2 wifi 0 battery 0)

# badge_chain "<badges on>" "<badges drawn>": fills PAD_L and PAD_R for every
# badge that is on, the gaps measured between the drawn ones.
badge_chain() {
  local on=" $1 " drawn=" $2 " prev="" b i
  PAD_L=() PAD_R=()
  for (( i = ${#BADGE_ORDER}; i >= 1; i-- )); do
    b=${BADGE_ORDER[$i]}
    [[ "$on" == *" $b "* ]] || continue
    if [[ -z "$prev" ]]; then PAD_R[$b]=$(( BADGE_INSET - INK_R[$b] ))
    else PAD_R[$b]=$(( PAD_R[$prev] + ITEM_GAP - INK_R[$b] - INK_L[$prev] )); fi
    PAD_L[$b]=$(( BADGE_INSET - INK_L[$b] ))
    [[ "$drawn" == *" $b "* ]] && prev=$b
  done
  return 0
}

# chain_diff "<item pl pr lines wanted>" "<item pl pr lines live>": the wanted
# lines the bar does not show. An item missing from the live lines counts as
# differing.
chain_diff() {
  local -A live
  local line
  for line in ${(f)2}; do live[${line%% *}]=${line#* }; done
  for line in ${(f)1}; do
    [[ "${live[${line%% *}]:-}" == "${line#* }" ]] || print -r -- "$line"
  done
}

# live_chain item...: "item padding_left padding_right" as the bar has them now.
live_chain() {
  local b
  for b in "$@"; do
    sketchybar --query "$b" 2>/dev/null | /usr/bin/python3 -I -c '
import json, sys
try:
    g = json.load(sys.stdin)["geometry"]
    print(sys.argv[1], int(g["padding_left"]), int(g["padding_right"]))
except Exception:
    pass
' "$b"
  done
}

[[ "$ZSH_EVAL_CONTEXT" == *:file* ]] && return 0   # sourced: the definitions only

source "${CONFIG_DIR:-$HOME/.config/sketchybar}/colors.sh"

case "$1" in
  apply)
    # badge_chain.sh apply [hidden badge ...]: on is what exists on the bar (a
    # badge that is off was never made); every one of them counts as drawn but
    # the ones named. Named rather than read off the bar: while it loads, badges
    # are still hidden waiting for their first poll, and a chain laid out over
    # those put the badges on top of each other.
    shift
    on=$(sketchybar --query bar | /usr/bin/python3 -c '
import json, sys
try:
    items = set(json.load(sys.stdin).get("items", []))
except ValueError:
    sys.exit(0)
print(" ".join(n for n in sys.argv[1:] if n in items))
' "${BADGE_ORDER[@]}")
    [[ -n "$on" ]] || exit 0
    # One at a time: two applies overtaking each other left the crown with the
    # other one's spacing (2026-12-10). A held lock is left to its holder; the
    # next poll (5 s) applies again anyway.
    lock="${TMPDIR:-/tmp}/kuro-badge-chain.lock"
    if ! /bin/mkdir "$lock" 2>/dev/null; then
      [[ -n "$(/usr/bin/find "$lock" -maxdepth 0 -mmin +1 2>/dev/null)" ]] || exit 0
      rm -rf "$lock"; /bin/mkdir "$lock" 2>/dev/null || exit 0
    fi
    trap 'rm -rf "$lock"' EXIT
    drawn=" $on "
    for b in "$@"; do drawn=${drawn// $b / }; done
    badge_chain "$on" "$drawn"
    target=()
    for b in ${=on}; do target+=("$b ${PAD_L[$b]} ${PAD_R[$b]}"); done
    # Only what the bar does not already show: this runs on every OrbStack
    # poll, and an unchanged chain sends nothing.
    args=()
    for line in ${(f)"$(chain_diff "${(F)target}" "$(live_chain ${=on})")"}; do
      set -- ${=line}
      args+=(--set "$1" padding_left="$2" padding_right="$3")
    done
    (( ${#args} )) && sketchybar "${args[@]}"
    ;;
  --self-test)
    failures=0
    expect() { (( $1 )) || { print -u2 "badge_chain: self-test failed: $2"; (( failures++ )); }; }
    all="pim orbstack caffeinate vitals claude tailscale wifi battery"
    gap() { print $(( PAD_R[$1] - PAD_R[$2] + INK_R[$1] + INK_L[$2] )); }   # ink to ink, left to right
    badge_chain "$all" "$all"
    expect "$(gap pim orbstack) == ITEM_GAP && $(gap orbstack caffeinate) == ITEM_GAP" "OrbStack shown: crown, orb and capsule ITEM_GAP apart"
    shown_pim_l=${PAD_L[pim]}
    badge_chain "$all" "${all/orbstack /}"
    expect "$(gap pim caffeinate) == ITEM_GAP" "OrbStack hidden: the crown sits ITEM_GAP from the capsule"
    expect "PAD_L[pim] == shown_pim_l && PAD_L[pim] + INK_L[pim] == BADGE_INSET" "the crown keeps the pill's inset either way"
    expect "$(gap orbstack caffeinate) == ITEM_GAP" "a hidden badge keeps the padding it needs when it shows"
    expect "PAD_R[battery] + INK_R[battery] == BADGE_INSET" "the rightmost carries the inset"
    # The crown left with OrbStack's hidden spacing while OrbStack shows
    # (measured 2026-12-10: padding_right 95 instead of 107) is found and put
    # right; a chain that is already right sends nothing.
    badge_chain "$all" "$all"
    want=$(for b in pim orbstack caffeinate; do print -r -- "$b ${PAD_L[$b]} ${PAD_R[$b]}"; done)
    stale=$(print -r -- "$want" | sed "s/^pim ${PAD_L[pim]} ${PAD_R[pim]}\$/pim ${PAD_L[pim]} $(( PAD_R[pim] - 12 ))/")
    [[ "$(chain_diff "$want" "$stale")" == "pim ${PAD_L[pim]} ${PAD_R[pim]}" ]] \
      || { print -u2 "badge_chain: self-test failed: a crown left with stale spacing is put right"; (( failures++ )); }
    [[ -z "$(chain_diff "$want" "$want")" ]] || { print -u2 "badge_chain: self-test failed: a right chain sends nothing"; (( failures++ )); }
    [[ -n "$(chain_diff "$want" "")" ]] || { print -u2 "badge_chain: self-test failed: an unreadable bar is applied, not trusted"; (( failures++ )); }
    badge_chain "caffeinate vitals battery" "caffeinate vitals battery"
    expect "$(gap vitals battery) == ITEM_GAP && ${+PAD_R[pim]} == 0" "a badge that is off takes no place"
    exit $(( failures > 0 ))
    ;;
  *)
    print -u2 "usage: badge_chain.sh apply | --self-test"
    exit 2
    ;;
esac
