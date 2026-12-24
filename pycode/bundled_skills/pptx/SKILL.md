---
name: pptx
description: Create or update a PowerPoint presentation (.pptx) with a small Python script using python-pptx.
when_to_use: Use when the user wants a new slide deck as a .pptx file, or a changed copy of an existing one.
---
# PowerPoint presentations (.pptx)

1. Check the library first: run `python -c "import pptx"` with bash. `python-pptx` comes with pycode, so a failure means that the
   install is broken or partial, or that this `python` is not the one pycode is installed in (usual with pipx). Tell the user
   that, and give this exact command, which repairs the library for the `python` that runs your script:
   `python -m pip install --force-reinstall python-pptx`. Do not install anything without asking.
2. Plan the slides briefly (title, then one idea per slide). Write a short Python script with `write_file` (for example
   `make_deck.py`) using `python-pptx`: `Presentation()`, `prs.slide_layouts[...]`, `prs.slides.add_slide(layout)`, fill the title and
   body placeholders, then `prs.save("name.pptx")`. Keep text short. Windows PowerShell has no heredocs, so always write the script
   to a file instead of piping code into `python`.
3. Run it with `bash` (for example `python make_deck.py`). The user is asked to approve the command.
4. Check the result: `read_file` on the `.pptx` shows the text of each slide (pycode reads PowerPoint files). Make sure every
   planned slide is there, and fix the script if not.

Rules:
- Never overwrite the user's original deck. Save to a new name unless the user says otherwise.
- `edit_file` and `write_file` cannot change PDF, notebook or Office files; a deck is only ever produced by a script.
- `read_file` shows text only, not layout or design; do not claim the deck looks good, only what it contains.
