<!-- Adapted from anthropics/skills (Apache-2.0) and changed for pycode. See ../NOTICE.md. -->
# openpyxl recipes

## Readable tables
```python
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

for cell in ws[1]:
    cell.font = Font(bold=True)
    cell.fill = PatternFill("solid", fgColor="D9E2F3")
ws.freeze_panes = "A2"
ws.auto_filter.ref = ws.dimensions
for i, col in enumerate(ws.columns, 1):
    longest = max(len(str(c.value)) for c in col if c.value is not None)
    ws.column_dimensions[get_column_letter(i)].width = min(longest + 2, 50)
```
A column with no values at all makes `max` fail; skip empty columns.

## Native chart
```python
from openpyxl.chart import BarChart, Reference
chart = BarChart()
chart.title = "Sales by month"
chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=ws.max_row), titles_from_data=True)
chart.set_categories(Reference(ws, min_col=1, min_row=2, max_row=ws.max_row))
chart.x_axis.delete = False      # without these two Excel may draw no axes
chart.y_axis.delete = False
ws.add_chart(chart, "E2")
```

## CSV in
```python
import csv
with open("data.csv", newline="", encoding="utf-8-sig") as f:
    for row in csv.reader(f):
        ws.append(row)
        for cell in ws[ws.max_row]:
            if cell.data_type == "f":     # text starting with "=" must stay text, not become a formula
                cell.data_type = "s"
```
Values arrive as text. Convert real numbers and dates, but keep IDs, phone numbers and codes with leading zeros as text.

## Financial models
Unless the file or the user says otherwise:
- Inputs in blue text, formulas in black, links to other sheets in green.
- Every assumption in its own labelled cell, referenced by formulas (`=B5*(1+$B$6)`, not `=B5*1.05`).
- State units in headers (`Revenue (USD m)`). Negatives in parentheses: `#,##0;(#,##0);-`.
- Same formula pattern across all periods. Guard divisions that can be zero.
- Note where each hard-coded number came from.
