<!-- Adapted from anthropics/skills (Apache-2.0) and changed for pycode. See ../NOTICE.md. -->
# PDF recipes (pypdf, reportlab, pypdfium2)

## Watermark or stamp
Make a one-page `stamp.pdf` with reportlab at the same page size, then:
```python
from pypdf import PdfReader, PdfWriter
stamp = PdfReader("stamp.pdf").pages[0]
writer = PdfWriter(clone_from="input.pdf")
for page in writer.pages:
    page.transfer_rotation_to_content()     # so the stamp is upright on rotated pages
    page.merge_page(stamp)
with open("stamped.pdf", "xb") as f:
    writer.write(f)
```

## Fill a form
```python
reader = PdfReader("form.pdf")
for name, field in (reader.get_fields() or {}).items():
    print(name, field.get("/FT"), field.get("/_States_"))   # /Tx text, /Btn checkbox or radio, /Ch choice
```
If nothing is printed there are no fillable fields; say so. Otherwise use the exact names:
```python
writer = PdfWriter(clone_from="form.pdf")
for page in writer.pages:
    if "/Annots" in page:
        writer.update_page_form_field_values(page, {"full_name": "Ada Lovelace", "agree": "/Yes"}, auto_regenerate=False)
writer.set_need_appearances_writer(True)
with open("filled.pdf", "xb") as f:
    writer.write(f)
```
A checkbox takes one of its listed states, not `True`. Re-read with `get_fields()` to confirm the values.

## Passwords
```python
reader = PdfReader("locked.pdf")
if reader.is_encrypted and not reader.decrypt(password):
    raise SystemExit("wrong password")

writer = PdfWriter(clone_from="input.pdf")
writer.encrypt(password)        # RC4-128: weak protection
```
Tell the user the protection is weak. AES needs the `cryptography` package, which pycode does not include.
Do not write the user's password into a script file that stays on disk; read it with `getpass` or ask them to run the step.

## Text, tables, images
```python
page = reader.pages[0]
print(page.extract_text(extraction_mode="layout"))    # keeps columns roughly aligned, useful for tables
for image in page.images:
    with open("out_" + image.name, "xb") as f:
        f.write(image.data)
```
Table extraction is approximate. Check rows against the page before using the numbers.

## Render a page to check how it looks
```python
import pypdfium2 as pdfium
pdfium.PdfDocument("out.pdf")[0].render(scale=1.5).to_pil().save("page1.png")
```
Then `read_file` on `page1.png`. If no image reaches you, say you could not check the appearance.
