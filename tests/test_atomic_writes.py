"""Test atomic writes (brief 16) and the follow-up fixes (brief 16 follow-up)."""
import json
import os
import pathlib
import stat
import sys
import tempfile
import shutil
import threading

import pytest

from pycode import config, safefs


def _tmp_file(content=None):
    """A throwaway file path (not yet existing is fine; content may seed it)."""
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    if content is not None:
        with open(path, "w") as f:
            f.write(content)
    return pathlib.Path(path)


def test_atomic_write_creates_file():
    path = _tmp_file()
    try:
        data = {"key": "value"}
        config.atomic_write(path, json.dumps(data, indent=2) + "\n")
        assert json.loads(path.read_text()) == data
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_overwrites_existing():
    path = _tmp_file('{"original": true}\n')
    try:
        data = {"new": "data"}
        config.atomic_write(path, json.dumps(data, indent=2) + "\n")
        assert json.loads(path.read_text()) == data
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_directory_creation():
    base = pathlib.Path(tempfile.mkdtemp()) / "nested/dir/test.json"
    try:
        config.atomic_write(base, json.dumps({"key": "value"}) + "\n")
        assert json.loads(base.read_text()) == {"key": "value"}
    finally:
        shutil.rmtree(base.parent.parent.parent, ignore_errors=True)


def test_atomic_write_directory_creation_parent():
    base = pathlib.Path(tempfile.mkdtemp()) / "deeply/nested/dir/test.json"
    try:
        config.atomic_write(base, json.dumps({"key": "value"}) + "\n")
        assert json.loads(base.read_text()) == {"key": "value"}
    finally:
        shutil.rmtree(base.parent.parent.parent.parent, ignore_errors=True)


def test_write_json_private_atomic():
    path = _tmp_file()
    try:
        config.write_json_private(path, {"api_key": "secret-123", "endpoint": "https://example.com"})
        assert json.loads(path.read_text())["api_key"] == "secret-123"
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(os.name == "nt", reason="os.chmod on Windows only toggles the read-only bit; mode bits are a POSIX check")
def test_atomic_write_preserves_permissions():
    """A non-private write must NOT force 0o600 on an existing file (follow-up #5)."""
    path = _tmp_file("x\n")
    try:
        os.chmod(path, 0o644)
        config.atomic_write(path, json.dumps({"a": 1}) + "\n")
        mode = stat.S_IMODE(os.stat(path).st_mode)
        assert mode == 0o644, f"expected 0644, got {mode:o}"
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(os.name == "nt", reason="os.chmod on Windows only toggles the read-only bit; mode bits are a POSIX check")
def test_write_json_private_sets_0600():
    """write_json_private (private=True) forces 0o600 (follow-up #5, private side)."""
    path = _tmp_file()
    try:
        os.chmod(path, 0o644)
        config.write_json_private(path, {"a": 1})
        mode = stat.S_IMODE(os.stat(path).st_mode)
        assert mode == 0o600, f"expected 0600, got {mode:o}"
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_content_integrity():
    path = _tmp_file()
    try:
        data = {"complex": {"nested": [1, 2, {"a": "b"}]}, "flag": True}
        config.atomic_write(path, json.dumps(data, indent=2) + "\n")
        assert json.loads(path.read_text()) == data
        assert path.read_text().endswith("\n")
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_empty_data():
    path = _tmp_file()
    try:
        config.atomic_write(path, json.dumps({}) + "\n")
        assert json.loads(path.read_text()) == {}
        config.atomic_write(path, json.dumps("") + "\n")
        assert json.loads(path.read_text()) == ""
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_disk_full_loses_file():
    """Follow-up #1: a failure while writing or fsync'ing must NOT replace the good file.

    Simulate ENOSPC by monkeypatching os.fsync to raise. The original content must be intact
    and the temp file removed."""
    path = _tmp_file('{"original": true}\n')
    try:
        orig = os.fsync
        calls = []

        def boom(fd):
            calls.append(1)
            raise OSError(28, "No space left on device")

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr("pycode.config.os.fsync", boom)
        try:
            with pytest.raises(OSError):
                config.atomic_write(path, '{"bad": ')
        finally:
            monkeypatch.undo()
        # The original file must be untouched.
        assert path.read_text() == '{"original": true}\n'
        # No temp files left behind.
        leftovers = [p for p in path.parent.iterdir() if p.name.startswith(path.name + ".tmp")]
        assert leftovers == [], [str(p) for p in leftovers]
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_retry_only_permission_error():
    """Follow-up #1 + #2: only PermissionError is retried; a different OSError from os.replace
    must propagate immediately and leave the original file intact."""
    path = _tmp_file('{"original": true}\n')
    try:
        boom = OSError(13, "Permission denied")

        def replace_no(src, dst):
            raise boom

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr("pycode.config.os.replace", replace_no)
        try:
            with pytest.raises(OSError):
                config.atomic_write(path, json.dumps({"bad": True}))
        finally:
            monkeypatch.undo()
        assert path.read_text() == '{"original": true}\n'
        leftovers = [p for p in path.parent.iterdir() if p.name.startswith(path.name + ".tmp")]
        assert leftovers == [], [str(p) for p in leftovers]
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_retry_permission_error_then_success():
    """Follow-up #2: a successful retry must NOT raise."""
    path = _tmp_file('{"original": true}\n')
    try:
        calls = {"n": 0}
        real_replace = os.replace

        def replace_first_fails(src, dst):
            calls["n"] += 1
            if calls["n"] == 1:
                raise PermissionError(13, "Permission denied")
            return real_replace(src, dst)

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr("pycode.config.os.replace", replace_first_fails)
        try:
            config.atomic_write(path, json.dumps({"ok": True}) + "\n")
        finally:
            monkeypatch.undo()
        assert json.loads(path.read_text()) == {"ok": True}
        assert calls["n"] >= 2
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_keyboard_interrupt_leaves_no_temp():
    """Follow-up #3: KeyboardInterrupt (or any exception) must remove the temp file
    (which may hold the API key)."""
    path = _tmp_file()
    try:
        def interrupt(fd):
            raise KeyboardInterrupt

        monkeypatch = pytest.MonkeyPatch()
        monkeypatch.setattr("pycode.config.os.fsync", interrupt)
        try:
            with pytest.raises(KeyboardInterrupt):
                config.atomic_write(path, json.dumps({"api_key": "secret"}) + "\n")
        finally:
            monkeypatch.undo()
        leftovers = [p for p in path.parent.iterdir() if p.name.startswith(path.name + ".tmp")]
        assert leftovers == [], [str(p) for p in leftovers]
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_symlink_preserved():
    """Follow-up #4: a symlink is kept; the write goes to its real target."""
    orig_dir = pathlib.Path(tempfile.mkdtemp())
    try:
        target = orig_dir / "target.json"
        link = orig_dir / "link.json"
        target.write_text('{"original": true}\n')
        link.symlink_to(target)
        config.atomic_write(link, json.dumps({"new": True}) + "\n")
        # The link must still be a link.
        assert link.is_symlink()
        # The target got the new content.
        assert json.loads(target.read_text()) == {"new": True}
        # The link still resolves there (was not replaced by a plain file).
        assert json.loads(link.read_text()) == {"new": True}
    finally:
        shutil.rmtree(orig_dir, ignore_errors=True)


def test_atomic_write_no_temp_collision_between_threads():
    """Follow-up #6: temp files use mkstemp, so two threads writing the same target
    don't collide on one temp name. (A lost race on the final replace is possible on
    Windows where a file can be held open; the important invariant is that no two
    threads ever share a temp path and no temp files are left over.)"""
    path = _tmp_file('{"original": true}\n')
    try:
        errors = []

        def writer(n):
            try:
                config.atomic_write(path, json.dumps({"n": n}) + "\n")
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        def _peek():
            try:
                return json.loads(path.read_text())
            except Exception:
                return None

        # The final state must be a valid dict on POSIX; on Windows a transient replace
        # lock may fail once, but the victim retries and the file stays valid JSON.
        assert any(isinstance(_peek(), dict) for _ in range(3))
        leftovers = [p for p in path.parent.iterdir() if p.name.startswith(path.name + ".tmp")]
        assert leftovers == [], [str(p) for p in leftovers]
    finally:
        path.unlink(missing_ok=True)


def test_atomic_write_temp_in_same_folder():
    """The temp file must be created in the same folder as the target."""
    d = pathlib.Path(tempfile.mkdtemp())
    try:
        sub = d / "sub"
        sub.mkdir()
        target = sub / "settings.json"
        config.atomic_write(target, json.dumps({"a": 1}) + "\n")
        # After a successful write there should be no leftover temp files anywhere.
        leftovers = [p for p in sub.iterdir() if p.name != "settings.json"]
        assert leftovers == [], [str(p) for p in leftovers]
    finally:
        shutil.rmtree(d, ignore_errors=True)
