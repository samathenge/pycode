"""Deny and ask rules (and hook conditions) also see commands a shell would run from inside another command."""
import json
import os
import shutil
import subprocess

import pytest

from pycode import nested, ui
from pycode.permissions import PermissionManager, could_hide, rule_matches
from test_hooks import block, call, install, script, tool_result

POWERSHELL = [
    "git status (git push)", "echo (git push)", "echo @(git push)", "echo $(git push)", 'echo "$(git push)"',
    "echo \u201c$(git push)\u201d", "(git push)", "& { git push }", ". { git push }", "((git push))", "$(@(git push))",
    "if (1) {git push}", "if ($false) {} else { git push }", "if ($false) {} elseif (git push) {}",
    "foreach ($x in 1) { git push }", "foreach ($x in git push) {}", "for (;;) { git push; break }",
    "while ($true) { git push }", "do { git push } while ($false)", "switch (1) { 1 { git push } }",
    "try { git push } catch {}", "try {} finally { git push }", "1 | % { git push }", "function f { git push }; f",
    "$x = git push", "$x =\ngit push", "[string]$x = git push", "$a, $b = git push", "$h = @{ a = git push }",
    "return git push", "exit (git push)", ". git push", "echo ok\ngit push", "1 # c\ngit push", "<# c #> git push",
    "$x = <# c #> git push", "(git `\npush)", 'echo @"\n$(git push)\n"@', 'echo @"\n"quoted" $(git push)\n"@',
    "echo @'\nx\n'@ (git push)", 'echo "a""b" $(git push)', "echo 'a''b' (git push)", 'echo "a`"b" $(git push)',
    "echo ${a#b}; (git push)", "echo a#; (git push)", "echo `(<# (git push) #>`)", "$x=#@\"\ngit push",
]
BASH = [
    "git status (git push)", "echo @(git push)", "echo $(git push)", 'echo "$(git push)"', "echo `git push`",
    'echo "`git push`"', "(git push)", "{ git push; }", "((git push) )", "cat <(git push)", "echo x > >(git push)",
    "if true; then git push; fi", "if git push; then :; fi", "if false; then :; else git push; fi",
    "for x in 1; do git push; done", "while git push; do :; done", "until git push; do :; done",
    "case a in a) git push;; esac", "case a in\n(a) git push ;;\nesac", 'echo "$(case a in a) git push;; esac)"',
    "case a in a) ((1<<2))\ngit push;; esac", "f() { git push; }; f", "function f { git push; }; f", "! git push",
    "time git push", "coproc { git push; }", "x=$(git push)", "echo ${u:-$(git push)}", "echo \"${u:-'$(git push)'}\"",
    "echo $(( $(git push) 1 ))", "echo $((1<<2))\ngit push", "cat <<EOF\n$(git push)\nEOF", "cat <<-EOF\n\t`git push`\n\tEOF",
    "cat <<'EOF'\nx\nEOF\ngit push", "cat <<EOF; (git push)\nx\nEOF", "true\ngit push", "true # c\ngit push",
    "echo \\#; (git push)", "echo a\\ #; (git push)", "echo $(true)#; (git push)", "echo $(true # )\ngit push)",
    "echo `echo \\`git push\\``", "(git \\\npush)", "${ git push; }", "true <<< $(git push)", "echo $'a\\'b' $(git push)",
]
CMD = [
    "(git push)", "( git push )", "((git push))", "echo a & (git push)", "echo a | (git push)", "@git push",
    "(echo a\ngit push)", "if 1==1 git push", "if 1==1 (git push)", 'if "a"=="a" git push', "if a == a git push",
    "if /i not a EQU b git push", "if not exist nothing git push", "if defined PATH (git push)",
    "if errorlevel 0 git push", "if 1==2 (echo a) else git push", "if 1==2 (echo a) else (git push)",
    "for %i in (a b) do git push", "for %i in (a) do (git push)", "for /l %i in (1,1,2) do @git push",
    "for /f %i in ('git push') do echo %i", 'for /f "usebackq" %i in (`git push`) do echo %i',
    "for /f %i in ('echo a ^& git push') do echo %i", "for %i in (a) do if 1==1 (git push)", "(git pu^sh)",
]
NOT_RUN = {
    "powershell": ['git commit -m "explain (git push)"', "echo '$(git push)'", "echo '(git push)'", "echo ok # (git push)",
                   "# $(git push)", "<# (git push) #>", 'echo "(git push)"', 'echo "`$(git push)"', "echo `(git push`)",
                   "echo `git push`", "echo @'\n$(git push)\n'@", 'echo @"\n(git push)\n"@', "echo \u2018$(git push)\u2019",
                   "echo ${git push}", "echo --% (git push)"],
    "bash": ['git commit -m "explain (git push)"', "echo '$(git push)'", "echo '(git push)'", "echo ok # $(git push)",
             "# (git push)", 'echo "(git push)"', 'echo "\\$(git push)"', "echo \\$\\(git push\\)", "echo $'$(git push)'",
             "echo ${u:-'$(git push)'}", "echo { git push }", "cat <<'EOF'\n$(git push)\n(git push)\nEOF",
             "cat <<EOF\n(git push)\ngit push\nEOF",
             "git commit -m \"$(cat <<'EOF'\nexplain (git push)\n$(git push)\nEOF\n)\""],
    "cmd": ['git commit -m "explain (git push)"', "echo (git push)", "echo @(git push)", "echo $(git push)",
            "echo '$(git push)'", "echo `git push`", "echo ^(git push^)", "rem (git push)", ":: (git push)",
            'if 1==1 echo "(git push)"', "for %i in ('git push') do echo %i", 'for /f %i in ("git push") do echo %i'],
}
FORMS = [("powershell", c) for c in POWERSHELL] + [("bash", c) for c in BASH] + [("cmd", c) for c in CMD]


def manager(tmp_path, kind, shell, rule="bash(git push*)"):
    m = PermissionManager(tmp_path)
    m.shell = shell
    assert m.add(kind, rule) is None
    return m


@pytest.mark.parametrize("kind,decision", [("deny", "deny"), ("ask", "prompt")])
@pytest.mark.parametrize("shell,command", FORMS)
def test_hidden_command_is_matched(tmp_path, kind, decision, shell, command):
    for s in (shell, None):                      # an unknown shell reads at least as strictly
        assert manager(tmp_path, kind, s).check("bash", {"command": command}) == decision, s


def test_sh_reads_like_bash(tmp_path):
    assert manager(tmp_path, "deny", "sh").check("bash", {"command": "echo `git push`"}) == "deny"


@pytest.mark.parametrize("shell,command", [(s, c) for s, cases in NOT_RUN.items() for c in cases])
def test_text_that_cannot_run_is_not_matched(tmp_path, shell, command):
    assert manager(tmp_path, "deny", shell).check("bash", {"command": command}) == "ask"


@pytest.mark.parametrize("command", ['git commit -m "explain (git push)"', "echo '$(git push)'", "echo ok # (git push)"])
def test_text_that_cannot_run_with_an_unknown_shell(tmp_path, command):
    assert manager(tmp_path, "deny", None).check("bash", {"command": command}) == "ask"


@pytest.mark.parametrize("command", ["iex 'git push'", 'cmd /c "git push"', "bash -c 'git push'", "$g = 'git'; & $g push",
                                     "\\git push", "FOO=1 git push", "> log git push"])
def test_documented_limits(tmp_path, command):
    """Not a sandbox. If one of these starts matching, update the limits in CHANGES-brief9.md."""
    assert manager(tmp_path, "deny", None).check("bash", {"command": command}) == "ask"


def test_nested_command_gets_the_usual_normalising(tmp_path):
    m = manager(tmp_path, "deny", "powershell", "bash(python -m pip install*)")
    assert m.check("bash", {"command": "echo (python   -I -m  pip install x)"}) == "deny"


def test_deny_still_beats_ask_and_allow(tmp_path):
    m = manager(tmp_path, "deny", "bash")
    m.add("ask", "bash(git*)")
    m.add("allow", "bash")
    assert m.check("bash", {"command": "echo $(git push)"}) == "deny"
    assert m.check("bash", {"command": "echo $(git log)"}) == "prompt"


def test_allow_rules_do_not_see_hidden_commands(tmp_path):
    m = manager(tmp_path, "allow", "bash")
    assert m.check("bash", {"command": "git push"}) == "allow"
    for command in ("(git push)", "echo $(git push)", "! git push"):
        assert m.check("bash", {"command": command}) == "ask", command


@pytest.mark.parametrize("shell", ["powershell", "bash", "cmd", None])
def test_odd_input_does_not_raise(shell):
    for command in ["", "(", ")", "}", '"', "'", "`", "$(", "${", '@"\n', "<<", "<<EOF", "if", "for /f %i in (", "a ^", "a \\",
                    "(" * 3000 + "git push" + ")" * 3000]:
        nested.commands(command, shell)


# -- hook conditions ---------------------------------------------------------------------------------------------

def test_hook_condition_matching(tmp_path):
    args = {"command": "echo $(git push)"}
    assert rule_matches("bash(git push*)", "bash", args, shell="bash")
    assert not rule_matches("bash(git push*)", "bash", args, extended=False, shell="bash")
    assert not rule_matches("bash(git push*)", "bash", {"command": "echo `git push`"}, shell="powershell")


@pytest.mark.parametrize("command,shell,expected", [
    ("echo $(git push)", "bash", True), ("echo `x`", "bash", True), ("a\nb", "bash", True), ("(x)", "powershell", True),
    ("if 1==1 x", "cmd", True), ("echo hi > log.txt", "bash", False), ('echo "(x)"', "bash", False), ("a && b", None, False),
])
def test_could_hide(command, shell, expected):
    assert could_hide(command, shell) is expected


def _decide(decision):
    out = json.dumps({"hookSpecificOutput": {"permissionDecision": decision}})
    return f"print({out!r})"


@pytest.mark.parametrize("condition", ["bash(*)", "bash(echo*)", "bash(git push*)"])
def test_hook_allow_is_ignored_when_something_could_be_hidden(agent, tmp_path, condition):
    cfg = block("PreToolUse", script(tmp_path, "allow.py", _decide("allow")))
    cfg["PreToolUse"][0]["hooks"][0]["if"] = condition
    hm = install(agent, cfg)
    assert hm.pre_tool("bash", {"command": "echo (git push)"}).decision != "allow"


def test_hook_allow_still_works_for_a_plain_command(agent, tmp_path):
    cfg = block("PreToolUse", script(tmp_path, "allow.py", _decide("allow")))
    cfg["PreToolUse"][0]["hooks"][0]["if"] = "bash(git push*)"
    hm = install(agent, cfg)
    assert hm.pre_tool("bash", {"command": "git push origin"}).decision == "allow"


def test_hook_condition_that_blocks_sees_hidden_commands(agent, server, tmp_path, monkeypatch):
    cfg = block("PreToolUse", script(tmp_path, "deny.py", _decide("deny")))
    cfg["PreToolUse"][0]["hooks"][0]["if"] = "bash(echo hidden*)"
    install(agent, cfg)
    monkeypatch.setattr(ui.console, "input", lambda *a, **k: "n")
    server.script = [call("bash", command="(echo hidden)"), {"text": "ok"}]
    agent.run_turn("go")
    assert "denied by a hook" in tool_result(server)


# -- against a real bash -------------------------------------------------------------------------------------------

@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs a real bash (on Windows it can be the WSL launcher)")
def test_everything_bash_runs_is_found(tmp_path):
    ran = []
    fake = 'git() { [ "$1" = push ] || return 0; [ -e "$LOG" ] && return 1; : > "$LOG"; }\n'      # succeeds once, so loops end
    for i, command in enumerate(c for c in BASH + NOT_RUN["bash"] if not c.startswith("${ ")):      # needs bash 5.3
        log = tmp_path / f"log{i}"
        subprocess.run(["bash", "-c", fake + "export -f git\n" + command], cwd=tmp_path, env=dict(os.environ, LOG=str(log)),
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        if log.exists():
            ran.append(command)
    assert ran, "the fake git never ran"
    assert not [c for c in ran if c in NOT_RUN["bash"]]
    assert not [c for c in ran if not any(x.startswith("git push") for x in [c, *nested.commands(c, "bash")])]


@pytest.mark.parametrize("command", [
    "& {param($x) git push} 1", "& { param() git push }", "function f { [CmdletBinding()] param($a, $b) git push }; f",
    "& {param(\n$x = (1)\n) git push}",
])
def test_command_after_a_param_block_is_denied(tmp_path, command):
    p = PermissionManager(tmp_path)
    p.shell = "powershell"
    assert p.add("deny", "bash(git push*)", "session") is None
    assert p.check("bash", {"command": command}) == "deny"
