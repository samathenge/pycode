---
name: xlsx
description: Create or edit Excel (.xlsx) workbooks and exports.
license: Apache-2.0 (see LICENSE.txt)
changes: Adapted from anthropics/skills and rewritten for pycode (see NOTICE.md)
---
# Excel workbooks (.xlsx)

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has `openpyxl`, which `python` on PATH may not. Use it for file scripts
   only, never for the user's project. If `import openpyxl` fails under it, the install is broken or partial: tell the user and give
   them this, without running it: {{REPAIR:openpyxl}}
2. Save the script with `write_file` in `.pycode/scratch/` (PowerShell has no heredocs, so never pipe code into Python), then run it with `bash`. New: `Workbook()`, `ws.append(row)`,
   `ws["B10"] = "=SUM(B2:B9)"`, number formats, column widths, `wb.save("name.xlsx")`. Existing: `load_workbook(path)`,
   then save under a new name.
3. Check: `read_file` on the result shows sheets and cells. openpyxl does not calculate formulas, so formula cells may
   show no value until Excel opens the file. Check that each formula refers to the right cells; never guess results.

## Pitfalls
- Put calculations in the sheet as formulas, not as numbers computed in Python, so they update when inputs change.
- `load_workbook(path, data_only=True)` gives the last saved values **without formulas**; never save that workbook.
- `.xlsm` loses its macros unless loaded with `keep_vba=True`.
- Saving an existing workbook can drop shapes, text boxes, slicers and some images or charts. Tell the user before relying on it.
- Quote sheet names with spaces: `='Input data'!B5`. Merged cells: write only the top-left one.
- Set `number_format` on dates, money and percentages. Store 15% as `0.15`, not `15`.
- Stick to older functions (`SUMIFS`, `INDEX`, `MATCH`, `IFERROR`). Newer ones such as `IFS` or `TEXTJOIN` need an `_xlfn.`
  prefix; avoid `XLOOKUP`, `FILTER`, `UNIQUE` and `SORT`.
- Matching the existing file's fonts, colours and layout matters more than any style preference.

For charts, styling, financial models or CSV import, read `references/recipes.md`.

## Rules
- Never overwrite the user's original workbook. Save to a new name unless they say otherwise.
- `edit_file` and `write_file` cannot change PDF, notebook or Office files; a workbook is only ever produced by a script.
- Report the file name and location, what each sheet holds, and any number you assumed.
