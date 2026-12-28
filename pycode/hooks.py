"""Hooks: commands you configure that pycode runs at certain moments (before/after a tool, when you submit a prompt, ...).

Config shape (the same as Claude Code's, so existing blocks work), in `settings.json` / `config.json`:

    {"hooks": {"PreToolUse": [{"matcher": "bash|edit_file",
                               "hooks": [{"type": "command", "command": "...", "timeout": 30, "if": "bash(git *)",
                                          "onFailure": "block"}]}]}}

Events: PreToolUse, PostToolUse, UserPromptSubmit, SessionStart, SessionEnd, Stop (end of a turn), SubagentStop. Other event names are accepted
and ignored (with one note) so shared files keep working. Only handlers of type "command" run.

A handler gets one JSON object on stdin (ASCII-escaped UTF-8): session_id, cwd, permission_mode, hook_event_name, and for tool events
tool_name (pycode's name), tool_input, tool_use_id (and `agent` when a subagent made the call); PostToolUse adds tool_response (clipped); UserPromptSubmit adds prompt; SubagentStop has agent and result;
SessionStart adds source; SessionEnd adds reason. Environment: PYCODE_PROJECT_DIR (and CLAUDE_PROJECT_DIR, the same value).

Exit code 0 = go on (a JSON object on stdout is interpreted; plain text from UserPromptSubmit/SessionStart becomes context).
Exit code 2 = blocking error: PreToolUse does not run the call and tells the model why (stderr), UserPromptSubmit rejects the prompt,
PostToolUse passes stderr to the model as feedback. Any other code: one warning, then carry on. JSON on exit 0 for PreToolUse:
{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow|deny|ask", "permissionDecisionReason": "...",
"additionalContext": "..."}}, top-level "systemMessage" is shown to you. `allow` skips the prompt but never overrides a deny rule.

Hooks are code chosen by whoever wrote the settings file. Hooks from a project's files need a one-time trust confirmation (per
project path and content hash; any change asks again) and do not run at all when pycode can't ask (-p). pycode never creates or
edits hooks.
"""
import json
import os
import re
import subprocess
import threading
from collections import namedtuple

from . import keyguard
from . import permissions, settings, trust, ui
from .outbuf import HeadTail
from .shell import kill_tree

EVENTS = ("PreToolUse", "PostToolUse", "UserPromptSubmit", "SessionStart", "SessionEnd", "Stop", "SubagentStop")
TOOL_EVENTS = ("PreToolUse", "PostToolUse")
DEFAULT_TIMEOUT, MAX_TIMEOUT, OUT_CAP, CONTEXT_CAP = 30, 600, 10_000, 10_000
CLAUDE_NAME = {"bash": "Bash", "edit_file": "Edit", "write_file": "Write", "notebook_edit": "NotebookEdit", "read_file": "Read", "glob": "Glob", "grep": "Grep",
               "list_dir": "LS", "web_fetch": "WebFetch", "web_search": "WebSearch"}
_NAME_LIST = re.compile(r"^[\w\- ,|]+$")


def _norm(name):
    n = name.strip().lower()
    return permissions.ALIASES.get(n, n)


class Matcher:
    """Matches a tool name. Empty, `*` or missing = everything; letters/digits/_/-/spaces/commas/| = a list of exact names
    (Claude Code's names like Bash or Edit are mapped to ours); anything else is a regular expression (unanchored search),
    tried against our tool name and Claude Code's name for it."""

    def __init__(self, text):
        t = (text or "").strip()
        self.text, self.error, self.names, self.regex = t, None, None, None
        self.everything = t in ("", "*")
        if self.everything:
            return
        if _NAME_LIST.match(t):
            self.names = {_norm(n) for n in re.split(r"[,|]", t) if n.strip()}
        else:
            try:
                self.regex = re.compile(t)
            except re.error as e:
                self.error = f"invalid regular expression ({e})"

    def matches(self, tool, extended=True):
        """`extended=False` leaves out the file-edit names that notebook_edit also answers to."""
        if self.everything:
            return True
        if self.error:
            return False
        names = {tool, CLAUDE_NAME.get(tool)} - {None}
        if extended and tool == "notebook_edit":          # a hook that guards file edits guards notebook edits too
            names |= {"edit_file", "Edit", "write_file", "Write"}
        if self.names is not None:
            return any(_norm(n) in self.names for n in names)
        return any(self.regex.search(n) for n in names)


class Handler:
    def __init__(self, entry):
        self.event, self.source, raw = entry.event, entry.source, entry.handler
        self.matcher = Matcher(entry.matcher)
        self.command = raw.get("command") if isinstance(raw.get("command"), str) else ""
        t = raw.get("timeout", DEFAULT_TIMEOUT)
        self.timeout = min(max(float(t), 1.0), float(MAX_TIMEOUT)) if isinstance(t, (int, float)) and not isinstance(t, bool) else DEFAULT_TIMEOUT
        self.if_rule = raw.get("if") if isinstance(raw.get("if"), str) and raw.get("if").strip() else None
        self.on_failure = "block" if raw.get("onFailure") == "block" else "continue"
        self.type = raw.get("type", "command")
        self.problem = None
        if self.event not in EVENTS:
            self.problem = f"event {self.event} is not supported yet (ignored)"
        elif self.type != "command":
            self.problem = f"handler type '{self.type}' is not supported (only 'command'); ignored"
        elif not self.command.strip():
            self.problem = "no command; ignored"
        elif self.matcher.error:
            self.problem = f"matcher: {self.matcher.error}; ignored"
        elif self.if_rule and not permissions.parse_rule(self.if_rule):
            self.problem = f"'if' is not a valid rule ({self.if_rule}); ignored"
        self.state = "active"

    @property
    def project_level(self):
        return self.source.project_level

    def short(self, n=70):
        c = " ".join(self.command.split())
        return c if len(c) <= n else c[: n - 3] + "..."


class HookResult:
    def __init__(self):
        self.blocked, self.reason, self.decision = False, "", None
        self.context, self.feedback, self.messages = [], [], []

    @property
    def additional_context(self):
        return "\n".join(self.context)[:CONTEXT_CAP]


Outcome = namedtuple("Outcome", "rc out err timed_out error")


def run_command(spec, command, stdin_bytes, timeout, cwd, env):
    """Run one hook command in the configured shell. Writes stdin from a thread (a hook that never reads it can't hang us),
    caps what it reads back, kills the whole process tree on timeout."""
    if spec.name == "powershell" and command.lstrip().startswith(('"', "'")):
        command = "& " + command.lstrip()          # a quoted path alone is just a string in PowerShell: call it
    kw = dict(cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        proc = subprocess.Popen(spec.argv(command, track_cwd=False), **kw)
    except OSError as e:
        return Outcome(None, b"", b"", False, f"could not start: {e}")
    out, err = HeadTail(OUT_CAP * 2, OUT_CAP * 2), HeadTail(OUT_CAP * 2, OUT_CAP * 2)

    def drain(stream, sink):
        clean = keyguard.Stream(binary=True)
        try:
            while True:
                chunk = stream.read1(65536)
                if not chunk:
                    break
                sink.add(clean.feed(chunk))                      # keep reading (so the hook never blocks); only the start and end are kept
        except (OSError, ValueError):
            pass
        sink.add(clean.flush())

    def feed():
        try:
            proc.stdin.write(stdin_bytes)
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass

    threads = [threading.Thread(target=drain, args=(proc.stdout, out), daemon=True),
               threading.Thread(target=drain, args=(proc.stderr, err), daemon=True),
               threading.Thread(target=feed, daemon=True)]
    for t in threads:
        t.start()
    timed_out, rc = False, None
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        try:
            proc.wait(5)
        except Exception:
            pass
    except KeyboardInterrupt:
        kill_tree(proc)
        raise
    for t in threads:
        t.join(timeout=3)
    return Outcome(rc, out.take(), err.take(), timed_out, None)


def _text(b):
    return b.decode("utf-8", errors="replace")


def _clip(text):
    """At most about OUT_CAP characters: the start and the end, with a marker for what was left out."""
    if len(text) <= OUT_CAP:
        return text
    half = OUT_CAP // 2
    return f"{text[:half]}\n[... {len(text) - OUT_CAP} characters of hook output dropped ...]\n{text[-half:]}"


def _json_object(text):
    text = text.strip()
    if not text.startswith("{"):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


class HookManager:
    def __init__(self, agent):
        self.agent = agent
        self.handlers = []        # everything configured (active and not)
        self.project_state = "none"      # none | trusted | untrusted | declined
        self.notes = []
        self._warned = set()
        self._disabled = set()

    # -- loading and trust --------------------------------------------------------------------------
    def load(self, interactive=False):
        """Read the settings files and decide which hooks may run. Project-level hooks (and project allow rules) need one trust
        confirmation, asked here when `interactive` (see trust.py); without a terminal they stay off and this says so.
        Returns lines to show the user."""
        ws = self.agent.ws
        lines = list(trust.review(self.agent, interactive))
        st = settings.load(ws.root)
        lines += list(st.warnings)
        entries = st.hook_entries()
        self.handlers = [Handler(e) for e in entries]
        self._disabled = set()
        project = [h for h, e in zip(self.handlers, entries) if e.source.project_level]
        self.project_state = "none"
        for h in self.handlers:
            h.state = "ignored" if h.problem else "active"
        if project:
            dig = settings.hooks_digest([e for e in entries if e.source.project_level])
            if settings.is_trusted(ws.root, "hooks", dig):
                self.project_state = "trusted"
            else:
                self.project_state = "declined" if interactive else "untrusted"
                for h in project:
                    if h.state == "active":
                        h.state = "untrusted"
                n = sum(1 for h in project if h.state == "untrusted")
                if n:
                    lines.append(f"{n} project hook(s) were not run because this folder isn't trusted"
                                 + (" (you declined)." if interactive else " (pycode can't ask without a terminal; start it interactively here once to review them).")
                                 + " /hooks shows them.")
        for h in self.handlers:
            if h.problem:
                key = f"{h.source.label}:{h.event}:{h.problem}"
                if key not in self._warned:
                    self._warned.add(key)
                    lines.append(f"hook ({h.event}, {h.source.label}): {h.problem}.")
        return lines

    def retrust(self):
        """/trust: ask again for the current project hooks and allow rules."""
        return self.load(interactive=True)

    def active(self, event):
        return [h for h in self.handlers if h.event == event and h.state == "active" and id(h) not in self._disabled]

    def has(self, event):
        return bool(self.active(event))

    def describe(self):
        """Lines for /hooks."""
        if not self.handlers:
            return ["No hooks configured. Add a \"hooks\" block to .pycode/settings.json or ~/.pycode/config.json (see the README)."]
        out = []
        for h in self.handlers:
            state = h.state if id(h) not in self._disabled else "disabled (it failed)"
            extra = f"   [if {h.if_rule}]" if h.if_rule else ""
            note = f"   <{h.problem}>" if h.problem else ""
            out.append(f"{h.event:<17} {h.matcher.text or '*':<14} {h.short()}{extra}   ({h.source.label}; {state}){note}")
        if self.project_state in ("untrusted", "declined"):
            out.append("Project hooks are not trusted. Run /trust to review and trust them (and the project's allow rules).")
        return out

    # -- running ----------------------------------------------------------------------------------------
    def _warn(self, key, msg):
        if key not in self._warned:
            self._warned.add(key)
            ui.console.print(msg, style="dim yellow", markup=False, highlight=False)

    def _payload(self, event, extra):
        a = self.agent
        d = {"session_id": a.session_id or a.run_id, "cwd": str(a.ws.root), "permission_mode": a.mode, "hook_event_name": event}
        d.update(extra)
        return d

    def run(self, event, extra=None, tool=None, args=None):
        res = HookResult()
        todo = self.active(event)
        if not todo:
            return res
        payload = json.dumps(self._payload(event, extra or {}), default=str).encode("utf-8")
        ws = self.agent.ws
        env = dict(ws.shell._env(), PYCODE_PROJECT_DIR=str(ws.root), CLAUDE_PROJECT_DIR=str(ws.root), PYCODE_HOOK_EVENT=event)
        shell = getattr(ws.shell.spec, "name", None)          # None: read the command as strictly as any shell would
        for h in todo:
            if event in TOOL_EVENTS:
                if not h.matcher.matches(tool):
                    continue
                if h.if_rule and not permissions.rule_matches(h.if_rule, tool, args or {}, shell=shell):
                    continue
            # A match made only through an extension (notebook_edit counting as a file edit, a bare `python`/`pip`
            # spelling, a hidden command) may block or ask, never approve. Nor may a hook with a condition approve a
            # command that could run something hidden: the condition doesn't vouch for that part.
            may_allow = event not in TOOL_EVENTS or (h.matcher.matches(tool, extended=False) and (
                not h.if_rule or (permissions.rule_matches(h.if_rule, tool, args or {}, extended=False) and not (
                    tool == "bash" and permissions.could_hide(str((args or {}).get("command", "")), shell)))))
            outcome = run_command(ws.shell.spec, h.command, payload, h.timeout, ws.root, env)
            self._apply(event, h, outcome, res, may_allow)
            if res.blocked:
                break
        for m in res.messages:
            ui.console.print(m, style="dim", markup=False, highlight=False)
        return res

    def _apply(self, event, h, o, res, may_allow=True):
        key = f"{id(h)}"
        if o.timed_out or o.error:
            why = f"timed out after {h.timeout:g}s" if o.timed_out else o.error
            self._warn(key + "fail", f"hook {event} '{h.short(50)}' {why}.")
            if h.on_failure == "block" and event in ("PreToolUse", "UserPromptSubmit"):
                res.blocked, res.reason = True, f"the hook '{h.short(50)}' {why} and is set to block on failure"
            return
        out, err = _clip(_text(o.out).strip()), _clip(_text(o.err).strip())
        if o.rc == 2:
            msg = err or out or "blocked by a hook (exit code 2)"
            if event in ("PreToolUse", "UserPromptSubmit"):
                res.blocked, res.reason, res.decision = True, msg, "deny"
            elif event == "PostToolUse":
                res.feedback.append(msg)
            else:
                res.messages.append(f"hook {event}: {msg}")
            return
        if o.rc != 0:
            first = (err.splitlines() or [""])[0][:200]
            self._warn(key + "rc", f"hook {event} '{h.short(50)}' exited with code {o.rc}" + (f": {first}" if first else "") + " (ignored).")
            return
        data = _json_object(out)
        if data is None:
            if out and event in ("UserPromptSubmit", "SessionStart"):
                res.context.append(out)
            return
        if isinstance(data.get("systemMessage"), str) and data["systemMessage"].strip():
            res.messages.append(data["systemMessage"].strip()[:2000])
        hso = data.get("hookSpecificOutput") if isinstance(data.get("hookSpecificOutput"), dict) else {}
        ctx = hso.get("additionalContext", data.get("additionalContext"))
        if isinstance(ctx, str) and ctx.strip():
            res.context.append(ctx.strip())
        if event == "PreToolUse":
            decision = str(hso.get("permissionDecision", "")).lower()
            reason = str(hso.get("permissionDecisionReason", "")).strip()
            if decision == "deny":
                res.blocked, res.reason, res.decision = True, reason or "denied by a hook", "deny"
            elif decision == "ask":
                res.decision = "ask"
            elif decision == "allow" and may_allow and res.decision != "ask":
                res.decision = "allow"
        elif str(data.get("decision", "")).lower() == "block":
            reason = str(data.get("reason", "")).strip() or "blocked by a hook"
            if event == "UserPromptSubmit":
                res.blocked, res.reason = True, reason
            elif event == "PostToolUse":
                res.feedback.append(reason)

    # -- events ----------------------------------------------------------------------------------------------
    def pre_tool(self, name, args, tool_use_id=None, agent=None):
        extra = {"tool_name": name, "tool_input": args, "tool_use_id": tool_use_id}
        if agent:
            extra["agent"] = agent                  # set when a subagent makes the call
        return self.run("PreToolUse", extra, name, args)

    def post_tool(self, name, args, result, tool_use_id=None, agent=None):
        extra = {"tool_name": name, "tool_input": args, "tool_use_id": tool_use_id, "tool_response": str(result)[:OUT_CAP]}
        if agent:
            extra["agent"] = agent
        return self.run("PostToolUse", extra, name, args)

    def subagent_stop(self, agent, result):
        return self.run("SubagentStop", {"agent": agent, "result": str(result)[:OUT_CAP]})

    def user_prompt(self, text):
        return self.run("UserPromptSubmit", {"prompt": text})

    def session_start(self, source):
        return self.run("SessionStart", {"source": source})

    def session_end(self, reason):
        return self.run("SessionEnd", {"reason": reason})

    def stop(self):
        return self.run("Stop", {})


def fire_session(agent, event, arg):
    """Run SessionStart ('startup', 'resume', 'clear') or SessionEnd ('exit', 'clear') hooks. Context a SessionStart hook
    returns is handed to the model with the next prompt. Never raises."""
    hm = agent.hooks
    if not hm or not hm.has(event):
        return
    try:
        res = hm.session_start(arg) if event == "SessionStart" else hm.session_end(arg)
    except KeyboardInterrupt:
        return
    if event == "SessionStart" and res.additional_context:
        agent.notes.append("A SessionStart hook added this context: " + res.additional_context)
