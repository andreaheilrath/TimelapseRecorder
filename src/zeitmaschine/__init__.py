"""Zeitmaschine: timelapse player and recorder for an art installation."""

import os

# pygame prints its version on import, on stdout, before any command's own
# output; set here, before any module of the package can import it.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
