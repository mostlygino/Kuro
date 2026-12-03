#!/bin/zsh

# Builds ~/.aerospace.toml from Kuro's aerospace.toml and your own additions,
# checks it with AeroSpace, and reloads.
#
#   scripts/kuro-apply.sh            build, check, reload; errors on stdout
#   scripts/kuro-apply.sh --notify   the same, errors as a notification (⌥⌘C)
#   scripts/kuro-apply.sh --check    build and check only, then put back what was there
#
# Your additions live in ~/.config/kuro/aerospace.local.toml, out of the
# repository. TOML lets a table be written only once, so the file cannot simply
# be appended: plain `key = 'command'` lines before its first [table] go into
# the main mode, at the `# kuro:local-bindings` line, and its tables go at the
# end. The result is ~/.config/kuro/aerospace.toml, and ~/.aerospace.toml links
# to it. A result AeroSpace rejects is rolled back to the last good one.
#
# Window gaps are a special case of the same problem: [gaps] already lives in
# the repository's aerospace.toml, so it cannot be written a second time from
# the local file. Instead the Kuro app leaves the sizes it chose in
# ~/.config/kuro/gaps (outer=.. inner=..), and this shifts the repository's own
# [gaps] values by the difference from their defaults. The per-monitor top gap
# and its fixed bar/notch offset ride along with the outer value and are never
# rewritten by hand, so the one place that defines the gaps stays the base file.
#
# The workspace-to-monitor-force-assignment is written for the screens connected
# now, the same split the bar uses (sketchybar/plugins/screen_split.sh), each
# number pinned to its screen's id with 'main' as the fallback. The base file's
# own section is only the default for when AeroSpace is not running to ask.
# The bar runs this again whenever the set of screens changes; a result the
# same as what is there is left alone, without a reload.

set -u
REPO="${0:A:h:h}"
BASE="$REPO/aerospace.toml"
KURO="${XDG_CONFIG_HOME:-$HOME/.config}/kuro"
LOCAL="$KURO/aerospace.local.toml"
GAPS="$KURO/gaps"
OUT="$KURO/aerospace.toml"
LINK="$HOME/.aerospace.toml"
AEROSPACE=/opt/homebrew/bin/aerospace
MARKER='# kuro:local-bindings'
mode=apply
[[ "${1:-}" == --notify ]] && mode=notify
[[ "${1:-}" == --check ]] && mode=check

say() {
  if [[ "$mode" == notify ]]; then
    /usr/bin/osascript -e 'on run argv' -e 'display notification (item 2 of argv) with title (item 1 of argv)' \
      -e 'end run' -- "Kuro" "$1" >/dev/null 2>&1
  else
    print -r -- "kuro-apply: $1"
  fi
}

[[ -r "$BASE" ]] || { say "no aerospace.toml in $REPO"; exit 1; }
/usr/bin/grep -qxF "$MARKER" "$BASE" || { say "aerospace.toml has lost its '$MARKER' line"; exit 1; }
mkdir -p "$KURO"

# Adds a signed amount to every integer on one gap line, never below zero, so
# `outer.top = [{ monitor.'built-in' = 46 }, 84]` moves both of its numbers at
# once. Monitor names in [gaps] carry no digits ('built-in'), so only the gap
# sizes are touched.
adjust_gaps() { /usr/bin/perl -pe "s/(\\d+)/my \$n=\$1+($1); \$n<0?0:\$n/ge"; }

# How far the app moved the gaps from the base file's own defaults. An absent
# or malformed ~/.config/kuro/gaps leaves the base values exactly as they are.
gaps_outer="" gaps_inner=""
if [[ -r "$GAPS" ]]; then
  while IFS='=' read -r gk gv; do
    gv="${gv//[[:space:]]/}"
    case "$gk" in
      outer) [[ "$gv" == <-> ]] && gaps_outer="$gv" ;;
      inner) [[ "$gv" == <-> ]] && gaps_inner="$gv" ;;
    esac
  done < "$GAPS"
fi
base_outer=$(/usr/bin/grep -E '^[[:space:]]*outer\.left' "$BASE" | /usr/bin/grep -oE '[0-9]+' | head -1)
base_inner=$(/usr/bin/grep -E '^[[:space:]]*inner\.horizontal' "$BASE" | /usr/bin/grep -oE '[0-9]+' | head -1)
outer_delta=0 inner_delta=0
[[ -n "$gaps_outer" && -n "$base_outer" ]] && outer_delta=$(( gaps_outer - base_outer ))
[[ -n "$gaps_inner" && -n "$base_inner" ]] && inner_delta=$(( gaps_inner - base_inner ))
# The top gap holds the bar as well as the margin (84 = the bar's 48 + 36), so
# it only ever grows: shrinking it with outer would slide windows under the bar.
top_delta=$(( outer_delta > 0 ? outer_delta : 0 ))

# The force-assignment for the screens connected now: "N = [id, 'main']" lines,
# or nothing when AeroSpace cannot be asked (the base section then stays).
# Screen ids are AeroSpace's monitor-id, which counts left to right like the
# numbers this section takes.
force_lines=()
if pgrep -xq AeroSpace; then
  source "$REPO/sketchybar/plugins/screen_split.sh"
  main="" others=()
  for monitor in "${(@f)$("$AEROSPACE" list-monitors --format '%{monitor-id}|%{monitor-is-main}' 2>/dev/null)}"; do
    [[ "${monitor%%|*}" == <-> ]] || continue
    if [[ "${monitor##*|}" == true ]]; then main="${monitor%%|*}"; else others+=("${monitor%%|*}"); fi
  done
  if [[ -n "$main" ]]; then
    for pair in "${(@f)$(screen_split "$main" "${(@on)others}")}"; do
      if [[ "${pair##* }" == "$main" ]]; then force_lines+=("${pair%% *} = 'main'")
      else force_lines+=("${pair%% *} = [${pair##* }, 'main']"); fi
    done
  fi
fi

bindings=() tables=()
if [[ -r "$LOCAL" ]]; then
  in_tables=false
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ "$line" == \[* ]] && in_tables=true
    if [[ "$in_tables" == true ]]; then tables+=("$line"); else bindings+=("$line"); fi
  done < "$LOCAL"
fi

new="$OUT.new.$$"
{
  in_gaps=false in_force=false
  while IFS= read -r line || [[ -n "$line" ]]; do
    # The base file's force-assignment lines give way to the live screens' ones.
    if [[ "$in_force" == true ]]; then
      [[ "$line" == <->\ =* ]] && continue
      in_force=false
    fi
    # Inside [gaps], shift the outer and inner lines by the app's amounts.
    if [[ "$line" == "[gaps]" ]]; then
      in_gaps=true
    elif [[ "$line" == \[* ]]; then
      in_gaps=false
    fi
    if [[ "$in_gaps" == true ]]; then
      case "$line" in
        outer.top*) (( top_delta != 0 )) && line=$(print -r -- "$line" | adjust_gaps $top_delta) ;;
        outer.*) (( outer_delta != 0 )) && line=$(print -r -- "$line" | adjust_gaps $outer_delta) ;;
        inner.*) (( inner_delta != 0 )) && line=$(print -r -- "$line" | adjust_gaps $inner_delta) ;;
      esac
    fi
    print -r -- "$line"
    if [[ "$line" == "[workspace-to-monitor-force-assignment]" && ${#force_lines} -gt 0 ]]; then
      in_force=true
      print -rl -- "${force_lines[@]}"
    fi
    if [[ "$line" == "$MARKER" && ${#bindings} -gt 0 ]]; then
      print -r -- "# --- From $LOCAL ---"
      print -rl -- "${bindings[@]}"
    fi
  done < "$BASE"
  if (( ${#tables} )); then
    print -r -- ""
    print -r -- "# --- From $LOCAL ---"
    print -rl -- "${tables[@]}"
  fi
} > "$new"

# The link moves to the generated file once; a ~/.aerospace.toml that is not a
# link to it (the repository's own file, as install.sh used to make) is kept aside.
if [[ ! -L "$LINK" || "$(readlink "$LINK")" != "$OUT" ]]; then
  [[ -e "$LINK" && ! -L "$LINK" ]] && mv "$LINK" "$LINK.backup-$(date +%Y%m%d-%H%M%S)"
  ln -sfn "$OUT" "$LINK"
fi

# Nothing new: no reload. The bar asks after every screen change, and a reload
# for a config that did not change is a needless jolt to AeroSpace.
if [[ -e "$OUT" ]] && /usr/bin/cmp -s "$new" "$OUT"; then
  rm -f "$new"
  say "$([[ "$mode" == check ]] && print fine || print unchanged)"
  exit 0
fi

previous=""
[[ -e "$OUT" ]] && { previous="$OUT.previous"; cp -p "$OUT" "$previous"; }
mv "$new" "$OUT"

if ! pgrep -xq AeroSpace; then
  [[ "$mode" == check ]] && { [[ -n "$previous" ]] && mv "$previous" "$OUT"; }
  say "written; AeroSpace is not running, so it was not checked"
  exit 0
fi

report=$("$AEROSPACE" reload-config --no-gui --dry-run 2>&1)
if [[ $? -ne 0 ]]; then
  [[ -n "$previous" ]] && mv "$previous" "$OUT"
  say "not applied, AeroSpace says: ${report//$'\n'/ }"
  exit 1
fi
if [[ "$mode" == check ]]; then
  [[ -n "$previous" ]] && mv "$previous" "$OUT"
  say "fine"
  exit 0
fi
[[ -n "$previous" ]] && rm -f "$previous"
"$AEROSPACE" reload-config --no-gui >/dev/null 2>&1
[[ "$mode" == notify ]] || say "applied"
exit 0
