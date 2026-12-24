---
name: xlsx
description: Create or update an Excel workbook (.xlsx) with a small Python script using openpyxl.
when_to_use: Use when the user wants a new .xlsx file, a table exported to Excel, or a changed copy of an existing workbook.
---
# Excel workbooks (.xlsx)

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has `openpyxl`, which `python` on PATH may not. Use it for file scripts
   only, never for the user's project. If `import openpyxl` fails under it, the install is broken or partial: tell the user and give
   them this, without running it: {{REPAIR:openpyxl}}
2. Write a short Python script with `write_file` (for example `make_sheet.py`) using `openpyxl`: `Workbook()`, `ws.append(row)`,
   `ws["B2"] = "=SUM(B3:B9)"` for formulas, number formats, column widths, then `wb.save("name.xlsx")`. To change an existing
   workbook, `load_workbook(path)` and save under a new name. Windows PowerShell has no heredocs, so always write the script to a file.
3. Run it with `bash` (`{{PYTHON}} make_sheet.py`). The user is asked to approve the command.
4. Check the result: `read_file` on the `.xlsx` shows the sheets and cell values (pycode reads Excel files). openpyxl does not
   calculate formulas, so formula cells may show no value until the file is opened in Excel; say so rather than guessing results.

Rules:
- Never overwrite the user's original workbook. Save to a new name unless the user says otherwise.
- `edit_file` and `write_file` cannot change PDF, notebook or Office files; a workbook is only ever produced by a script.
- Report the file name and location, and what each sheet contains.
