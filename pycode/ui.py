"""Terminal output helpers. Other modules call ui.console at call time so tests can swap it."""
import re

from rich.console import Console
from rich.markup import escape as _rich_escape

console = Console()

quiet = False   # /auto: hide tool-call lines, command previews and command output; show short progress only

# the calmer look (see style.py). Off by default so -p, pipes, subprocesses and tests keep the plain output.
rich_ui = False
accent = "#FDFBD4"
secrets = set()     # known keys/tokens, redacted from anything style.py prints
last = None         # (tool name, output) of the latest tool call, for /last. Memory only.

# C0 controls (except \t and \n), DEL and the C1 range (which includes the 8-bit CSI and OSC introducers).
# Removing ESC, BEL and the C1 introducers is enough to make any escape or OSC sequence inert text, even when
# a sequence is split across streamed chunks.
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def sanitize(text):
    """Untrusted text (model replies, tool output, server errors) with terminal control characters removed."""
    return _CONTROL.sub("", text if isinstance(text, str) else str(text))


def escape(text):
    """Rich-markup escape that also strips control characters. Use it for anything that is not our own text."""
    return _rich_escape(sanitize(text))
