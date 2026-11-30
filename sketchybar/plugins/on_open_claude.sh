#!/bin/zsh

# Run by hoverwatch the moment the Claude card opens: a fresh reading, so the
# card does not show numbers up to five minutes old. The badge polls every 300s,
# which is right for a badge nobody is looking at and wrong for a card someone
# has just asked for.
#
# Not more often than every 30 seconds, whatever the clicking: the usage
# endpoint rate-limits hard (HTTP 429), and opening and closing the card a few
# times must not be what trips it. The card fills in place, row by row, without
# resizing: its rows are fixed width (see sketchybarrc).

# The account rows, when there are any (plugins/claude_accounts.py): a local
# call, so no rate limit to mind.
sketchybar --trigger claude_accounts 2>/dev/null

zmodload zsh/datetime
# When the usage last ran at all (both paths write it), not when it last
# succeeded: the account switcher's path never writes `last`.
TICK="$HOME/.cache/sketchybar/claude-usage/.tick"
tick=0
[[ -r "$TICK" ]] && tick=$(<"$TICK")
[[ "$tick" == <-> ]] && (( EPOCHSECONDS - tick < 30 )) && exit 0
# Through the item rather than straight at the script, so the reading carries
# the item's environment: the live account's usage when the switcher is on.
exec sketchybar --trigger claude_usage_now
