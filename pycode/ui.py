"""Terminal output helpers. Other modules call ui.console at call time so tests can swap it."""
from rich.console import Console
from rich.markup import escape  # noqa: F401  (re-exported)

console = Console()

quiet = False   # /auto: hide tool-call lines, command previews and command output; show short progress only
