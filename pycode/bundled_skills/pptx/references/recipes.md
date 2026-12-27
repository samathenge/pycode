<!-- Adapted from anthropics/skills (Apache-2.0) and changed for pycode. See ../NOTICE.md. -->
# python-pptx recipes

## 16:9 slides from the default template
```python
from pptx.util import Inches
prs = Presentation()
factor = Inches(13.333) / prs.slide_width
prs.slide_width = Inches(13.333)          # height stays 7.5 in
# Read every box first: layouts inherit from the master, so changing as you go would scale them twice.
boxes = [(s, s.left, s.top, s.width, s.height)
         for part in [prs.slide_master, *prs.slide_layouts] for s in part.placeholders]
for s, left, top, width, height in boxes:
    s.left, s.top, s.width, s.height = int(left * factor), top, int(width * factor), height
```
Do this before adding slides.

## Placeholders of an existing template
```python
for p in slide.placeholders:
    print(p.placeholder_format.idx, p.name)
```

## Table, native chart, picture, notes
```python
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

table = slide.shapes.add_table(3, 2, Inches(0.5), Inches(2), Inches(6), Inches(1.5)).table
table.cell(0, 0).text = "Region"

data = CategoryChartData()
data.categories = ["Q1", "Q2"]
data.add_series("Sales", (10, 14))
slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(7), Inches(2), Inches(5.5), Inches(4), data)

slide.shapes.add_picture("photo.png", Inches(0.5), Inches(4), width=Inches(4))   # one side only keeps proportions

box = slide.shapes.add_textbox(Inches(0.5), Inches(6.5), Inches(6), Inches(0.6))
box.text_frame.word_wrap = True
run = box.text_frame.paragraphs[0].add_run()
run.text = "Source: sales export"
run.font.size = Pt(12)
run.font.color.rgb = RGBColor.from_string("404040")     # hex without "#"

slide.notes_slide.notes_text_frame.text = "What to say on this slide."
```

## Shapes off the slide
```python
for n, slide in enumerate(prs.slides, 1):
    for s in slide.shapes:
        if None in (s.left, s.top, s.width, s.height):
            continue
        if s.left < 0 or s.top < 0 or s.left + s.width > prs.slide_width or s.top + s.height > prs.slide_height:
            print("slide", n, "off the slide:", s.name)
```
This cannot detect text overflowing inside a box. Keep text short and leave room.
