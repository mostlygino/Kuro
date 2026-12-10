#!/bin/zsh

# Called by assets/menubarwatch as `menubar_reveal.sh on <strip-height>` when the
# native menu bar reveals, and `off` when it hides again.
#
#   menubar_reveal.sh --self-test   every item sketchybarrc puts on the bar is
#                                   accounted for below (no bar needed)
#
# Both pills sit exactly under the menu bar's own content, the left one beneath
# the Apple and app menus and the right one beneath the status icons, so both
# have to clear out. What is left behind is a frosted pane for the real menu bar
# to sit on, which is far more readable than menu text over bare wallpaper.
#
# The bar is normally a transparent container with the fill on the brackets, so
# there is nothing to frost until we temporarily give it back a body: full width,
# flush to the top, and exactly as tall as the menu bar strip on the screen the
# pointer is on. That last part is why the height is an argument rather than a
# constant. Guessing it is what made the old blur hang below the menu bar.
#
# What has to clear out is everything that draws, and a bar item draws in one of
# three ways: its label (all of them, by one pattern), its background and image
# (the badges, the cover, the pills, the workspace chips), or its icon (the app
# icon, the agents' bot and bubble, the agent chip, the title). This was a hand
# list of items until 2026-12-09, and the badges and pill added after it (the
# crown, the agents pill) and the app icon kept floating over the real menu bar.
# So the badges come from BADGE_ORDER, the list the bar itself is built from, the
# pills from one pattern, and --self-test fails for any item sketchybarrc adds
# that neither list accounts for. Every card is shut, not hidden: a card left open
# belongs to an item that is no longer on screen.
#
# blur_radius is deliberately not touched here; sketchybarrc leaves it on
# permanently. Toggling it caused an intermittent white flash. The pane appears
# and disappears purely by giving the bar a fill and taking it away again.
#
# Nothing here has to care about the notch. The bar sits at the same y on every
# display; only the media items' `position` differs, and that is not touched by
# the reveal.

PLUGINS="${0:A:h}"
source "$PLUGINS/badge_chain.sh"   # BADGE_ORDER

# Background and image: the badges and the two images in the media pill.
IMAGE_ITEMS=("${BADGE_ORDER[@]}" media_disc media_wave)
# Icon: the title (`media` draws its text there), the agents' marks, and per
# display the app icon and the agent chip.
ICON_ITEMS=(media agents agents_ask '/front_app\..*/' '/workspace\.agent\..*/')
# Background only: the pills (every bracket is a pill) and the workspace chips.
FILL_ITEMS=('/.*_pill/' '/workspace\..*/')
# Draw nothing but a label, or nothing at all: spacers and watchers.
QUIET_ITEMS=(left_pad pill_gap badge_gap agents_gap clock media_sep media_artist
             aerospace_sync display_settle bar_health)

covered() {
  local name="$1" rule
  for rule in "${IMAGE_ITEMS[@]}" "${ICON_ITEMS[@]}" "${FILL_ITEMS[@]}" "${QUIET_ITEMS[@]}"; do
    if [[ "$rule" == /*/ ]]; then
      [[ "$name" =~ "^${rule:1:-1}\$" ]] && return 0
    else
      [[ "$name" == "$rule" ]] && return 0
    fi
  done
  return 1
}

if [[ "$1" == --self-test ]]; then
  failures=0
  rc="${0:A:h:h}/sketchybarrc"
  # Every item on the bar itself (not in a card): `--add item|bracket NAME`, a
  # variable in the name standing for any value.
  for name in ${(f)"$({ /usr/bin/grep -oE -- '--add item "?[A-Za-z0-9_.$]+"? (left|right|center|q|e)' "$rc"
                       /usr/bin/grep -oE -- '--add bracket "?[A-Za-z0-9_.$]+"?' "$rc"; } \
                      | /usr/bin/awk '{ gsub(/"/, "", $3); print $3 }' | /usr/bin/sed 's/\$[A-Za-z_]*/1/g' | sort -u)"}; do
    covered "$name" || { print -u2 "menubar_reveal: self-test failed: $name is on the bar but not accounted for"; (( failures++ )); }
  done
  for b in "${BADGE_ORDER[@]}"; do
    covered "$b" || { print -u2 "menubar_reveal: self-test failed: badge $b not hidden"; (( failures++ )); }
  done
  # The badge chain owns the badges' spacing (badge_chain.sh): neither the
  # reveal nor the crown's status change may write it, or the crown comes back
  # uncentred after the menu bar or a change of role (2026-12-10).
  for f in "${0:A:h}/menubar_reveal.sh" "${0:A:h}/pim.py"; do
    /usr/bin/grep -qE "padd""ing_(left|right)|[^.]wid""th=" "$f" \
      && { print -u2 "menubar_reveal: self-test failed: ${f:t} writes the badges' spacing"; (( failures++ )); }
  done
  covered agents_pill && covered front_app.2 && covered workspace.agent.3 \
    || { print -u2 "menubar_reveal: self-test failed: the 2026-12-09 floaters"; (( failures++ )); }
  exit $(( failures > 0 ))
fi

source "$CONFIG_DIR/colors.sh"
STRIP_HEIGHT=${2:-38}

# Named items only when they exist: a badge that is off was never made, and
# setting a missing item is an error.
present=" $(sketchybar --query bar 2>/dev/null | /usr/bin/python3 -I -c '
import json, sys
try:
    print(" ".join(json.load(sys.stdin).get("items", [])))
except Exception:
    pass
') "

# hide|show: the --set arguments for every visual, off or on.
visuals() {
  local onoff=$([[ "$1" == show ]] && print on || print off) rule args=()
  for rule in "${IMAGE_ITEMS[@]}"; do
    [[ "$present" == *" $rule "* ]] && args+=(--set "$rule" background.drawing=$onoff background.image.drawing=$onoff)
  done
  for rule in "${ICON_ITEMS[@]}"; do
    [[ "$rule" == /*/ || "$present" == *" $rule "* ]] && args+=(--set "$rule" icon.drawing=$onoff)
  done
  for rule in "${FILL_ITEMS[@]}"; do args+=(--set "$rule" background.drawing=$onoff); done
  print -rl -- "${args[@]}"
}

# Pills are hidden before the bar is resized, and shown again only after it has
# been put back, so a stretched full-width pill can never be on screen.
if [[ "$1" == "on" ]]; then
  sketchybar \
    --set '/.*/' label.drawing=off popup.drawing=off \
    "${(@f)$(visuals hide)}" \
    --bar margin=0 y_offset=0 height="$STRIP_HEIGHT" color="$HOVER_BAR_COLOR"
else
  sketchybar \
    --bar margin=10 y_offset=6 height="$BAR_HEIGHT" color="$TRANSPARENT" \
    --set '/.*/' label.drawing=on \
    "${(@f)$(visuals show)}"
fi
