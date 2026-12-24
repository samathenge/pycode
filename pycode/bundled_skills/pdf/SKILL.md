---
name: pdf
description: Create, merge, split, rotate or extract PDF pages.
when_to_use: Use for making or rearranging .pdf files.
---
# PDF files

Editing the text inside an existing PDF is **not supported**. Say so plainly. Offer instead to make a new PDF, or to change the
source document (for example the .docx) if the user has it.

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has both libraries, which `python` on PATH may not. Use it for file
   scripts only, never for the user's project. If an import fails under it, give the user the repair step without running it:
   {{REPAIR:pypdf}} (or the same for `reportlab`).
2. Write the script with `write_file` (PowerShell has no heredocs), then run it with `bash` (`{{PYTHON}} make_pdf.py`).
3. Create with reportlab: `SimpleDocTemplate` with `Paragraph`, `Spacer` and `Table` for flowing text (escape `&`, `<`, `>` in
   paragraph text). The built-in fonts cover Latin text only; for other scripts register a TrueType font with `TTFont`.
4. Change pages with pypdf, reading with `PdfReader` and writing a new file with `PdfWriter`:
   - merge: `writer.append(path)` for each file, in order
   - split or extract: `writer.add_page(reader.pages[i])` (indexes start at 0, people count from 1)
   - rotate: `page = writer.add_page(reader.pages[i]); page.rotate(90)` (clockwise, in steps of 90)
   An encrypted PDF needs the user's password; do not try to guess it.
5. Verify: `read_file` on the result shows the page count and text. Check the count and the order against what was asked. It
   does not show layout or rotation; check rotation in the script with `page.rotation` and do not claim how it looks.

Rules:
- Never overwrite the user's original. Write to a new name, and check it does not already exist (open with mode `"xb"`).
- Tell the user the file name and where it is.
