#!/bin/zsh

# AeroSpace's screen numbers and SketchyBar's, in one place. Sourced:
#
#   display_map                 "appkit sketchybar" lines for the screens now
#   display_of_appkit <n>       the SketchyBar display for AeroSpace's
#                               %{monitor-appkit-nsscreen-screens-id}
#   appkit_of_display <n>       the other way round
#
# They are not the same numbers (see assets/screenmap.swift): with three
# screens the bar drew one screen's workspace chips on another. The answer is
# kept until SketchyBar's list of displays changes, which a screen plugged in,
# taken out or rearranged always does, so most calls are one SketchyBar query.
# Unknown, either way, is the number itself: what the bar did before.

DISPLAY_MAP_DIR="${XDG_CACHE_HOME:-$HOME/.cache}/sketchybar/display-map"

display_map() {
  local assets="${CONFIG_DIR:-$HOME/.config/sketchybar}/assets" bar
  local helper="$assets/screenmap"
  bar=$(sketchybar --query displays 2>/dev/null)
  # While the bar is still loading (a reload) it answers no queries: the last
  # map is a better guess than the same numbers, which is what put the chips
  # on the wrong screen after every reload.
  if [[ "$bar" != \[* ]]; then
    [[ -r "$DISPLAY_MAP_DIR/map" ]] && print -r -- "$(<"$DISPLAY_MAP_DIR/map")"
    return 0
  fi
  if [[ -r "$DISPLAY_MAP_DIR/displays" && -r "$DISPLAY_MAP_DIR/map" && "$(<"$DISPLAY_MAP_DIR/displays")" == "$bar" ]]; then
    print -r -- "$(<"$DISPLAY_MAP_DIR/map")"
    return 0
  fi
  if [[ ! -x "$helper" || "$assets/screenmap.swift" -nt "$helper" ]]; then
    /usr/bin/xcrun swiftc -O "$assets/screenmap.swift" -o "$helper" 2>/dev/null || return 0
  fi
  mkdir -p "$DISPLAY_MAP_DIR"
  print -r -- "$bar" | "$helper" > "$DISPLAY_MAP_DIR/map.$$" 2>/dev/null || { rm -f "$DISPLAY_MAP_DIR/map.$$"; return 0; }
  mv -f "$DISPLAY_MAP_DIR/map.$$" "$DISPLAY_MAP_DIR/map"
  print -r -- "$bar" > "$DISPLAY_MAP_DIR/displays"
  print -r -- "$(<"$DISPLAY_MAP_DIR/map")"
}

display_of_appkit() {
  local line
  for line in "${(@f)$(display_map)}"; do
    [[ "${line%% *}" == "$1" ]] && { print -r -- "${line##* }"; return; }
  done
  print -r -- "$1"
}

appkit_of_display() {
  local line
  for line in "${(@f)$(display_map)}"; do
    [[ "${line##* }" == "$1" ]] && { print -r -- "${line%% *}"; return; }
  done
  print -r -- "$1"
}
