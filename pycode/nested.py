"""Find the commands a shell would run from inside a command line: brackets, substitutions, script blocks, backticks,
control statements and cmd's blocks, `for` and `if`.

ONLY for deny and ask rules (and hook conditions). The result is extra text to compare those rules with, so a mistake
on the generous side means one more prompt or block. Allow rules never see it.

This is not a shell parser and not a sandbox: it does not decode strings handed to another program (`bash -c`, `cmd /c`,
`iex`) and does not expand variables.
"""
import re

_SHELLS = ("powershell", "bash", "cmd")


def commands(command, shell=None):
    """Every command `shell` (powershell | bash | sh | cmd) would run in `command`, at any depth. With an unknown shell,
    everything any of them would run."""
    shell = {"sh": "bash"}.get(shell, shell)
    found = {}                                   # an ordered set
    for s in (shell,) if shell in _SHELLS else _SHELLS:
        if s == "cmd":
            _cmd(command, found)
        else:
            _Scanner(command, s, found).run()
    return list(found)


# -- PowerShell and bash ----------------------------------------------------------------------------------------

_SINGLE = {"powershell": "'\u2018\u2019\u201a\u201b", "bash": "'"}
_DOUBLE = {"powershell": '"\u201c\u201d\u201e', "bash": '"'}
# Words in front of a command that are not part of it.
_PREFIX = {
    "bash": re.compile(r"(?:(?:if|then|elif|else|while|until|do|coproc|time(?:\s+-p)?|!)(?:\s+|$))+"),
    "powershell": re.compile(
        r"(?:(?:return|throw|exit)(?:\s+|$)"
        r"|\.\s+"                                                        # dot-sourcing
        r"|\$\w+\s+in\s+"                                                # foreach ($x in <pipeline>)
        r"|(?:\[[\w.\[\], ]*\]\s*)?\$(?:\{[^}]*\}|[\w:.?]+(?:\[[^\]=]*\])?)(?:\s*,\s*\$[\w:]+)*"
        r"\s*(?:[-+*/%]|\?\?)?=\s*)+", re.I),                            # $x = <pipeline>
}
_PARAM = re.compile(r"\s*(?:\[[^\n]*\]\s*)*param\s*", re.I)      # [CmdletBinding()] param
_HASH_KEY = re.compile(r"""(?:\w+|'[^']*'|"[^"]*")\s*=\s*""")            # @{ name = <pipeline> }
_HEREDOC = re.compile(r"""<<(-?)[ \t]*((?:'[^']*'|"[^"]*"|\\.|[^\s;&|<>()'"\\])+)""")


class _Frame:
    """One level of nesting. kind: 'cmd' holds commands, 'str' is a double-quoted string, 'param' is bash's ${...}."""

    def __init__(self, kind, close, start, arith=False, quoted=False, sub=False, hashtable=False):
        self.kind, self.close, self.start = kind, close, start
        self.arith, self.quoted, self.sub, self.hashtable = arith, quoted, sub, hashtable
        self.opened = None                       # where a plain `(` opened this level
        self.case = 0                            # open `case` statements: their `)` closes no bracket


class _Scanner:
    def __init__(self, text, shell, found, expanding=False):
        """`expanding`: `text` is a here-document body, where only substitutions run."""
        self.text, self.shell, self.found = text, shell, found
        self.ps = shell == "powershell"
        self.escape = "`" if self.ps else "\\"
        self.stack = [_Frame("str", None, 0) if expanding else _Frame("cmd", None, 0)]
        self.heredocs = []                       # (delimiter, quoted, strip_tabs) waiting for the end of the line
        self.word = True                         # at the start of a word: only there does `#` begin a comment

    def clean(self, frame, end):
        """The current command of `frame`, without continuation marks and leading keywords."""
        s = self.text[frame.start:end]
        s = re.sub(r"`\r?\n", " ", s) if self.ps else s.replace("\\\n", "")
        s = s.strip()
        while True:                              # `a = $x = return git push`: strip until nothing changes
            before = s
            if self.ps and s.startswith("<#") and "#>" in s:
                s = s[s.index("#>") + 2:].lstrip()
            for pattern in (_PREFIX[self.shell], _HASH_KEY if frame.hashtable else None):
                m = pattern and pattern.match(s)
                if m:
                    s = s[m.end():].lstrip()
            if s == before:
                return s.strip()

    def emit(self, frame, end):
        if frame.kind != "cmd":
            return
        s = self.clean(frame, end)
        if s:
            self.found[s] = None
            if re.match(r"case\b", s):
                frame.case += 1
            elif re.match(r"esac\b", s):
                frame.case -= 1

    def cut(self, frame, end, resume):
        """A separator: the current command ends at `end`, the next one starts at `resume`."""
        self.emit(frame, end)
        frame.start = resume

    def push(self, kind, close, i, width, **kw):
        parent = self.stack[-1]
        kw.setdefault("arith", parent.arith)
        self.stack.append(_Frame(kind, close, i + width, **kw))
        self.word = True
        return i + width

    def run(self):
        i, n = 0, len(self.text)
        while i < n:
            i = self.step(i)
        for frame in reversed(self.stack):       # also what was never closed
            self.emit(frame, n)

    def step(self, i):
        text, f = self.text, self.stack[-1]
        c = text[i]
        if c == self.escape:
            if text[i + 1:i + 2] != "\n":        # a continued line keeps the word state
                self.word = False
            return i + 2
        if f.kind == "str" and f.close and c in _DOUBLE[self.shell]:
            if self.ps and i + 1 < len(text) and text[i + 1] in _DOUBLE[self.shell]:
                return i + 2                     # "" is one literal quote
            self.stack.pop()
            self.word = False
            return i + 1
        # substitutions work both in and outside double quotes
        if text.startswith("$(", i):
            arith = f.arith or text.startswith("$((", i)
            return self.push("cmd", ")", i, 2, sub=True, arith=arith)
        if text.startswith("${", i):
            return self.variable(i)
        if c == "`" and not self.ps:
            return self.backticks(i)
        if f.kind == "str":
            return i + 1
        return self.unquoted(i, f, c)

    def variable(self, i):
        text = self.text
        if self.ps:                              # ${any name}: nothing in it runs
            j = i + 2
            while j < len(text) and text[j] != "}":
                j += 2 if text[j] == "`" else 1
            self.word = False
            return j + 1
        if text[i + 2:i + 3] in (" ", "\t", "\n", "|"):                  # bash 5.3: ${ command; }
            return self.push("cmd", "}", i, 3, sub=True)
        parent = self.stack[-1]
        quoted = parent.kind == "str" or parent.quoted
        return self.push("param", "}", i, 2, quoted=quoted)

    def backticks(self, i):
        text = self.text
        j = i + 1
        while j < len(text) and text[j] != "`":
            j += 2 if text[j] == "\\" else 1
        inner = re.sub(r'\\([`\\$"])' if self.stack[-1].kind == "str" else r"\\([`\\$])", r"\1", text[i + 1:j])
        _Scanner(inner, self.shell, self.found).run()
        self.word = False
        return j + 1

    def skip_quoted(self, i, quotes, escapes):
        """The position after the quote that closes the one opened just before `i`."""
        text = self.text
        while i < len(text):
            if escapes and text[i] == "\\":
                i += 2
            elif text[i] in quotes:
                if self.ps and i + 1 < len(text) and text[i + 1] in quotes:
                    i += 2                       # '' is one literal quote
                else:
                    return i + 1
            else:
                i += 1
        return i

    def unquoted(self, i, f, c):
        text = self.text
        single, double = _SINGLE[self.shell], _DOUBLE[self.shell]
        word, self.word = self.word, False
        if self.ps and c == "@" and i + 1 < len(text) and text[i + 1] in single + double:
            end = self.here_string(i, f)
            if end is not None:
                return end
        if c in single and not f.quoted:
            return self.skip_quoted(i + 1, single, escapes=False)
        if not self.ps and text.startswith("$'", i) and not f.quoted:
            return self.skip_quoted(i + 2, "'", escapes=True)
        if c in double:
            return self.push("str", '"', i, 1)
        if f.kind == "param":
            if c == "}":
                self.stack.pop()
            return i + 1
        if word and not f.arith:
            if c == "#":
                end = text.find("\n", i)
                end = len(text) if end < 0 else end
                self.cut(f, i, end)
                return end
            if self.ps and text.startswith("<#", i):
                end = text.find("#>", i + 2)
                end = len(text) if end < 0 else end + 2
                if not text[f.start:i].strip():
                    f.start = end
                self.word = True
                return end
            if self.ps and text.startswith("--%", i):                    # the rest of the line is passed on as it is
                m = re.compile(r"\n|\||&&").search(text, i)
                return m.start() if m else len(text)
        if c in " \t\r":
            self.word = True
            return i + 1
        if not self.ps and c == "<" and not f.arith:
            if text.startswith("<<<", i):
                self.word = True
                return i + 3
            m = _HEREDOC.match(text, i)
            if m:
                delimiter = m.group(2)
                self.heredocs.append((re.sub(r"""['"\\]""", "", delimiter),
                                      bool(re.search(r"""['"\\]""", delimiter)), m.group(1) == "-"))
                return m.end()
        if c == "\n":
            self.word = True
            self.cut(f, i, i + 1)
            if self.heredocs:
                f.start = self.bodies(i + 1)
                return f.start
            return i + 1
        if c in ";|&":
            self.word = True
            redirect = not self.ps and ((c in "&|" and i and text[i - 1] in "<>") or (c == "&" and text[i + 1:i + 2] == ">"))
            if not redirect:                     # 2>&1, &>file and >| stay in one command
                self.cut(f, i, i + 1)
            return i + 1
        if c == "(":
            before = "" if self.ps else self.clean(f, i)
            if re.match(r"case\b.*\bin\b", before, re.S) or (f.case > 0 and not before and not text.startswith("((", i)):
                self.cut(f, i, i + 1)            # `case x in (a)`: a pattern's own bracket, not a subshell
                return i + 1
            arith = f.arith or text.startswith("((", i)
            end = self.push("cmd", ")", i, 1, arith=arith)
            self.stack[-1].opened = i
            return end
        if c == ")":
            self.word = True
            self.emit(f, i)
            if f.close == ")" and f.case <= 0:
                self.stack.pop()
                self.word = not f.sub            # `$(x)#y` is one word
                parent = self.stack[-1]
                if self.ps and f.opened is not None and _PARAM.fullmatch(self.text, parent.start, f.opened):
                    self.cut(parent, i + 1, i + 1)   # `{param($x) git push}`: the command follows the block
            else:
                f.start = i + 1
            return i + 1
        if c == "{":
            if self.ps:
                return self.push("cmd", "}", i, 1, hashtable=text[i - 1:i] == "@")
            before = self.clean(f, i)
            if text[i + 1:i + 2] in ("", " ", "\t", "\n") and (
                    not before or before.endswith(")") or re.match(r"(function|coproc)\b", before)):
                f.start = i + 1
                return self.push("cmd", "}", i, 1)
            return i + 1
        if c == "}":
            if not self.ps and self.clean(f, i):
                return i + 1                     # an ordinary character in an argument
            self.word = True
            self.emit(f, i)
            if f.close == "}":
                self.stack.pop()
            else:
                f.start = i + 1
            return i + 1
        if c == "," if self.ps else c in "<>":     # PowerShell: `x<#` is one word, not a comment
            self.word = True
        if self.ps and c == "=" and not self.clean(f, i + 1):
            self.word = True                     # `$x=# ...` is a comment
        return i + 1

    def here_string(self, i, f):
        """PowerShell's @"..."@ and @'...'@. None if this is not one."""
        text = self.text
        head = re.compile(r"[ \t\r]*\n").match(text, i + 2)
        if not head:
            return None
        literal = text[i + 1] in _SINGLE["powershell"]
        quotes = (_SINGLE if literal else _DOUBLE)["powershell"]
        tail = re.compile(r"\n[" + quotes + r"]@").search(text, head.end() - 1)
        end, after = (tail.start(), tail.end()) if tail else (len(text), len(text))
        if not literal:
            _Scanner(text[head.end():max(end, head.end())], "powershell", self.found, expanding=True).run()
        return after

    def bodies(self, i):
        """Skip the here-documents that start at `i`; with an unquoted delimiter their substitutions run."""
        text = self.text
        for delimiter, quoted, strip_tabs in self.heredocs:
            start = end = i
            while i < len(text):
                eol = text.find("\n", i)
                eol = len(text) if eol < 0 else eol
                line = text[i:eol]
                end, i = i, eol + 1
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
                end = len(text)
            if not quoted:
                _Scanner(text[start:end], "bash", self.found, expanding=True).run()
        self.heredocs = []
        return min(i, len(text))


# -- cmd.exe ----------------------------------------------------------------------------------------------------

_CMD_WORD = re.compile(r"(if|for|else|do|rem)(?=[\s(/,;=]|$)", re.I)


def _cmd_end(text, i, stop, quotes='"'):
    """The first position from `i` with a character of `stop` outside quotes and not escaped by `^`."""
    quote = None
    while i < len(text):
        c = text[i]
        if quote:
            if c == quote:
                quote = None
        elif c == "^":
            i += 1
        elif c in quotes:
            quote = c
        elif c in stop and not (c == "&" and i and text[i - 1] in "<>"):
            return i
        i += 1
    return len(text)


def _uncaret(text):
    return re.sub(r"\^(.)", r"\1", text, flags=re.S)


def _cmd(text, found):
    """cmd runs brackets only where a command is expected, so follow the command positions."""
    i, depth, n = 0, 0, len(text)
    skip = re.compile(r"[ \t\r\n;,=@&|]*")
    while True:
        i = skip.match(text, i).end()
        if i >= n:
            return
        if text[i] == "(":
            depth, i = depth + 1, i + 1
            continue
        if text[i] == ")" and depth:
            depth, i = depth - 1, i + 1
            continue
        m = _CMD_WORD.match(text, i)
        word = m.group(1).lower() if m else ""
        if word in ("else", "do"):
            i = m.end()
        elif word == "if":
            i = _cmd_condition(text, m.end())
        elif word == "for":
            i = _cmd_for(text, m.end(), found)
        elif word == "rem" or text.startswith("::", i):
            eol = text.find("\n", i)
            i = n if eol < 0 else eol
        else:
            end = _cmd_end(text, i, "&|\n)" if depth else "&|\n")
            command = re.sub(r"\^\r?\n", "", text[i:end]).strip()
            for spelling in (command, _uncaret(command)):
                if spelling:
                    found[spelling] = None
            i = max(end, i + 1)


def _cmd_token(text, i):
    """(start, end) of the next operand of an `if` condition."""
    while i < len(text) and text[i] in " \t":
        i += 1
    start, quote = i, False
    while i < len(text):
        c = text[i]
        if c == '"':
            quote = not quote
        elif not quote and (c in " \t\r\n" or text.startswith("==", i)):
            break
        elif not quote and c == "^":
            i += 1
        i += 1
    return start, i


def _cmd_condition(text, i):
    """Where the command of `if [/i] [not] <condition>` starts."""
    start, end = _cmd_token(text, i)
    while text[start:end].lower() in ("/i", "not"):
        start, end = _cmd_token(text, end)
    if text[start:end].lower() in ("errorlevel", "cmdextversion", "exist", "defined"):
        return _cmd_token(text, end)[1]
    start, after = _cmd_token(text, end)
    if text.startswith("==", start):
        return _cmd_token(text, start + 2)[1]
    if text[start:after].lower() in ("equ", "neq", "lss", "leq", "gtr", "geq"):
        return _cmd_token(text, after)[1]
    return end


def _cmd_for(text, i, found):
    """Where the command after `for ... in (set) do` starts. With /f, a quoted set can be a command too."""
    m = re.compile(r"\sin\s*\(", re.I).search(text, i)
    if not m:
        return i
    close = _cmd_end(text, m.end(), ")", quotes="\"'`")
    options = text[i:m.start()].lower()
    if re.search(r"/f\b", options):
        items = text[m.end():close].strip()
        quote = "`" if "usebackq" in options else "'"
        if len(items) > 1 and items[0] == quote and items[-1] == quote:
            _cmd(_uncaret(items[1:-1]), found)
    do = re.compile(r"\s*do(?=[\s(]|$)", re.I).match(text, close + 1)
    return do.end() if do else close + 1
