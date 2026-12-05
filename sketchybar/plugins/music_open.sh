#!/bin/zsh

# Your music service, from a click on the Now Playing disc (MUSIC_URL).
#
#   music_open.sh <https url>          bring it up
#   music_open.sh --which <https url>  say which tab that would be, and touch nothing
#
# In Dia, a tab already on that site is brought forward instead of a new one
# being opened: the pinned one first, then the first one found (2026-12-05,
# Spotify on the web living in a pinned tab). Only when there is none, or Dia is
# not running, does the address open, with the system's own `open` (never the
# agent wrapper in ~/.local/bin). Always from your own click, so Dia coming to
# the front is the point.

which=false
[[ "$1" == --which ]] && { which=true; shift; }
url="$1"
# The same rule sketchybarrc applies before baking MUSIC_URL into a click.
[[ "$url" =~ '^https://[A-Za-z0-9._~:/?#=&%+-]+$' ]] || exit 0
host="${${url#https://}%%/*}"

picked=""
if /usr/bin/pgrep -xq Dia; then
  # The host goes in as an argument, never into the script text.
  picked=$(/usr/bin/osascript - "$host" "$which" <<'APPLESCRIPT' 2>/dev/null
on run argv
  set prefix to "https://" & (item 1 of argv)
  set dryRun to (item 2 of argv) is "true"
  tell application id "company.thebrowser.dia"
    set best to missing value
    set bestName to ""
    repeat with w in windows
      repeat with t in tabs of w
        if (URL of t) starts with prefix then
          if isPinned of t then
            if not dryRun then
              focus t
              activate
            end if
            return "pinned"
          end if
          if best is missing value then
            set best to t
            set bestName to "tab"
          end if
        end if
      end repeat
    end repeat
    if best is not missing value then
      if not dryRun then
        focus best
        activate
      end if
      return bestName
    end if
  end tell
  return ""
end run
APPLESCRIPT
)
fi

if [[ "$which" == true ]]; then
  print -r -- "${picked:-open $url}"
  exit 0
fi
[[ -n "$picked" ]] || /usr/bin/open "$url"
