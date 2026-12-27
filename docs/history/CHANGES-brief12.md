# Brief 12: better built-in skills, four new ones, skill install with symlinks

## Skills
- `docx`, `xlsx`, `pptx`, `pdf`: guidance adapted from anthropics/skills (Apache-2.0) to pycode's libraries, with one
  `references/recipes.md` each. Dropped: docx-js, pptxgenjs, pandoc, markitdown, pandas, pdfplumber, OCR, poppler, qpdf,
  LibreOffice rendering and recalculation, and all source scripts. Not carried over: tracked changes and comments in
  Word, XML-level editing and slide duplication in PowerPoint.
- New: `systematic-debugging`, `verification-before-completion` (obra/superpowers, MIT), `hallmark` (MIT, heavily trimmed:
  no themes, images, scripts or external services), `humanizer` (MIT, condensed).
- Each adapted skill ships `LICENSE.txt` and `NOTICE.md` saying it was changed. No skill sets `allowed-tools` or `mode`.

## Licences
The four Anthropic skills' `LICENSE.txt` and `SKILL.md` matched github.com/anthropics/skills `main` byte for byte on
2026-12-26 (Apache 2.0; no NOTICE file upstream). Older mirrors of that repository describe these four as
source-available, so use a copy that carries the Apache file. The other three licences are MIT.

## `/skill install`
Symlinks in a downloaded archive are recorded, not refused. They are never read, followed or extracted. The install is
refused when the requested folder is a link, sits under one or contains one. Other special files and every other archive
check are unchanged.

## Packaging and tests
`package-data` and `MANIFEST.in` include the references and licence files; CI checks every skill file reaches the wheel.
Tests updated: the old "a symlink refuses the archive" assertion and the "docx folder holds only SKILL.md" assertion.

## System prompt
Simulated Windows prompt: 10,856 characters before, 10,880 after (limit 11,000), skill list included. The real figure
moves with the length of the project and Python paths.

## Test results
Ubuntu 24: Python 3.10, 3.11, 3.13, 3.14 and 3.15.0b4 gave 3059 passed, 9 skipped; 3.12 gave 3060 passed, 8 skipped.
Not tested: Windows, the final 3.15 release, small-model skill choice, and generated files in Office applications.
