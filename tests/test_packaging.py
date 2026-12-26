"""Packaging, workflows, release script and README checks. Offline; no secrets."""
import fnmatch
import importlib
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:          # Python 3.10
    import tomli as tomllib

yaml = pytest.importorskip("yaml")
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version

import pycode
from pycode.providers import PROVIDERS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
check_version_tag = importlib.import_module("check_version_tag")
changelog_notes = importlib.import_module("changelog_notes")

PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
PROJECT = PYPROJECT["project"]
DIST_NAME = PROJECT["name"]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def load_workflow(name):
    text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
    return text, yaml.safe_load(text)


def triggers(wf):
    return wf.get("on", wf.get(True))        # YAML 1.1 reads a bare `on` as True


# ---- metadata -----------------------------------------------------------

def test_version_is_pep440_and_read_from_the_package():
    Version(pycode.__version__)
    assert PROJECT["dynamic"] == ["version"] or "version" in PROJECT["dynamic"]
    assert PYPROJECT["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "pycode.__version__"}


def test_required_metadata_keys_exist():
    for key in ("name", "description", "readme", "requires-python", "license", "license-files", "authors", "keywords", "classifiers", "urls", "dependencies", "scripts"):
        assert PROJECT.get(key), key
    assert PROJECT["license"] == "MIT"
    assert PROJECT["scripts"]["pycode"] == "pycode.cli:main"        # `scott` is an alias; see the scott tests below
    assert not any(c.startswith("License ::") for c in PROJECT["classifiers"])      # deprecated next to an SPDX license
    for key in ("Homepage", "Source", "Issues", "Changelog"):
        assert "github.com/samathenge/pycode" in PROJECT["urls"][key]
    assert {"pdf", "office", "images", "all", "dev", "release"} <= set(PROJECT["optional-dependencies"])
    assert {"build", "twine"} <= set(PROJECT["optional-dependencies"]["release"])
    setuptools_req = PYPROJECT["build-system"]["requires"][0]
    assert Version(re.search(r"[\d.]+", setuptools_req).group(0)) >= Version("77")        # SPDX license support


def test_distribution_name_is_not_the_taken_pypi_name():
    assert DIST_NAME != "pycode"


def test_requires_python_matches_classifiers_and_ci_matrix():
    spec = SpecifierSet(PROJECT["requires-python"])
    classifier_versions = sorted(c.rsplit(" :: ", 1)[1] for c in PROJECT["classifiers"] if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", c))
    assert classifier_versions
    for v in classifier_versions:
        assert spec.contains(Version(v + ".0")), v
    _, ci = load_workflow("ci.yml")
    matrix = [str(v) for v in ci["jobs"]["test"]["strategy"]["matrix"]["python"]]
    for v in matrix:
        assert spec.contains(Version(v + ".0")), v
        assert v in classifier_versions, v
    lowest = min(classifier_versions, key=lambda v: int(v.split(".")[1]))
    assert lowest in matrix                                   # the oldest supported Python is tested
    assert not spec.contains(Version("3.9.99"))


# ---- file libraries -------------------------------------------------------

FILE_LIBRARIES = {"pypdf", "python-docx", "openpyxl", "python-pptx", "pillow", "reportlab", "xlrd", "pypdfium2"}


def names(requirements):
    return {Requirement(r).name.lower() for r in requirements}


def test_file_libraries_are_normal_dependencies():
    assert FILE_LIBRARIES <= names(PROJECT["dependencies"])
    assert not any(Requirement(r).marker for r in PROJECT["dependencies"] if Requirement(r).name.lower() in FILE_LIBRARIES)
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").split()
    assert sorted(lines) == sorted(PROJECT["dependencies"])


def test_old_extra_names_still_exist():
    for extra in ("pdf", "office", "images", "all"):
        assert names(PROJECT["optional-dependencies"][extra]) <= names(PROJECT["dependencies"]), extra


@pytest.mark.parametrize("argv", [["--help"], ["--version"]])
def test_file_libraries_are_not_imported_at_startup(tmp_path, argv):
    code = (
        "import sys\n"
        "from pycode.cli import main\n"
        "try:\n"
        f"    main({argv!r})\n"
        "except SystemExit as e:\n"
        "    assert not e.code, e.code\n"
        "heavy = {'pypdf', 'docx', 'openpyxl', 'pptx', 'PIL', 'reportlab', 'lxml', 'xlrd', 'pypdfium2'}\n"
        "print('LOADED', sorted(heavy & {m.split('.')[0] for m in sys.modules}))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, cwd=str(tmp_path), env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == "LOADED []", r.stdout


# ---- package data ---------------------------------------------------------

def test_every_bundled_skill_file_is_matched_by_package_data():
    patterns = PYPROJECT["tool"]["setuptools"]["package-data"]["pycode"]
    files = [p.relative_to(ROOT / "pycode").as_posix() for p in (ROOT / "pycode" / "bundled_skills").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    assert {Path(f).parent.name for f in files} >= {"docx", "xlsx", "pptx"}
    for f in files:
        assert any(fnmatch.fnmatch(f, pat) for pat in patterns), f


def test_built_wheel_contains_the_bundled_skills(tmp_path):
    pytest.importorskip("build")
    r = subprocess.run([sys.executable, "-m", "build", "--wheel", "--outdir", str(tmp_path), str(ROOT)], capture_output=True, text=True, timeout=280)
    if r.returncode != 0:
        pytest.skip("could not build a wheel here (probably offline): " + (r.stderr or r.stdout)[-200:])
    names = zipfile.ZipFile(next(tmp_path.glob("*.whl"))).namelist()
    for n in ("docx", "xlsx", "pptx"):
        assert f"pycode/bundled_skills/{n}/SKILL.md" in names
    assert any(n.endswith("LICENSE") for n in names)
    entry = next(n for n in names if n.endswith(".dist-info/entry_points.txt"))
    listed = zipfile.ZipFile(next(tmp_path.glob("*.whl"))).read(entry).decode("utf-8")
    assert "pycode = pycode.cli:main" in listed and "scott = pycode.cli:main" in listed


# ---- scripts/check_version_tag.py ----------------------------------------

@pytest.mark.parametrize("tag,version,ok", [
    ("v0.4.0b13", "0.4.0b13", True),
    ("v0.4.0b13", "0.4.0b13", True),
    ("v1.0.0", "1.0.0", True),
    ("v0.4.0-beta", "0.4.0b13", False),
    ("0.4.0b13", "0.4.0b13", False),
    ("v0.4.0b12", "0.4.0b13", False),
    ("v0.4.1", "0.4.0b13", False),
    ("", "0.4.0b13", False),
    ("   ", "0.4.0b13", False),
    ("vv0.4.0b13", "0.4.0b13", False),
    ("vnonsense", "0.4.0b13", False),
])
def test_check_version_tag(tag, version, ok):
    got, msg = check_version_tag.check(tag, version)
    assert got is ok and msg


def test_check_version_tag_reads_the_real_package_version():
    assert check_version_tag.package_version() == pycode.__version__
    assert check_version_tag.check("v" + pycode.__version__)[0]
    assert not check_version_tag.check("v0.4.0-beta")[0]


def test_check_version_tag_command_line():
    ok = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_version_tag.py"), "v" + pycode.__version__], capture_output=True, text=True)
    bad = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_version_tag.py"), "v0.4.0-beta"], capture_output=True, text=True)
    none = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_version_tag.py")], capture_output=True, text=True)
    assert ok.returncode == 0 and bad.returncode == 1 and none.returncode == 1
    assert "0.4.0" in bad.stderr


def test_changelog_notes():
    text = "# Changelog\n\n## [Unreleased]\n\n## [0.4.0b13]\n\n- a\n- b\n\n## [0.4.0b12]\n\n- old\n"
    assert changelog_notes.section(text, "0.4.0b13") == "- a\n- b"
    assert changelog_notes.section(text, "9.9.9") is None          # Unreleased is empty here
    assert changelog_notes.section("## [Unreleased]\n\n- x\n", "9.9.9") == "- x"
    assert changelog_notes.section((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), pycode.__version__)


# ---- workflows ------------------------------------------------------------

WORKFLOWS = ["ci.yml", "release.yml"]
PUBLISH_JOBS = {"publish-testpypi", "publish-pypi"}


@pytest.mark.parametrize("name", WORKFLOWS)
def test_workflow_basics(name):
    text, wf = load_workflow(name)
    assert isinstance(wf, dict) and wf["jobs"]
    assert "pull_request_target" not in text
    assert wf["permissions"] == {"contents": "read"}
    for bad in ("password:", "PYPI_TOKEN", "secrets.PYPI", "TWINE_PASSWORD"):
        assert bad not in text
    for job_name, job in wf["jobs"].items():
        assert isinstance(job.get("timeout-minutes"), int), job_name
        for step in job.get("steps", []):
            if "uses" in step:
                action = step["uses"]
                assert action.startswith(("actions/", "pypa/gh-action-pypi-publish@")), action
                assert re.search(r"@[0-9a-f]{40}$", action), action               # pinned to a full commit SHA
            run = step.get("run", "")
            assert "${{ github.event" not in run, (job_name, step.get("name"))
            assert "${{ github." not in run and "${{ matrix." not in run, (job_name, step.get("name"))      # use env: instead


def test_id_token_only_in_publish_jobs_and_contents_write_only_in_release_job():
    _, wf = load_workflow("release.yml")
    for name, job in wf["jobs"].items():
        perms = job.get("permissions", {})
        assert ("id-token" in perms) == (name in PUBLISH_JOBS), name
        if "id-token" in perms:
            assert perms["id-token"] == "write"
        assert ("contents" in perms) == (name == "github-release"), name
        if name == "github-release":
            assert perms["contents"] == "write"
    _, ci = load_workflow("ci.yml")
    assert all("permissions" not in j for j in ci["jobs"].values())


def test_release_triggers_and_publish_conditions():
    _, wf = load_workflow("release.yml")
    on = triggers(wf)
    assert on["push"]["tags"] == ["v*"] and "workflow_dispatch" in on and "branches" not in on["push"]
    jobs = wf["jobs"]
    assert jobs["publish-testpypi"]["if"] == "github.event_name == 'workflow_dispatch'"
    assert jobs["publish-testpypi"]["environment"]["name"] == "testpypi"
    assert "test.pypi.org" in jobs["publish-testpypi"]["steps"][-1]["with"]["repository-url"]
    assert jobs["publish-pypi"]["if"] == "github.event_name == 'push' && github.ref_type == 'tag'"
    assert jobs["publish-pypi"]["environment"]["name"] == "pypi"
    last = jobs["publish-pypi"]["steps"][-1]
    assert last["uses"].startswith("pypa/gh-action-pypi-publish@") and last["with"]["attestations"] is True
    assert "repository-url" not in last["with"]
    assert jobs["github-release"]["if"] == "github.event_name == 'push' && github.ref_type == 'tag'" and jobs["github-release"]["needs"] == "publish-pypi"
    for j in ("publish-testpypi", "publish-pypi"):
        assert jobs[j]["needs"] == "build"
    build_text = str(jobs["build"])
    assert "check_version_tag.py" in build_text and "twine check" in build_text


def test_ci_triggers_matrix_and_build_job():
    text, wf = load_workflow("ci.yml")
    on = triggers(wf)
    assert on["push"]["branches"] == ["main"] and on["pull_request"]["branches"] == ["main"] and "workflow_dispatch" in on
    assert wf["concurrency"]["cancel-in-progress"] is True
    assert set(wf["jobs"]["test"]["strategy"]["matrix"]["os"]) == {"ubuntu-latest", "windows-latest"}
    assert "3.12" in [str(v) for v in wf["jobs"]["test"]["strategy"]["matrix"]["python"]]
    build = str(wf["jobs"]["build"])
    for needle in ("python -m build", "twine check", "pycode --version", "pycode --help", "bundled_skills", "read_rich"):
        assert needle in build, needle
    assert "secrets." not in text


def test_workflows_name_the_distribution_consistently():
    _, wf = load_workflow("release.yml")
    for j in ("publish-testpypi", "publish-pypi"):
        assert wf["jobs"][j]["environment"]["url"].endswith("/" + DIST_NAME), j


# ---- README ---------------------------------------------------------------

def test_readme_install_command_uses_the_distribution_name():
    assert f"pipx install --pip-args=\"--pre\" {DIST_NAME}" in README
    assert f"python -m pip install --pre {DIST_NAME}" in README
    assert f"{DIST_NAME}[all]" in README and f"{DIST_NAME}[pdf]" in README
    assert not re.search(r"pip install (--pre )?\"?pycode(\[|\s|\"|$)", README.replace("pip install -e", ""))
    assert f"pypi.org/project/{DIST_NAME}/" in README and f"pypi/v/{DIST_NAME}" in README


def test_readme_providers_table_matches_the_code():
    section = README.split("## Providers", 1)[1].split("\n## ", 1)[0]
    rows = [[c.strip().strip("`") for c in line.strip().strip("|").split("|")] for line in section.splitlines() if line.startswith("| `")]
    expected = [[name, url, key or "(none)", model] for name, (url, key, model) in PROVIDERS.items()]
    assert rows == expected


def test_readme_keeps_its_sections_and_new_ones_exist():
    headings = set(re.findall(r"^#{2,3} (.+)$", README, re.M))
    for h in ("Install", "Run", "Providers", "Bundled skills and extras", "Safety model on one screen", "Where pycode keeps its files",
              "Permissions", "Skills", "Web tools", "MCP servers", "Saved sessions", "Deleting files is safe", "Development", "Quickstart (60 seconds)"):
        assert h in headings, h
    assert "Windows Terminal" in README
    for doc in ("RELEASING.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md"):
        assert (ROOT / doc).is_file()


def test_gitignore_has_the_build_and_cache_entries():
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    for entry in ("dist/", ".venv/", "*.egg-info/", "build/", ".pytest_cache/", ".pycode/"):
        assert entry in lines, entry


# ---- --version ------------------------------------------------------------

def test_version_flag_prints_the_package_version(capsys):
    from pycode.cli import main
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    assert capsys.readouterr().out.strip() == f"pycode {pycode.__version__}"


def test_version_flag_from_the_command_line(tmp_path):
    r = subprocess.run([sys.executable, "-m", "pycode", "--version"], capture_output=True, text=True, timeout=60, cwd=str(tmp_path),
                       env={**__import__("os").environ, "PYTHONPATH": str(ROOT), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)})
    assert r.returncode == 0 and r.stdout.strip() == f"pycode {pycode.__version__}"


# ---- the `scott` alias command --------------------------------------------

def test_scripts_define_pycode_and_scott():
    assert {"pycode", "scott"} <= set(PROJECT["scripts"])


def test_scott_and_pycode_point_to_the_same_target():
    assert PROJECT["scripts"]["scott"] == PROJECT["scripts"]["pycode"] == "pycode.cli:main"


def test_ci_build_job_runs_scott_version():
    _, ci = load_workflow("ci.yml")
    build = str(ci["jobs"]["build"])
    assert "scott --version" in build and "pycode --version" in build


def test_scott_is_only_a_command_alias():
    assert not (ROOT / "scott").exists()                       # no second import package
    assert PROJECT["name"] == DIST_NAME != "scott"
    assert PYPROJECT["tool"]["setuptools"]["packages"] == ["pycode"]
    assert "`scott`" in README and "use `pycode`" in README


def test_every_action_is_pinned_to_a_full_commit_sha():
    """A moving tag (v4, release/v1) can be re-pointed at attacker code; the publish job holds the PyPI identity."""
    import re
    import pathlib
    for wf in pathlib.Path(".github/workflows").glob("*.yml"):
        for n, line in enumerate(wf.read_text(encoding="utf-8").splitlines(), 1):
            m = re.match(r"\s*(?:- )?uses:\s*(\S+)(.*)$", line)
            if not m or m.group(1).startswith("./"):
                continue
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", m.group(1)), f"{wf.name}:{n}: {m.group(1)} is not pinned to a commit SHA"
            assert re.search(r"#\s*v\d+\.\d+\.\d+", m.group(2)), f"{wf.name}:{n}: add the version as a trailing comment (# vX.Y.Z)"
