<!-- Adapted from anthropics/skills (Apache-2.0) and changed for pycode. See ../NOTICE.md. -->
# python-docx recipes

## Page numbers in the footer
```python
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

p = doc.sections[0].footer.paragraphs[0]
field = OxmlElement("w:fldSimple")
field.set(qn("w:instr"), "PAGE")
p._p.append(field)
```
The number appears when the file is opened in a word processor. `read_file` will not show it.

## Header and landscape
```python
from docx.enum.section import WD_ORIENT
s = doc.sections[0]
s.header.paragraphs[0].text = "Quarterly report"
s.orientation = WD_ORIENT.LANDSCAPE
s.page_width, s.page_height = s.page_height, s.page_width   # both lines are needed
```

## Table widths and cell shading
```python
from docx.shared import Inches
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

table.autofit = False
for row in table.rows:
    for cell, width in zip(row.cells, (Inches(2), Inches(4))):
        cell.width = width

shade = OxmlElement("w:shd")
shade.set(qn("w:val"), "clear")          # "solid" renders black
shade.set(qn("w:fill"), "D9E2F3")        # hex without "#"
table.rows[0].cells[0]._tc.get_or_add_tcPr().append(shade)
```

## Find and replace, keeping formatting
```python
def paragraphs(doc):
    def walk(container):
        yield from container.paragraphs
        for t in container.tables:
            for row in t.rows:
                for cell in row.cells:
                    yield from walk(cell)
    yield from walk(doc)
    for s in doc.sections:
        yield from walk(s.header)
        yield from walk(s.footer)

count = 0
for p in paragraphs(doc):
    for run in p.runs:
        if OLD in run.text:
            count += run.text.count(OLD)
            run.text = run.text.replace(OLD, NEW)
    if OLD in p.text:
        print("split across runs, not replaced:", p.text)
print("replaced", count)
```
Fix the split ones by putting the new text in the first run involved and removing it from the others. Report the count.
