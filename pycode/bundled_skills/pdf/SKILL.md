---
name: pdf
description: Make, merge, split, rotate, stamp or fill PDF files.
license: Apache-2.0 (see LICENSE.txt)
changes: Adapted from anthropics/skills and rewritten for pycode (see NOTICE.md)
---
# PDF files

Editing the text inside an existing PDF is **not supported**. Say so plainly. Offer instead to make a new PDF, or to change the
source document (for example the .docx) if the user has it.

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has `pypdf`, `reportlab` and `pypdfium2`, which `python` on PATH
   may not. Use it for file scripts only, never for the user's project. If an import fails under it, give the user the repair
   step without running it: {{REPAIR:pypdf}} (or the same for `reportlab` or `pypdfium2`).
2. Save the script with `write_file` in `.pycode/scratch/` (PowerShell has no heredocs, so never pipe code into Python), then run it with `bash`.
3. New PDF (reportlab): `SimpleDocTemplate` with `Paragraph`, `Spacer`, `Table`. Escape `&`, `<`, `>` in paragraph text.
   Built-in fonts cover Latin text only; register a TrueType font with `TTFont` for other scripts. Use `<sub>` and
   `<super>` tags, not Unicode sub or superscript characters.
4. Change pages (pypdf): read with `PdfReader`, write a new file with `PdfWriter`.
   - merge: `writer.append(path)` for each file, in order
   - split or extract: `writer.add_page(reader.pages[i])` (indexes start at 0, people count from 1)
   - rotate: `page = writer.add_page(reader.pages[i]); page.rotate(90)` (clockwise, steps of 90)
   - an encrypted PDF needs the user's password; never guess it
5. Check: `read_file` shows page count and text, not layout or rotation. Check count and order, and `page.rotation` in the
   script. Do not claim how it looks unless you rendered it and saw it.

For watermarks, forms, passwords, tables, images or rendering a page, read `references/recipes.md`.
There is no OCR tool here. For a scanned PDF, `read_file` may show the pages to a model that can see images.

## Rules
- Never overwrite the user's original. Write to a new name, and check it does not already exist (open with mode `"xb"`).
- Tell the user the file name and where it is.
