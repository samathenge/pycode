# Brief 10: read old .xls, .doc and .ppt files

## What changed
- `read_file` and `@file` read `.xls`, `.doc` and `.ppt` with the same output style, caps, truncation notes and
  `pages` handling as the new formats. Reading only: `write_file` and `edit_file` now refuse these three extensions,
  including creating a new file with one of them.
- `.xls`: `xlrd` (new normal dependency, imported only when used). Dates show as dates, `[h]:mm` values as durations.
- `.doc`, `.ppt`: converted by an installed LibreOffice, then read by the existing Word and PowerPoint readers.
- New module `pycode/oldoffice.py`: content checks, finding `soffice`, conversion.

## Safety
- A file is checked by content before any parser or LibreOffice sees it. HTML, RTF, PDF, plain text, newer formats,
  the wrong old format, encrypted and damaged files each get a short message.
- LibreOffice runs headless with an argument list and a forced input filter, on a copy of the file, in a temporary
  folder with its own profile (macros disabled, untrusted linked content blocked). It is stopped with its whole
  process tree after 60 seconds or on Ctrl-C, and the folder is removed.
- `soffice` is searched for by hand on PATH (not `shutil.which`), then in standard install folders. Entries in the
  project or current folder, and relative entries, are skipped. If the project or current folder is a drive root or
  the home folder, only that folder itself is skipped, not everything under it.
- On Windows the timeout calls `taskkill` by its System32 path.

## Also
- `xlrd` is in `dependencies` and `requirements.txt`; the legacy extras are unchanged.
- README: the file-format section and library table.
- System prompt unchanged. Only the `read_file` tool description gained the three extensions.

## Tests
`tests/test_oldoffice.py` builds its own OLE2 and BIFF8 files and fakes LibreOffice. The one real conversion test
runs only with `PYCODE_TEST_SOFFICE=1`.

## Follow-up: damaged .xls files could exhaust memory
- New `pycode/xlsguard.py`. Before `xlrd` opens an OLE2 file, every FAT, mini FAT and directory link it will follow is
  checked (loops, repeats, out-of-range sectors, streams larger than the file). The record parser is patched where a few
  bytes could ask for gigabytes (this applied to raw BIFF too): cell grid, hyperlink and merged ranges, defined names,
  shared strings and Excel 4 workspaces (now at most 64 sheets). The patches rely on `xlrd` 2.0 internals.
