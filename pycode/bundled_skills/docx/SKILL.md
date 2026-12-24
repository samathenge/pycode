---
name: docx
description: Create or fill in a Word document (.docx) with a small Python script using python-docx.
when_to_use: Use when the user wants a new .docx file, or a modified copy of an existing one.
---
# Word documents (.docx)

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has `python-docx`, which `python` on PATH may not. Use it for file scripts
   only, never for the user's project. If `import docx` fails under it, the install is broken or partial: tell the user and give
   them this, without running it: {{REPAIR:python-docx}}
2. Write a short Python script with `write_file` (for example `make_doc.py`) that builds the document with `python-docx`:
   `Document()`, `add_heading`, `add_paragraph`, `add_table`, `save("name.docx")`. Keep the content in the script so the user can
   rerun it. Windows PowerShell has no heredocs, so never pipe code into Python; always write the script to a file first.
3. Run it with `bash` (`{{PYTHON}} make_doc.py`). The user is asked to approve the command.
4. Check the result: `read_file` on the new `.docx` shows its text (pycode reads Word files). Compare it with what was asked for and fix
   the script if something is missing, then run it again.

Rules:
- Never overwrite the user's original file. Save changes to a new name (for example `report-edited.docx`) unless the user says otherwise.
- `edit_file` and `write_file` cannot change PDF, notebook or Office files; a `.docx` is only ever produced by a script.
- Tell the user the file name and where it is. Do not claim formatting you did not check; `read_file` shows text, not appearance.
