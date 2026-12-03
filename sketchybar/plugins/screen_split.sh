#!/bin/zsh

# Which screen each of the ten workspaces belongs to, in one place.
#
#   source screen_split.sh; screen_split <monitor id>...   "ws id" lines, ids main first
#   screen_split.sh --self-test
#
# The screens share the ten out in the order given (the main screen first, the
# rest left to right), as evenly as ten will go: one screen holds all ten, two
# 1-5 and 6-10, three 1-4, 5-7 and 8-10, four 1-3, 4-6, 7-8 and 9-10. So a
# workspace number always means the same screen.
#
# Used by the bar (aerospace_sync.sh, which moves workspaces home) and by
# scripts/kuro-apply.sh, which writes the same split into AeroSpace's
# workspace-to-monitor-force-assignment for the screens connected now. That
# section was fixed until 2026-12-03, 1-5 'main' and 6-10 'secondary', and
# AeroSpace's 'secondary' only exists with exactly two screens: with three,
# 6-10 fell back to main, both other screens were refused every number of
# their own and showed workspaces with no chip (11, 12) all day.

screen_split() {
  local n=$# base extra i k size ws=1
  (( n )) || return 0
  base=$(( 10 / n )) extra=$(( 10 % n ))
  for (( i = 1; i <= n; i++ )); do
    size=$(( base + (i <= extra ? 1 : 0) ))
    for (( k = 0; k < size && ws <= 10; k++ )); do print -r -- "$ws ${@[$i]}"; (( ws++ )); done
  done
}

[[ "$ZSH_EVAL_CONTEXT" == *:file* ]] && return 0   # sourced: the function only

if [[ "$1" == --self-test ]]; then
  failures=0
  expect() { [[ "$1" == "$2" ]] || { print -u2 "screen_split: self-test failed: $3 (got: $1)"; (( failures++ )); }; }
  join() { screen_split "$@" | /usr/bin/awk '{ a[$2] = a[$2] (a[$2] ? "," : "") $1 } END { for (k in a) print k ":" a[k] }' | sort | tr '\n' ' '; }
  expect "$(join 1)" "1:1,2,3,4,5,6,7,8,9,10 " "one screen holds all ten"
  expect "$(join 1 2)" "1:1,2,3,4,5 2:6,7,8,9,10 " "two: 1-5 and 6-10"
  expect "$(join 1 2 3)" "1:1,2,3,4 2:5,6,7 3:8,9,10 " "three: 1-4, 5-7, 8-10"
  expect "$(join 2 1 3)" "1:5,6,7 2:1,2,3,4 3:8,9,10 " "the main screen first, wherever it sits"
  expect "$(join 1 2 3 4)" "1:1,2,3 2:4,5,6 3:7,8 4:9,10 " "four: 1-3, 4-6, 7-8, 9-10"
  expect "$(screen_split | wc -l | tr -d ' ')" "0" "no screens, nothing"
  exit $(( failures > 0 ))
fi
