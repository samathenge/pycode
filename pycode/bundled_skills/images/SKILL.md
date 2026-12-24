---
name: images
description: Resize, crop, rotate, convert or compress images.
when_to_use: Use for changing picture files.
---
# Images

1. Run scripts with pycode's own Python: `{{PYTHON}}`. It has Pillow, which `python` on PATH may not. Use it for file scripts
   only, never for the user's project. If `import PIL` fails under it, give the user the repair step without running it:
   {{REPAIR:Pillow}}
2. Write the script with `write_file` (PowerShell has no heredocs), then run it with `bash` (`{{PYTHON}} change_image.py`).
3. Open with `Image.open`, then apply `ImageOps.exif_transpose` first so that phone photos are the right way up.
   - resize: `im.thumbnail((w, h))` keeps the proportions; `resize` does not
   - crop: `im.crop((left, top, right, bottom))`
   - rotate: `im.rotate(-90, expand=True)` turns clockwise
   - convert: save under the new extension; for JPEG call `im.convert("RGB")`, and put transparent images on a white
     background first, or the transparent parts turn black
   - compress: JPEG and WebP take `quality=80, optimize=True`; PNG takes `optimize=True`
   Animated GIF or WebP and multi-page TIFF: a plain save keeps only the first frame. Say so, or use `save_all=True` with every frame.
4. Verify: in the script, reopen the result and print its format, size in pixels and size in bytes. Compare with what was asked.
   A "compressed" file that came out bigger is a failure; report it.

Rules:
- Never overwrite the user's original. Save to a new name, and check it does not already exist.
- Metadata such as location (EXIF) is usually dropped on saving; tell the user if that matters.
- You have not seen the result: do not claim it looks good. Tell the user the file name and where it is.
