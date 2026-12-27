---
name: docx
description: Create, edit or fill in Word (.docx) files.
license: Apache-2.0 (see LICENSE.txt)
changes: Adapted from anthropics/skills and rewritten for pycode (see NOTICE.md)
---
# Word documents (.docx)

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has `python-docx`, which `python` on PATH may not. Use it for file scripts
   only, never for the user's project. If `import docx` fails under it, the install is broken or partial: tell the user and give
   them this, without running it: {{REPAIR:python-docx}}
2. Save the script with `write_file` in `.pycode/scratch/` (PowerShell has no heredocs, so never pipe code into Python), then run it with `bash`. New file: `Document()`, `add_heading`,
   `add_paragraph`, `add_table`, `save("name.docx")`. Existing file: `Document(path)`, change it, save under a new name.
3. Check: `read_file` on the result shows its text. Compare it with the request, fix the script and rerun if needed.

## Pitfalls
- The default page is US Letter. For A4 set `section.page_width = Mm(210)` and `section.page_height = Mm(297)`.
- Use built-in styles: `add_heading(text, level=1)`, `style="List Bullet"`, `style="List Number"`. Never type `•` or `1.` by hand.
- One paragraph per paragraph; do not build layout with `\n` or runs of spaces. New page: `doc.add_page_break()`.
- Tables: `table.style = "Table Grid"`, and set a width on **every cell**, not only the column.
- Pictures: `doc.add_picture(path, width=Inches(5))`; giving only the width keeps the proportions.
- Editing: assigning `paragraph.text` throws away bold, links and other run formatting. Replace inside `paragraph.runs`.
  A phrase may be split over several runs, and text also lives in table cells, headers and footers.
- python-docx cannot open `.doc` or `.dotx`, update a table of contents, or reliably edit tracked changes or text boxes. Say so.

For page numbers, headers, landscape, shading or find-and-replace code, read `references/recipes.md`.

## Rules
- Never overwrite the user's original file. Save changes to a new name (for example `report-edited.docx`) unless they say otherwise.
- `edit_file` and `write_file` cannot change PDF, notebook or Office files; a `.docx` is only ever produced by a script.
- Report the file name and location. `read_file` shows text, not appearance, so do not claim how it looks.
