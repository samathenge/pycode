---
name: pptx
description: Create or edit PowerPoint (.pptx) slide decks.
license: Apache-2.0 (see LICENSE.txt)
changes: Adapted from anthropics/skills and rewritten for pycode (see NOTICE.md)
---
# PowerPoint presentations (.pptx)

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has `python-pptx`, which `python` on PATH may not. Use it for file scripts
   only, never for the user's project. If `import pptx` fails under it, the install is broken or partial: tell the user and give
   them this, without running it: {{REPAIR:python-pptx}}
2. Plan first: the point of the deck, then one message per slide. A live talk needs few words; a deck read alone needs more.
3. Save the script with `write_file` in `.pycode/scratch/` (PowerShell has no heredocs, so never pipe code into Python), then run it with `bash`. New: `Presentation()`,
   `prs.slides.add_slide(prs.slide_layouts[n])` (0 title, 1 title and content, 5 title only, 6 blank), fill placeholders,
   `prs.save("name.pptx")`. Existing deck: `Presentation(path)` and save under a new name.
4. Check: `read_file` shows each slide's text. Make sure every planned slide is there, in order, with no empty placeholders.

## Design
- Titles 32-44 pt, body 16 pt or more. Margins of at least 0.5 in, even gaps of 0.3-0.5 in.
- One dark and one light colour plus one accent, chosen for the topic; strong text contrast.
- Vary layouts where the content calls for it: two columns, a big number, a table, a native chart, a picture.
- Skip decorative stripes and lines under titles. Too much text: cut words or split the slide, do not shrink the font.

## Pitfalls
- The default deck is 4:3. Changing the slide size does **not** move placeholders; for 16:9 use the code in the reference.
- With an existing deck or template, use its layouts, fonts and colours. Print placeholder indexes before filling them.
- Assigning `text_frame.text` drops run formatting; change `run.text` to keep it.
- python-pptx cannot duplicate slides or open `.ppt` or `.potx`. Say so.

For 16:9, charts, tables, pictures, notes and an off-slide check, read `references/recipes.md`.

## Rules
- Never overwrite the user's original deck. Save to a new name unless they say otherwise.
- `edit_file` and `write_file` cannot change PDF, notebook or Office files; a deck is only ever produced by a script.
- `read_file` shows text only, so do not claim the deck looks good, only what it contains.
