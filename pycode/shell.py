"""Shell execution: live output, a working directory that persists between calls, timeouts and
Ctrl-C that kill the whole process tree, and background jobs (dev servers and the like).

Shell choice: PowerShell (then cmd.exe) on Windows, bash (then sh) elsewhere. Environment
variables set by one command do NOT carry over to the next; the working directory does.
"""
import atexit
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .errors import ToolError

MARKER = "__PYCODE_CWD__"

_POSIX_TRAP = "trap 'printf \"\\n%s%%s\\n\" \"$PWD\"' EXIT\n" % MARKER
_PS_PRE = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'\n"
_PS_POST = ("\n$__ok = $?\n"
            "$__rc = if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0) { $LASTEXITCODE } elseif ($__ok) { 0 } else { 1 }\n"
            "Write-Output (\"`n%s\" + (Get-Location).Path)\nexit $__rc\n") % MARKER


# Without the cwd trailer (hooks, background jobs) PowerShell -Command would turn any native exit code (2, 3, ...) into 1.
_PS_EXIT = ("\n$__ok = $?\n"
            "$__rc = if ($null -ne $LASTEXITCODE -and $LASTEXITCODE -ne 0) { $LASTEXITCODE } elseif ($__ok) { 0 } else { 1 }\n"
            "exit $__rc\n")


class ShellSpec:
    def __init__(self, name, exe):
        self.name = name      # bash | sh | powershell | cmd
        self.exe = exe

    @property
    def label(self):
        return {"powershell": "PowerShell", "cmd": "cmd.exe"}.get(self.name, self.name)

    @property
    def reports_exit_code(self):
        return self.name != "cmd"

    def argv(self, command, track_cwd=True):
        if self.name in ("bash", "sh"):
            return [self.exe, "-c", (_POSIX_TRAP + command) if track_cwd else command]
        if self.name == "powershell":
            script = _PS_PRE + command + (_PS_POST if track_cwd else _PS_EXIT)
            return [self.exe, "-NoProfile", "-NonInteractive", "-Command", script]
        tail = f" & echo. & echo {MARKER}%cd%" if track_cwd else ""
        return [self.exe, "/d", "/s", "/c", command + tail]


def _find(name):
    if name == "powershell":
        return shutil.which("pwsh") or shutil.which("powershell")
    if name == "cmd":
        return os.environ.get("COMSPEC") or shutil.which("cmd")
    return shutil.which(name)


def detect_shell(pref="auto"):
    pref = (pref or "auto").lower()
    pref = {"pwsh": "powershell"}.get(pref, pref)
    if pref in ("bash", "sh", "powershell", "cmd"):
        exe = _find(pref)
        if exe:
            return ShellSpec(pref, exe)
    order = ["powershell", "cmd"] if os.name == "nt" else ["bash", "sh"]
    for name in order:
        exe = _find(name)
        if exe:
            return ShellSpec(name, exe)
    raise ToolError("No usable shell found (looked for " + ", ".join(order) + ").")


def kill_tree(proc):
    """Kill a process and everything it started."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


class Job:
    def __init__(self, jid, command, proc, log_path, logf):
        self.id, self.command, self.proc, self.log_path, self.logf = jid, command, proc, log_path, logf
        self.pos = 0
        self.started = time.time()

    @property
    def status(self):
        rc = self.proc.poll()
        return "running" if rc is None else f"exited with code {rc}"


class ShellManager:
    def __init__(self, root, allow_outside=False, pref="auto"):
        self.root = Path(root)
        self.allow_outside = allow_outside
        self.cwd = self.root
        self.spec = detect_shell(pref)
        self.jobs = {}
        self._n = 0
        self._log_dir = None
        atexit.register(self.shutdown)

    # -- helpers ---------------------------------------------------------------
    def _env(self):
        env = dict(os.environ)
        env.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", GIT_PAGER="cat", PAGER="cat", GIT_TERMINAL_PROMPT="0")
        return env

    def _popen(self, argv, stdout):
        kw = dict(cwd=str(self.cwd), env=self._env(), stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.STDOUT)
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            kw["start_new_session"] = True
        return subprocess.Popen(argv, **kw)

    def _split_marker(self, text):
        last = None
        for last in re.finditer(re.escape(MARKER) + r"(.*)", text):
            pass
        if not last:
            return text, None
        cwd = last.group(1).strip()
        return (text[:last.start()] + text[last.end():]).rstrip("\n"), cwd

    def _update_cwd(self, new):
        if not new:
            return ""
        try:
            p = Path(new).resolve()
        except OSError:
            return ""
        if not p.is_dir():
            return ""
        if not self.allow_outside and p != self.root and self.root not in p.parents:
            self.cwd = self.root
            return "(a directory change outside the project was undone)"
        self.cwd = p
        return ""

    def cwd_label(self):
        try:
            return self.cwd.relative_to(self.root).as_posix() or "."
        except ValueError:
            return str(self.cwd)

    # -- foreground ----------------------------------------------------------------
    def run(self, command, timeout=120, on_line=None):
        """Run a command, streaming lines to on_line. Returns (returncode, output, timed_out, note)."""
        proc = self._popen(self.spec.argv(command, track_cwd=True), subprocess.PIPE)
        lines = []

        def reader():
            held = None   # a blank line is held back: the cwd marker is always preceded by one we added
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").replace("\r\n", "\n")
                lines.append(line)
                if not on_line or MARKER in line:
                    continue
                if held is not None:
                    on_line(held)
                    held = None
                if line.strip() == "":
                    held = line
                else:
                    on_line(line)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        deadline = time.monotonic() + timeout
        timed_out = False
        try:
            while True:
                try:
                    proc.wait(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() > deadline:
                        timed_out = True
                        kill_tree(proc)
                        proc.wait()
                        break
        except KeyboardInterrupt:
            kill_tree(proc)
            proc.wait()
            raise
        t.join(1.0)
        text, new_cwd = self._split_marker("".join(lines))
        note = self._update_cwd(new_cwd)
        return proc.returncode, text, timed_out, note

    # -- background jobs ---------------------------------------------------------------
    def start_background(self, command):
        if self._log_dir is None:
            self._log_dir = Path(tempfile.mkdtemp(prefix="pycode-jobs-"))
        self._n += 1
        jid = f"bg{self._n}"
        log_path = self._log_dir / f"{jid}.log"
        logf = open(log_path, "wb")
        proc = self._popen(self.spec.argv(command, track_cwd=False), logf)
        self.jobs[jid] = Job(jid, command, proc, log_path, logf)
        return jid

    def _job(self, jid):
        job = self.jobs.get(str(jid))
        if not job:
            known = ", ".join(self.jobs) or "none"
            raise ToolError(f"No background job '{jid}'. Known jobs: {known}")
        return job

    def output(self, jid):
        """New output since the last call, plus the job's status."""
        job = self._job(jid)
        with open(job.log_path, "rb") as f:
            f.seek(job.pos)
            data = f.read()
        job.pos += len(data)
        status = job.status
        if job.proc.poll() is not None and not job.logf.closed:
            job.logf.close()
        return status, data.decode("utf-8", "replace").replace("\r\n", "\n")

    def kill(self, jid):
        job = self._job(jid)
        if job.proc.poll() is None:
            kill_tree(job.proc)
            try:
                job.proc.wait(timeout=5)
            except Exception:
                pass
        if not job.logf.closed:
            job.logf.close()
        return job.status

    def list_jobs(self):
        return [(j.id, j.status, j.command) for j in self.jobs.values()]

    def shutdown(self):
        for job in self.jobs.values():
            if job.proc.poll() is None:
                kill_tree(job.proc)
            try:
                job.logf.close()
            except Exception:
                pass
        if self._log_dir:
            shutil.rmtree(self._log_dir, ignore_errors=True)
            self._log_dir = None
