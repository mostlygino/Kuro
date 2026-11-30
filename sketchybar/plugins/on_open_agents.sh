#!/bin/zsh

# Run by hoverwatch when the agents card opens: the rows as they are now, not
# up to 10 s old. One local call to Clonk; nothing is sent if nothing changed.
# --details: also what each agent says it is doing, read only while the card is open.
exec /usr/bin/python3 -I "${0:A:h}/agents.py" refresh --details
