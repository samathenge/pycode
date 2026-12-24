---
name: pptx
description: Create or update a PowerPoint presentation (.pptx) with a small Python script using python-pptx.
when_to_use: Use when the user wants a new slide deck as a .pptx file, or a changed copy of an existing one.
---
# PowerPoint presentations (.pptx)

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has `python-pptx`, which `python` on PATH may not. Use it for file scripts
   only, never for the user's project. If `import pptx` fails under it, the install is broken or partial: tell the user and give
   them this, without running it: {{REPAIR:python-pptx}}
2. Plan the slides briefly (title, then one idea per slide). Write a short Python script with `write_file` (for example
   `make_deck.py`) using `python-pptx`: `Presentation()`, `prs.slide_layouts[...]`, `prs.slides.add_slide(layout)`, fill the title and
   body placeholders, then `prs.save("name.pptx")`. Keep text short. Windows PowerShell has no heredocs, so always write the script
   to a file instead of piping code into Python.
3. Run it with `bash` (`{{PYTHON}} make_deck.py`). The user is asked to approve the command.
4. Check the result: `read_file` on the `.pptx` shows the text of each slide (pycode reads PowerPoint files). Make sure every
   planned slide is there, and fix the script if not.

Rules:
- Never overwrite the user's original deck. Save to a new name unless the user says otherwise.
- `edit_file` and `write_file` cannot change PDF, notebook or Office files; a deck is only ever produced by a script.
- `read_file` shows text only, not layout or design; do not claim the deck looks good, only what it contains.
