"""Cell editing for Jupyter notebooks (nbformat 4). The file is parsed and written as JSON; no cell is ever run."""
import json
import re
import uuid

from . import richfiles, textio
from .errors import ToolError

MODES = ("replace", "insert", "delete")
TYPES = ("code", "markdown", "raw")


def _source_text(cell):
    src = cell.get("source", "")
    return "".join(src) if isinstance(src, list) else str(src)


def _view(number, cell):
    return f"cell {number} [{cell.get('cell_type', '?')}]\n" + _source_text(cell).rstrip("\n") + "\n"


def compute(ws, path, cell, mode="replace", source=None, cell_type=None):
    """Validate an edit and return (file, old_text, new_text, layout, before, after, message). Writes nothing."""
    p = ws.safe_path(path)
    if p.suffix.lower() != ".ipynb":
        raise ToolError("notebook_edit only changes .ipynb files; use edit_file for other files")
    if not p.is_file():
        raise ToolError(f"File not found: {path}")
    if mode not in MODES:
        raise ToolError(f"mode must be one of {', '.join(MODES)}")
    if cell_type is not None and cell_type not in TYPES:
        raise ToolError(f"cell_type must be one of {', '.join(TYPES)}")
    if isinstance(cell, bool) or not isinstance(cell, int):
        raise ToolError("cell must be a whole number (1 is the first cell)")
    if mode != "delete" and not isinstance(source, str):
        raise ToolError(f"mode {mode} needs 'source' (the cell's full new text)")
    ws.require_fresh(p, "edit")
    if p.stat().st_size > richfiles.MAX_FILE_BYTES:
        raise ToolError(f"{path} is too large to edit")
    old, eol, enc = textio.read(p)
    try:
        nb = json.loads(old)
    except (ValueError, RecursionError):
        raise ToolError(f"{path} is not valid JSON; nothing was changed")
    if not (isinstance(nb, dict) and nb.get("nbformat") == 4 and isinstance(nb.get("cells"), list)
            and all(isinstance(c, dict) for c in nb["cells"])):
        raise ToolError(f"{path} is not a version 4 Jupyter notebook; nothing was changed")
    cells = nb["cells"]
    top = len(cells) + 1 if mode == "insert" else len(cells)
    if not 1 <= cell <= top:
        raise ToolError(f"cell {cell} is out of range: the notebook has {len(cells)} cell(s)")
    i = cell - 1
    before = "" if mode == "insert" else _view(cell, cells[i])

    if mode == "delete":
        del cells[i]
        after = ""
        message = f"Deleted cell {cell}. Later cells moved up by one"
    else:
        lines = source.replace("\r\n", "\n").splitlines(True)
        if mode == "insert":
            new = {"cell_type": cell_type or "code", "metadata": {}, "source": lines}
            minor = nb.get("nbformat_minor")
            if isinstance(minor, int) and minor >= 5:
                new["id"] = uuid.uuid4().hex[:8]
            cells.insert(i, new)
            message = f"Inserted cell {cell}. Later cells moved down by one"
        else:
            new = cells[i]
            kind = cell_type or new.get("cell_type")
            if kind not in TYPES:
                raise ToolError(f"cell {cell} has an unknown type; pass cell_type")
            if new.get("cell_type") == kind and _source_text(new) == "".join(lines):
                raise ToolError("the cell already has that source and type; nothing to change")
            new["cell_type"], new["source"] = kind, lines
            message = f"Replaced cell {cell}"
        # outputs belong to the old source, and only code cells may have them
        if new["cell_type"] == "code":
            new["outputs"], new["execution_count"] = [], None
            new.pop("attachments", None)
        else:
            new.pop("outputs", None)
            new.pop("execution_count", None)
        after = _view(cell, new)

    indent = re.search(r'\n( +)"', old)
    text = json.dumps(nb, indent=len(indent.group(1)) if indent else 1, ensure_ascii=False)
    if old.endswith("\n"):
        text += "\n"
    textio.encode(text, enc, eol)          # fail before asking for approval
    message += f". The notebook now has {len(cells)} cell(s); it was not run."
    return p, old, text, (eol, enc), before, after, message
