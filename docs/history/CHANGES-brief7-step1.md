# Brief 7, step 1: file support in the normal install

No version bump.

## Open issue for review: scripts under pipx
pycode reads files with its own Python. Scripts run through `bash` use whatever `python` is on PATH. With pipx, or a
virtual environment that isn't activated, that Python does not get the new libraries. Reproduced on Linux with a pipx
install: `import docx` in a script raised ModuleNotFoundError. So "create files with nothing extra to install" holds
only when `python` is the interpreter pycode is installed in. This step does not fix it; the skills and README say so.

Options:
1. Tell the model pycode's interpreter path (in the three skills and the system prompt) and use it for file scripts.
   Small and contained. Permission offers and rules would see a full path, which needs a test. Recommended.
2. Put pycode's Scripts/bin folder on the shell PATH. This changes `python` and `pip` for the user's own project. Not advised.
3. Leave it as documented.

## Changes
- `pypdf>=4.0`, `python-docx>=1.0`, `openpyxl>=3.1`, `python-pptx>=1.0`, `Pillow>=10`, `reportlab>=4.0` are normal dependencies.
  `python-pptx` 0.6.22 caps Pillow at 9.5, hence its floor. `pypdf` 4.0 is needed by an existing test.
- Extras `pdf`, `office`, `images`, `all` are unchanged, so old commands work.
- Missing-library messages say the install is broken or partial and give a repair command for pycode's own Python
  (`pipx reinstall` under pipx). pycode never runs it.
- The three bundled skills give a repair command for the `python` that runs the script.
- README, CHANGELOG updated. Python 3.15 added to the classifiers and the CI matrix; CI's build job now creates and reads each file type.

## Wheels (checked against PyPI on 2026-12-24)
`pip download --only-binary=:all:` of all dependencies, for Python 3.10 to 3.15 on Windows x64 and ARM64,
manylinux x86_64 and aarch64, musllinux x86_64, macOS x86_64 and arm64.

- All resolve, including every 3.15 target, except Python 3.10 on Windows ARM64.
- That failure also happens with the old dependencies: `jiter` (needed by `openai`) has no wheel there. All new libraries do.
- 3.15 gets: lxml 6.2.1, Pillow 13.0.0, charset-normalizer 3.5.3 (cp315 wheels); pypdf 7.4.2, python-docx 1.2.0,
  openpyxl 3.1.5, python-pptx 1.0.2, reportlab 5.2.0, XlsxWriter 3.3.7, et_xmlfile 2.0.0 (pure Python).
- 3.10 gets Pillow 12.3.0 and reportlab 5.1.0.
- Free-threaded 3.15t and musllinux ARM64 were not checked as full sets.

## Licences (read from the wheel metadata and licence files)
| Package | Licence | Pulled in by |
|---|---|---|
| pypdf | BSD-3-Clause | direct |
| python-docx | MIT | direct |
| openpyxl | MIT | direct |
| python-pptx | MIT | direct |
| Pillow | MIT-CMU | direct |
| reportlab | BSD | direct |
| lxml | BSD-3-Clause | python-docx, python-pptx |
| XlsxWriter | BSD-2-Clause | python-pptx |
| et_xmlfile | MIT | openpyxl |
| charset-normalizer | MIT | reportlab |
| typing_extensions | PSF-2.0 | python-docx, python-pptx (already installed with openai) |

All are compatible with shipping pycode as MIT: pycode depends on them and does not copy them into its own package.
The binary wheels bundle native libraries and fonts under their own terms (for example FreeType in Pillow, and a
GPL-with-font-exception font, DarkGarden, in reportlab). Review these again if pycode is ever shipped as a single
bundled executable.

## Tested (Linux only)
- Full suite on Python 3.15.3, run in four batches: 1,976 passed and 1 skipped in total. Two new start-up tests failed
  at first (a fault in the test); after the fix, and after the version floors were settled, the packaging, richfiles
  and image tests were run again and passed.
- Python 3.10 with the lowest allowed library versions: richfiles, images, packaging, skills, mentions.
- Built wheel and sdist (`twine check`), fresh venv on 3.15.3 with wheels only, `pip check`, `--version`, `--help`,
  create and read PDF, Word, Excel, PowerPoint, shrink a 9.7 MB image; the `[all]` form installs too.
- Deleted `lxml`, saw the new message, repaired with the printed command (venv and pipx).

## Not tested
- Windows 11, PowerShell 5.1 and macOS: nothing was run there. Wheel availability is from PyPI resolution only.
- The PowerShell repair command (`& '...' -m pip ...`) is unit-tested as text, not executed.
- The CI workflows were not run on GitHub; the new build step's script was run locally.
- A live model using the skills.
- uv-tool installs, whose environments have no pip, so the printed pip command would not work there.
