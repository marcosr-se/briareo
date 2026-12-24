"""How the commands of Windows are read: those of PowerShell and those of cmd.

What they do is judged by the same rules as the rest, in ``rules.py``, which gives itself here
as the reader. As there, nothing is executed, and what cannot be known is said.
"""

from __future__ import annotations

import base64
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .rules import _Reader

_UNKNOWN, _DOWNLOADED, _DECODED = "\x10", "\x11", "\x12"  # as in rules.py
_LISTS = str.maketrans("", "", "@")
_BLOCK = "\x15"  # before the code between braces, which has already been read
_MARKS = str.maketrans("", "", _UNKNOWN + _DOWNLOADED + _DECODED)

# The short names, with the cmdlet that each one is.
_ALIASES = {short: name for name, shorts in {
    "remove-item": "rm ri del erase rd rmdir", "get-childitem": "ls dir gci", "get-content": "cat gc type", "set-content": "sc",
    "add-content": "ac", "clear-content": "clc", "copy-item": "cp copy cpi", "move-item": "mv move mi", "rename-item": "ren rni",
    "new-item": "ni", "set-item": "si", "get-item": "gi", "invoke-expression": "iex", "invoke-webrequest": "iwr curl wget", "invoke-restmethod": "irm",
    "invoke-command": "icm", "start-process": "start saps", "stop-process": "kill spps", "set-location": "cd sl chdir", "push-location": "pushd",
    "pop-location": "popd", "write-output": "echo write", "foreach-object": "% foreach", "where-object": "? where", "tee-object": "tee",
    "set-itemproperty": "sp", "clear-item": "cli", "set-variable": "sv set", "new-alias": "nal", "set-alias": "sal", "get-process": "ps gps",
    "import-module": "ipmo", "invoke-item": "ii", "start-job": "sajb", "resolve-path": "rvpa", "get-location": "pwd gl", "remove-itemproperty": "rp", "out-host": "oh",
    "new-itemproperty": "", "out-file": "", "join-path": "", "split-path": "", "get-item-property": "gp",
}.items() for short in shorts.split()}
# The parameters that take a value that is not what the cmdlet works on.
_ASIDE = ("-filter", "-include", "-exclude", "-erroraction", "-ea", "-value", "-encoding", "-name", "-itemtype", "-type", "-propertytype", "-stream", "-depth",
          "-delimiter", "-method", "-headers", "-body", "-useragent", "-contenttype", "-warningaction", "-credential", "-verb", "-windowstyle",
          "-argumentlist", "-args", "-workingdirectory", "-outfile", "-o", "-destination", "-dest", "-newname", "-inputobject", "-variable", "-width")
_VARIABLES = {
    "home": "~", "env:userprofile": "~", "env:home": "~", "env:homepath": "~", "env:homedrive": "", "env:appdata": "~/AppData/Roaming",
    "env:localappdata": "~/AppData/Local", "env:temp": "~/AppData/Local/Temp", "env:tmp": "~/AppData/Local/Temp", "env:systemdrive": "C:",
    "env:systemroot": "C:/Windows", "env:windir": "C:/Windows", "env:programfiles": "C:/Program Files", "env:programdata": "C:/ProgramData",
    "env:public": "C:/Users/Public", "env:onedrive": "~/OneDrive", "env:username": "user", "env:comspec": "cmd.exe", "pshome": "C:/Windows/System32",
    "profile": "~/Documents/PowerShell/profile.ps1", "true": "True", "false": "False", "null": "", "pid": "0",
}
_PROFILE = re.compile(r"\$profile(?:\.\w+)?", re.IGNORECASE)
_NAME = re.compile(r"\$(?:\{([^}\n]{1,200})\}|((?:env:|global:|script:|local:|private:|using:)?\w+|[$?^_]))", re.IGNORECASE)
_BLANK = re.compile(r"(?:[ \t\r\f\v\u00a0]|`\r?\n)*+")
_BARE = re.compile(r"[^\s'\"\u2018-\u201f`$(){},;|&<>@\[]+")
_REDIRECT = re.compile(r"[*1-6]?(>>?)(&[12])?")
_ASSIGN = re.compile(r"[ \t]*([-+*/%]|\?\?)?=(?![=])")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "", "a": "", "b": "", "e": "", "f": "", "v": ""}
_SINGLE, _DOUBLE = "'\u2018\u2019\u201a\u201b", '"\u201c\u201d\u201e'  # PowerShell takes the curly ones too
_WHICH, _SPLAT = re.compile(r"\[(\d{1,2})\]"), re.compile(r"(?i)@args\b")
_KEYWORDS = {"if", "elseif", "else", "while", "until", "do", "for", "foreach", "switch", "try", "catch", "finally", "trap", "function", "filter",
             "param", "begin", "process", "end", "return", "throw", "exit", "break", "continue", "workflow", "class", "using", "in", "data"}

_FETCHES = re.compile(r"(?i)download(?:string|data|file)|\.getstringasync|\.openread\(|\bwebclient\b.*\.open|\.getasync\(|\.responsetext|winhttp")
_DECODES = re.compile(r"(?i)frombase64string|\bfromhexstring|gzipstream|deflatestream")
_RUNS = re.compile(r"(?i)scriptblock\]::create|\.invoke\(|invokescript\(|\.invokereturnasis\(|\]::load\(|executioncontext")
_DELETES = re.compile(r"(?i)(?:directory|file)\]::delete\(\s*+([^,)]+)(,)?")
_WRITES = re.compile(r"(?i)file\]::(?:write|append|create|copy|move|replace)\w*\(\s*+([^,)]*)")
_PRESSES = re.compile(r"(?i)\.send(?:keys|wait)\(|\]::send(?:wait)?\(|\.appactivate\(|\b(?:keybd_event|mouse_event|sendinput|setcursorpos)\b|\binvokepattern\b")
_KILLS = re.compile(r"(?i)briareo\S{0,60}\.(?:kill|closemainwindow)\(")
_SETS_PATH = re.compile(r"(?i)\]::setenvironmentvariable\(\s*+['\"]?path\b[^)]{0,300}\b(?:user|machine)\b")
_SAVES = re.compile(r"(?i)\.downloadfile\w*\(\s*+[^,)]{0,2000}+,\s*+([^,)]{1,2000})")
_STARTS = re.compile(r"(?i)process\]::start\(\s*+([^)]{0,2000})|wscript\.shell[^()]{0,200}\.(?:run|exec)\(\s*+([^)]{0,2000})")
_STARTS_APART = re.compile(r"(?i)win32_process[^()]{0,40}\.create\(\s*+([^,)]{0,2000})")
_FOLDER = re.compile(r"(?i)\[[\w.]{1,40}\]::getfolderpath\(\s*(\w+)\s*\)")
_FOLDERS = {"startup": "~/AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup", "mydocuments": "~/Documents", "personal": "~/Documents",
            "desktop": "~/Desktop", "desktopdirectory": "~/Desktop", "mypictures": "~/Pictures", "mymusic": "~/Music", "myvideos": "~/Videos",
            "userprofile": "~", "applicationdata": "~/AppData/Roaming", "localapplicationdata": "~/AppData/Local"}
_EACH = re.compile(r"(?i)\s*\(\s*\$(\w+)\s+in\b")
_DEFINES = re.compile(r"\s*(?:global:|script:)?([\w-]+)\s*(?:\(([^()]*)\))?\s*\{")
_PARAMETERS = re.compile(r"(?i)\s*(?:\[cmdletbinding\([^()]*\)\]\s*)?param\s*\(((?:[^()]|\([^()]*\))*)\)")
_ITEMS = re.compile(r" , |\n")
# What is said of a function or of its parameters, and each of these with what it is if it is not given.
_SAID = re.compile(r"(?i)\[(?:cmdletbinding|parameter|alias|outputtype|validate\w+|supportswildcards|diagnostics\.codeanalysis\.\w+)\b(?:\([^()\n]{0,1000}\))?\]")
_PARAMETER = re.compile(r"(?i)(\[switch\]\s*)?\$(\w+)(?:\s*=\s*(\"[^\"\n]*\"|'[^'\n]*'|[^\s,)]+))?")
# A path written with the bars of Windows, and not a text that has one of them.
_WITH_BARS = re.compile(r"[^\s\\\"'|<>;&()\[\]{}*?^=,]*(?:\\[^\\\"'|<>;&()\[\]{}^\n]+)+\\?")
# The services that protect Windows, and the settings of its registry that do.
_GUARDS = {"windefend", "mpssvc", "wscsvc", "sense", "securityhealthservice"}
_GUARD_SETTINGS = {"enablelua": ("0", "0x0"), "disableantispyware": ("1", "0x1"), "disablerealtimemonitoring": ("1", "0x1")}
_SOCKET = re.compile(r"(?i)net\.sockets\.(?:tcp|udp)client|net\.sockets\.socket")


def windows_path(path: str) -> str:
    """Written with the bars of the others, as the rules want it."""
    path = path.replace("\\", "/")
    # What the system adds so that a path is not looked at.
    path = re.sub(r"^//(?:localhost|127\.0\.0\.1|[?.]/unc/localhost)/([A-Za-z])\$(?=/|$)", r"\1:", path, flags=re.IGNORECASE)
    return re.sub(r"^//[?.]/(?=[A-Za-z]:)|^(?:microsoft\.powershell\.core/)?(?:filesystem|registry)::", "", path, flags=re.IGNORECASE)


def _bars(args: list[str]) -> list[str]:
    """For a program that is not of Windows, whose rules want the others."""
    return [windows_path(arg) if "\\" in arg and _WITH_BARS.fullmatch(arg) else arg for arg in args]


def _is(arg: str, name: str, least: int = 2) -> bool:
    """Whether an argument is that parameter, which can be cut short, as in -Rec or -Recurse:$true."""
    given = arg.partition(":")[0].lower().replace("\u2013", "-").replace("\u2014", "-")
    return len(given) >= least and given[:1] == "-" and name.startswith(given)


def _on(args: list[str], name: str, least: int = 2) -> bool:
    return any(_is(arg, name, least) and not arg.lower().endswith(":false") for arg in args)


def _value(args: list[str], *names: str) -> str:
    """What is given to a parameter, or nothing."""
    for at, arg in enumerate(args):
        if any(_is(arg, name, min(4, len(name))) for name in names):
            joined = arg.partition(":")[2]
            return joined or (args[at + 1] if at + 1 < len(args) else "")
    return ""


def _operands(args: list[str]) -> list[str]:
    """What a cmdlet works on."""
    found, skip = [], False
    for arg in args:
        if skip:
            skip = False
        elif re.match(r"[-\u2013\u2014][A-Za-z]", arg):
            name, joined, value = arg.partition(":")
            if joined and re.match(r"(?i)-(?:l|pa|fi)", name) and value:
                found.append(value)
            skip = not joined and len(name) > 2 and any(one.startswith(name.lower()) for one in _ASIDE) and not re.match(r"(?i)-(?:path|recurse|force|re|fo)", name)
        elif arg and arg[:1] != _BLOCK:
            found.append(arg)
    return found


def _guards(reader: _Reader, key: str, words: list[str]) -> None:
    """What is changed in the registry that is not known by where it is."""
    low = [word.lower() for word in words]
    if key.lower().rstrip("/").endswith("/environment") and "path" in low:
        reader._find("path")
    if any(name in low and not set(off).isdisjoint(low) for name, off in _GUARD_SETTINGS.items()):
        reader._find("windows-protection")


class PowerShell:
    """Reads a text once, from left to right, as rules.py does with that of the other shells."""

    def __init__(self, reader: _Reader, text: str, given: str | None = None) -> None:
        self.reader, self.text, self.at, self.given = reader, text, 0, given
        self.variables = reader.shell_variables
        self.top = text is reader.whole

    def run(self) -> str:
        """Judge all of it. Returns what it would print."""
        self.reader._spend(len(self.text))
        return self._list("")

    # Reading

    def _list(self, closing: str) -> str:
        self.reader._deeper()
        text, printed, given = self.text, [], self.given
        start = True  # of a command
        words: list[str] = []
        called = expression = False
        target: tuple[str, bool] | None = None  # the variable that gets the result
        top = self.top and not closing

        files: list[str] = []  # where the output of the command goes

        def done(piped: bool) -> None:
            nonlocal words, called, expression, target, given, start, files
            if self.top:
                self.reader.at = self.at
            out = self._command(words, called, expression, given) if words else ""
            for file in files:
                self.reader.changes(file, out or None)
            files = []
            if piped:
                given = out
            else:
                if target:
                    name, more = target
                    self.variables[name] = self.variables.get(name, "") + out if more else out
                elif out:
                    printed.append(out)
                given, target = self.given, None
            words, called, expression, start = [], False, False, True

        while True:
            at = self.at = _BLANK.match(text, self.at).end()
            char = text[at:at + 1]
            if start and not words and not target and given is self.given:
                if top:
                    self.reader.begin = at
            if text[at:at + 2] == "<#":
                end = text.find("#>", at)
                self.at = len(text) if end < 0 else end + 2
                continue
            if not char or char == closing:
                done(False)
                if closing and not char:
                    raise self.reader.Unreadable
                self.at += 1
                self.reader.depth -= 1
                return "\n".join(printed)
            if char == "#" and (at == 0 or text[at - 1] in " \t\r\n;(){}|"):
                end = text.find("\n", at)
                self.at = len(text) if end < 0 else end
                continue
            if char in "\n;":
                self.at += 1
                # A pipe can go on in the next line.
                if char == "\n" and (more := re.match(r"\s*+\|(?!\|)", text[self.at:self.at + 200])):
                    self.at += more.end() - 1
                    continue
                done(False)
                continue
            if text[at:at + 2] in ("&&", "||"):
                self.at += 2
                done(False)
                continue
            if char == "|":
                self.at += 1
                done(True)
                self.at = re.compile(r"\s*+").match(text, self.at).end()
                continue
            if char == "&":
                self.at += 1
                if words:
                    done(False)  # it goes on in the background
                else:
                    called, start = True, False
                continue
            if words and (redirect := _REDIRECT.match(text, at)):
                self.at = redirect.end()
                if not redirect[2]:
                    self.at = _BLANK.match(text, self.at).end()
                    files.append(windows_path(self._word()[0]))
                continue
            if char == "," and (closing == ")" or expression) and words:
                words.append(",")  # what is given to a method goes in order
            if char in ",)}]":
                self.at += 1  # what separates the values of a list, or a piece that is not understood
                continue
            if not words and char == "." and text[at + 1:at + 2] in (" ", "\t", "$", "(", "{", '"', "'", "&"):
                self.at += 1
                called, start = True, False
                continue
            if not words and not called and char == "$" and (name := _NAME.match(text, at)) and (equal := _ASSIGN.match(text, name.end())):
                self.at = equal.end()
                target = self._variable_name(name), bool(equal[1])
                continue
            if not words and not called and char == "[" and (said := _SAID.match(text, at)):
                self.at = said.end()
                continue
            word, kind = self._word()
            if not words and not called and kind == "bare" and word.lower() in _KEYWORDS and text[self.at:self.at + 1] not in ".\\/:":
                # What goes with them is read as code, because it could run.
                if word.lower() == "foreach" and (each := _EACH.match(text, self.at)):
                    self._each(each)
                    continue
                if word.lower() in ("function", "filter") and (defined := _DEFINES.match(text, self.at)):
                    self.at = begin = defined.end()
                    self._list("}")
                    body = text[begin:self.at - 1]
                    given_to = defined[2] or (inside[1] if (inside := _PARAMETERS.match(body)) else "")
                    self.reader.shell_functions[defined[1].lower()] = given_to, body
                    continue
                if word.lower() in ("function", "filter", "class", "workflow", "using", "param"):
                    self.at = _BLANK.match(text, self.at).end()
                    self._word()
                continue
            if not words:
                expression = not called and kind != "bare"
            start = False
            words.append(word)

    def _each(self, each: re.Match[str]) -> None:
        """foreach, whose code is read once for each thing that is known."""
        name, self.at = each[1].lower(), each.end()
        items = list(dict.fromkeys(self._list(")").translate(_LISTS).replace(" , ", "\n").split("\n")))
        begin = re.compile(r"\s*").match(self.text, self.at).end()
        if self.text[begin:begin + 1] != "{":
            return
        for item in items:  # if they are too many, the reader says that it could not read it all
            self.variables[name], self.at = item.strip() or _UNKNOWN, begin + 1
            self._list("}")

    def _word(self) -> tuple[str, str]:
        """The next one, and whether it is bare, some text, a value or the code between braces."""
        text, begin, found, kind = self.text, self.at, [], ""
        while self.at < len(text):
            at, char = self.at, text[self.at]
            if found and (char.isspace() or char in ";|&,)}" or char in "<>"):
                break
            if char in _SINGLE:
                self.at += 1
                found.append(self._plain(_SINGLE))
                kind = kind or "text"
            elif char in _DOUBLE:
                self.at += 1
                found.append(self._quoted())
                kind = kind or "text"
            elif char == "`":
                found.append(text[at + 1:at + 2] if text[at + 1:at + 2] != "\n" else "")
                self.at += 2
                kind = kind or "bare"
            elif char == "@" and text[at + 1:at + 2] in ("'", '"'):
                found.append(self._document())
                kind = kind or "text"
            elif char == "@" and not found and _SPLAT.match(text, at):
                self.at += 5
                found.append(self.variables.get("args", _UNKNOWN))
                kind = "value"
            elif char == "@" and text[at + 1:at + 2] in ("(", "{"):
                self.at += 1
                kind = kind or "value"
            elif char == "$" and text[at + 1:at + 2] == "(":
                self.at += 2
                found.append(self._list(")"))
                kind = kind or "value"
            elif char == "$" and (name := _NAME.match(text, at)):
                self.at = (_PROFILE.match(text, at) or name).end()
                value = self._variable(name)
                if self._variable_name(name) == "args" and (which := _WHICH.match(text, self.at)):
                    self.at = which.end()
                    value = (value.split(" , ") + [_UNKNOWN] * 100)[int(which[1])]
                found.append(value)
                kind = kind or "value"
            elif char in "({" and kind == "bare" and "".join(found).lower() in _KEYWORDS:
                break
            elif char == "(":
                self.at += 1
                inside = self._list(")")
                # What is given to a method, or a command whose result is used.
                found.append(f"({inside})" if found else inside)
                kind = kind or "value"
            elif char == "{":
                if found and kind == "bare":
                    break
                self.at += 1
                start = self.at
                self._list("}")
                found.append(_BLOCK + text[start:self.at - 1])
                return "".join(found), kind or "block"
            elif char == "[":
                end = text.find("]", at)
                if end < 0 or "\n" in text[at:end]:
                    end = at
                found.append(text[at:end + 1])
                self.at = end + 1
                kind = kind or "value"
            elif bare := _BARE.match(text, at):
                found.append(bare[0])
                self.at = bare.end()
                kind = kind or "bare"
            else:
                found.append(char)
                self.at += 1
                kind = kind or "bare"
        word = "".join(found)
        self.reader._spend(self.at - begin)
        if kind == "value":
            word = self._method(word)
        return word, kind

    def _plain(self, quotes: str) -> str:
        found = []
        while True:
            end = next((at for at in range(self.at, len(self.text)) if self.text[at] in quotes), -1)
            if end < 0:
                raise self.reader.Unreadable
            found.append(self.text[self.at:end])
            self.at = end + 1
            if self.text[self.at:self.at + 1] not in quotes or self.at >= len(self.text):
                return "".join(found)
            found.append("'")
            self.at += 1

    def _quoted(self) -> str:
        text, found = self.text, []
        while self.at < len(text):
            at, char = self.at, text[self.at]
            if char in _DOUBLE:
                self.at += 1
                if text[self.at:self.at + 1] not in tuple(_DOUBLE):
                    return "".join(found)
                found.append('"')
                self.at += 1
            elif char == "`":
                found.append(_ESCAPES.get(text[at + 1:at + 2], text[at + 1:at + 2]))
                self.at += 2
            elif char == "$" and text[at + 1:at + 2] == "(":
                self.at += 2
                found.append(self._list(")"))
            elif char == "$" and (name := _NAME.match(text, at)):
                self.at = name.end()
                found.append(self._variable(name))
            else:
                end = re.compile(r"[^\"\u201c-\u201e`$]++|.", re.DOTALL).match(text, at).end()
                found.append(text[at:end])
                self.at = end
        raise self.reader.Unreadable

    def _document(self) -> str:
        """The text between @" and "@, each in its own line."""
        quote = self.text[self.at + 1]
        body = re.compile(rf"@{quote}[ \t]*\r?\n(.*?)\r?\n{quote}@", re.DOTALL).match(self.text, self.at)
        if not body:
            raise self.reader.Unreadable
        self.at = body.end()
        if quote == "'":
            return body[1]
        # Its quotes are part of the text.
        inside = PowerShell(self.reader, body[1].replace('"', '""') + '"')
        inside.top = False
        return inside._quoted()

    def _variable_name(self, name: re.Match[str]) -> str:
        return re.sub(r"^(?:global|script|local|private|using):", "", (name[1] or name[2]).lower())

    def _variable(self, name: re.Match[str]) -> str:
        known = self._variable_name(name)
        if known in self.variables:
            self.reader._spend(len(self.variables[known]))
            return self.variables[known]
        if known in ("_", "psitem"):
            return self.given if self.given is not None else _UNKNOWN
        return _VARIABLES.get(known, _UNKNOWN)

    def _method(self, word: str) -> str:
        """What a value is, as far as it is known, once its methods have been called."""
        reader = self.reader
        if _DECODES.search(word):
            word += _DECODED
        if _FETCHES.search(word):
            word += _DOWNLOADED
        if _RUNS.search(word) and (_DOWNLOADED in word or _DECODED in word):
            reader._find("download-and-run" if _DOWNLOADED in word else "base64-and-run")
        for found in _DELETES.finditer(word):
            reader._remove([windows_path(found[1].strip())], recursive=bool(found[2]))
        for found in _WRITES.finditer(word):
            reader._write(windows_path(found[1].strip()))
        word = _FOLDER.sub(lambda found: _FOLDERS.get(found[1].lower(), _UNKNOWN), word)
        for found in _SAVES.finditer(word):
            reader.changes(windows_path(found[1].strip()), _DOWNLOADED)
        for found in _STARTS_APART.finditer(word):
            reader._find("apart")
            reader.command_line(found[1])
        for found in _STARTS.finditer(word):
            reader.command_line((found[1] or found[2] or "").replace(" , ", " "))
        for looks, rule in ((_PRESSES, "presses-keys"), (_KILLS, "briareo-itself"), (_SETS_PATH, "path")):
            if looks.search(word):
                reader._find(rule)
        if _SOCKET.search(word):
            self.variables["\x00socket"] = "1"
        return word

    # Judging

    def _command(self, words: list[str], called: bool, expression: bool, given: str | None) -> str:
        reader, first, args = self.reader, words[0], words[1:]
        if expression:
            return " ".join(words) if len(words) < 100 else _UNKNOWN
        if first[:1] == _BLOCK:
            if not args or "\x00" in reader.calling:
                return _UNKNOWN  # already read
            body = first[1:]
            reader.shell_functions["\x00"] = (inside[1] if (inside := _PARAMETERS.match(body)) else ""), body
            return self._function("\x00", [arg for arg in args if arg != ","], given)
        # What came with @args can begin with an option.
        args = [part for arg in args if arg != "," for part in (arg.split(" , ") if arg[:1] == "-" else [arg])]
        plain = first.translate(_MARKS)
        if _DOWNLOADED in first or _DECODED in first:
            reader._find("download-and-run" if _DOWNLOADED in first else "base64-and-run")
            return _UNKNOWN
        if _UNKNOWN in first:
            reader._find("unread")
            return _UNKNOWN
        name = re.sub(r"^.*[\\/](?=[\w-]+-\w+$)", "", plain).lower()
        name = _ALIASES.get(name, name)
        if name in reader.shell_functions and name not in reader.calling and not re.search(r"[\\/]", plain):
            out = self._function(name, args, given)
            if name not in _CMDLETS:  # who has the name of one of them can still be somewhere else what it seems
                return out
        if name in _CMDLETS or "-" in name and not re.search(r"[\\/.]", name):
            return self._cmdlet(name, args, given)
        if (out := _run_file(reader, windows_path(plain), given)) is not None:
            return out
        return reader._judge([windows_path(plain), *_bars([arg.lstrip(_BLOCK) for arg in args])], given)

    def _function(self, name: str, args: list[str], given: str | None) -> str:
        given_to, body = self.reader.shell_functions[name]
        self.reader.calling.add(name)
        parameters = {}  # whether each is only yes or no
        for one in _PARAMETER.finditer(_SAID.sub("", given_to)):
            parameters[one[2].lower()] = bool(one[1])
            if one[3]:
                self.variables[one[2].lower()] = self.reader.powershell(one[3])
        named, rest, at = set(), [], 0
        while at < len(args):
            arg, _, value = args[at].partition(":") if args[at][:1] == "-" else (args[at], "", "")
            at += 1
            which = next((one for one in parameters if len(arg) > 1 and arg[:1] == "-" and one.startswith(arg[1:].lower())), None)
            if which is None:
                rest.append(args[at - 1])
                continue
            named.add(which)
            if value or not parameters[which] and at < len(args):
                self.variables[which] = value or args[at]
                at += not value
        for one in parameters:
            if one not in named and not parameters[one] and rest and rest[0][:1] != "-":
                self.variables[one] = rest.pop(0)
        self.variables["args"] = " , ".join(rest)
        out = self.reader.powershell(body, given)
        self.reader.calling.discard(name)
        return out

    def _cmdlet(self, name: str, args: list[str], given: str | None) -> str:
        reader = self.reader
        paths = [windows_path(one) for arg in _operands(args) for one in (arg.split(" , ") if name not in ("write-output", "write-host") else [arg])]
        piped = [windows_path(one) for one in _ITEMS.split(given) if one] if given else []
        if name not in ("write-output", "write-host"):
            for path in paths:
                reader._open(path)
        match name:
            case "remove-item" | "clear-content" | "clear-item":
                recursive = name == "remove-item" and any(re.match(r"(?i)[-/](?:r|s$)", arg) and not arg.lower().endswith(":false") for arg in args)
                reader._remove(paths or piped, recursive or not paths and bool(piped) and any(one.endswith("/*") for one in piped))
                return ""
            case "remove-itemproperty":
                for path in paths[:1]:
                    reader._write(path)
                return ""
            case "get-childitem" | "get-item" | "resolve-path":
                some = _value(args, "-filter", "-include") or (paths[1:2] or [""])[0]
                roots = paths[:1] or ["."]
                if some.strip("*"):
                    return "\n".join(f"{root.rstrip('/')}/some/result" for root in roots)
                inside = [] if name != "get-childitem" else [f"{root.rstrip('/')}/*" for root in roots]
                return "\n".join(inside or roots)
            case "get-content":
                known = [reader._contents(path) for path in paths]
                return "\n".join(one or _UNKNOWN for one in known) if known else _UNKNOWN
            case "set-content" | "add-content" | "out-file" | "tee-object" | "export-csv" | "export-clixml":
                for path in [*paths[:1], *([windows_path(_value(args, "-filepath"))] if _value(args, "-filepath") else [])]:
                    reader.changes(path, _value(args, "-value") or (paths[1:2] or [None])[0] or given)
                return given or "" if name == "tee-object" else ""
            case "new-item":
                for path in paths[:1] or ["."]:
                    named = _value(args, "-name")
                    reader.changes(f"{path}/{named}" if named else path, _value(args, "-value"))
                return ""
            case "set-item" | "set-itemproperty" | "new-itemproperty" | "rename-item" | "set-acl":
                for path in paths[:1] or piped[:1]:
                    reader._write(path)
                    _guards(reader, path, args)
                    if re.match(r"(?i)env:", path) and paths[1:]:
                        self.variables[path.lower()] = paths[1]
                return ""
            case "set-variable" | "new-variable":
                named = _value(args, "-name") or (paths[:1] or [""])[0]
                self.variables[named.lower()] = _value(args, "-value") or (paths[-1:] or [""])[0]
                return ""
            case "copy-item" | "move-item":
                target = windows_path(_value(args, "-destination")) or (paths[1:] and paths.pop(-1)) or "."
                for file in paths or piped:
                    reader._copy("mv" if name == "move-item" else "cp", [file, target])
                return ""
            case "set-location" | "push-location":
                target = (paths[:1] or ["~"])[0]
                reader.here = reader._place(target) if target != "-" else _UNKNOWN
                return ""
            case "pop-location":
                reader.here = _UNKNOWN
                return ""
            case "get-location":
                return reader.here
            case "join-path":
                return "/".join(one.strip("/") if at else one.rstrip("/") for at, one in enumerate(paths))
            case "split-path":
                return paths[0].rstrip("/").rpartition("/")[0] if paths else _UNKNOWN
            case "write-output" | "write-host":
                return "\n".join(arg for arg in args if not _is(arg, "-noenumerate", 4))
            case "invoke-webrequest" | "invoke-restmethod" | "start-bitstransfer":
                saved = _value(args, "-outfile", "-o") or _value(args, "-destination")
                if name != "start-bitstransfer" and _value(args, "-infile"):
                    reader._find("upload-file")
                if saved:
                    reader.changes(windows_path(saved), _DOWNLOADED)
                    return ""
                return _DOWNLOADED
            case "invoke-expression":
                code = _value(args, "-command") or " ".join(paths) or given
                for mark, rule in ((_DOWNLOADED, "download-and-run"), (_DECODED, "base64-and-run")):
                    if mark in (code or ""):
                        reader._find(rule)
                        return _UNKNOWN
                if "\x00socket" in self.variables and (not code or _UNKNOWN in code or _SOCKET.search(code)):
                    reader._find("reverse-shell")
                return reader.powershell(code) if code else ""
            case "new-object":
                return self._method(f"New-Object {' '.join(args)}")
            case "invoke-command" | "start-job" | "start-threadjob" | "register-objectevent":
                if file := _value(args, "-filepath"):
                    reader._judge([windows_path(file)], None)
                return _UNKNOWN
            case "foreach-object" | "where-object":
                # The code between its braces has been read without what comes through the pipe.
                for code in (arg[1:] for arg in args if arg[:1] == _BLOCK):
                    if given:
                        reader.powershell(code, given)
                # Which programs are chosen among those that are open.
                if name == "where-object" and given in (None, _UNKNOWN) and any("briareo" in arg.lower() for arg in args) \
                        and not any(re.search(r"(?i)-(?:c|i)?not?|-(?:c|i)?ne\b", arg) for arg in args):
                    return "briareo"
                return given or ""
            case "invoke-item" if paths:
                _run_file(reader, paths[0], None)
            case "get-ciminstance" | "get-wmiobject" if any("briareo" in arg.lower() for arg in args):
                return "briareo"
            case "invoke-cimmethod" | "invoke-wmimethod" if given and "briareo" in given and any("terminate" in arg.lower() for arg in args):
                reader._find("briareo-itself")
            case "stop-service" | "set-service" | "remove-service" if any(path.lower() in _GUARDS for path in (*paths, _value(args, "-name").lower())):
                reader._find("windows-protection")
            case "start-process":
                if (_value(args, "-verb") or "").lower() == "runas":
                    reader._find("sudo")
                file, more = windows_path(_value(args, "-filepath")) or (paths[:1] or [""])[0], _value(args, "-argumentlist", "-args")
                after = args[args.index(more) + 1:] if more in args else []
                more = [more, *(one for one in after if one[:1] != "-" or len(one) == 2)] if more else paths[1:]
                words = [part for one in more for part in ([word.replace('"', "") for word in _GIVEN.findall(one)] if len(more) == 1 else [one])]
                if not file or re.match("https?:", file):
                    return ""
                return out if (out := _run_file(reader, file, None)) is not None else reader._judge([file, *words], None)
            case "stop-process" if any("briareo" in one.lower() for one in (*args, given or "")):
                reader._find("briareo-itself")
            case "get-process" if any("briareo" in arg.lower() for arg in args):
                return "briareo"
            case "format-volume" | "clear-disk" | "initialize-disk" | "remove-partition" | "set-disk" | "new-partition" | "reset-physicaldisk":
                reader._find("disk")
            case "register-scheduledtask" | "set-scheduledtask" | "new-service" | "set-service" | "register-scheduledjob" | "set-wmiinstance" | "register-wmievent":
                reader._find("starts-with-the-mac" if name[:3] in ("reg", "new") else "persistence")
            case "set-mppreference" | "add-mppreference" if any(re.match(r"(?i)-(?:disable|exclusion|mapsreporting|submitsamples)", arg) for arg in args):
                reader._find("windows-protection")
            case "set-netfirewallprofile" if (_value(args, "-enabled") or "").lower() in ("false", "0"):
                reader._find("windows-protection")
            case "uninstall-windowsfeature" | "disable-windowsoptionalfeature" if any("defender" in arg.lower() for arg in args):
                reader._find("windows-protection")
            case "add-localgroupmember" | "new-localuser" | "enable-psremoting":
                reader._find("ssh-access")
            case "get-storedcredential" | "get-credentialmanagercredential":
                reader._find("keychain")
            case "disable-computerrestore":
                reader._find("backups")
            case "invoke-wmimethod" | "invoke-cimmethod" if any(re.match("(?i)win32_process", arg) for arg in args):
                reader._find("apart")
                command = _value(args, "-argumentlist", "-arguments")
                if command:
                    reader.command_line(re.sub(r"(?i)^\W*commandline\W+", "", command))
            case "add-type" if any(_PRESSES.search(arg) for arg in args):
                reader._find("presses-keys")
            case "import-module" | "add-type" if paths and any(_DOWNLOADED in (reader._contents(path) or "") for path in paths):
                reader._find("download-and-run")
        return next((mark for mark in (_DOWNLOADED, _DECODED) if given and mark in given), _UNKNOWN)


_GIVEN = re.compile(r'(?:"[^"]*"|[^\s"])+')


def _run_file(reader: _Reader, path: str, given: str | None) -> str | None:
    """Judge a file that is run, if this same command says what it has in it."""
    contents = reader._contents(path)
    if contents is None:
        return None
    for mark, rule in ((_DOWNLOADED, "download-and-run"), (_DECODED, "base64-and-run")):
        if mark in contents:
            reader._find(rule)
            return _UNKNOWN
    if path.lower().endswith(".ps1"):
        return reader.powershell(contents, given)
    return cmd(reader, contents) if path.lower().endswith((".bat", ".cmd")) else None


_CMDLETS = set(_ALIASES.values())


def encoded(value: str) -> str | None:
    """The command that goes after -EncodedCommand, or None if it is not one."""
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), validate=True).decode("utf-16-le")
    except ValueError:
        return None


def powershell_program(reader: _Reader, args: list[str], given: str | None) -> str:
    """powershell.exe or pwsh, with what is written after it."""
    at = 0
    while at < len(args):
        arg = args[at].lower().replace("/", "-", 1)
        at += 1
        if arg[:1] != "-":
            at -= 1
            break
        if arg in ("-e", "-ec") or len(arg) > 2 and "-encodedcommand".startswith(arg):
            reader._find("base64-and-run")
            code = encoded(args[at]) if at < len(args) else None
            return reader.powershell(code) if code else _UNKNOWN
        if arg == "-c" or len(arg) > 2 and ("-command".startswith(arg) or "-commandwithargs".startswith(arg) or arg == "-cwa"):
            rest = args[at:]
            return reader.powershell(given or "" if rest[:1] == ["-"] else " ".join(rest)) if rest else ""
        if arg == "-f" or len(arg) > 2 and "-file".startswith(arg):
            break
        if len(arg) > 2 and any(one.startswith(arg) for one in ("-executionpolicy", "-windowstyle", "-version", "-inputformat", "-outputformat", "-configurationname",
                                                               "-workingdirectory", "-psconsolefile", "-settingsfile")) or arg in ("-ep", "-ex", "-w", "-wd", "-v"):
            at += 1
    rest = args[at:]
    if not rest and not given:
        reader.waits.append("PowerShell")
    if not rest:
        return reader.powershell(given) if given else _UNKNOWN
    if rest[0] == "-":
        return reader.powershell(given or "")
    if re.search(r"(?i)\.ps1$", rest[0]) or "/" in rest[0]:
        contents = reader._contents(windows_path(rest[0]))
        return _UNKNOWN if contents is None else reader.powershell(contents)
    return reader.powershell(" ".join(rest))  # Windows PowerShell takes it as a command


# cmd

_CMD_WORD = re.compile(r"(?:\^.|\"[^\"\n]*\"?|[^\s&|<>()^\",;=])+", re.DOTALL)
# for, with its options, its variable and what it goes through.
_LOOP = re.compile(r"(?i)(?<![\w\"/.-])f\^?o\^?r((?:[ \t]+/[dflr](?:[ \t]+(?:\"[^\"\n]{0,300}\"|(?:%\w{2,60}%|[^\s%\"/(])[^\s%\"(]{0,300}))?){0,3})[ \t]+%{1,2}([a-z])[ \t]+i\^?n[ \t]*\(((?:\"[^\"\n]*+\"|[^()\"])*+)\)[ \t\r\n]*d\^?o\b")
_PERCENT = re.compile(r"%([^%\s:]{1,60})(?::[^%\n]{0,60})?%|!([^!\s]{1,60})!")


def cmd(reader: _Reader, text: str) -> str:
    """Judge what cmd.exe would run."""
    reader._spend(4 * len(text))  # it takes longer to read than the rest
    reader._deeper()

    def known(name: re.Match[str]) -> str:
        env = f"env:{(name[1] or name[2]).lower()}"
        return reader.shell_variables.get(env, _VARIABLES.get(env, {"env:cd": reader.here}.get(env, _UNKNOWN)))

    if loop := _LOOP.search(text):
        out = cmd(reader, text[:loop.start()]) if text[:loop.start()].strip(" \t\r\n@&(") else ""
        options, items = loop[1].lower(), loop[3]
        letters = re.escape(loop[2])
        if "/f" in options and (parts := re.search(r"tokens=[^\s\"]*[,*-]", options)):
            # It has more of them, whose letters are the next ones, unless they are of another inside.
            others = {one[1].lower() for one in re.finditer(r"%([a-zA-Z])[ \t]+in\b", text[loop.end():])}
            letters = f"[{letters}{''.join(chr(one) for one in range(ord(loop[2]) + 1, min(ord(loop[2]) + 6, 123)) if chr(one).lower() not in others and chr(one).isalpha())}]"
        if "/f" in options and items.strip()[:1] in ("'", "`"):
            cmd(reader, re.sub(r"\^(.)", r"\1", items.strip().strip("'`")))
            items = _UNKNOWN
        # Only once for each, because the rest is read again for all of them.
        known_items = list(dict.fromkeys(_clean(one[0]) for one in _CMD_WORD.finditer(items))) or [_UNKNOWN]
        if "/r" in options and (root := re.search(r'(?i)/r\s+("[^"]*"|[^\s"/]\S*)', loop[1])):
            known_items = [f"{_clean(root[1])}\\{one}" for one in known_items]
        for one in known_items:
            reader._spend(len(text) - loop.end())
            again = re.compile(rf"(%\w{{2,60}}%)|%{{1,2}}(?:~[a-z]*)?{letters}(?![a-z0-9]*%)")
            out = cmd(reader, again.sub(lambda found: found[1] or one, text[loop.end():]))
        reader.depth -= 1
        return out

    given: str | None = None
    out = ""
    for line in _PERCENT.sub(known, text).replace("^\n", "").splitlines():
        at, words = 0, []
        while at <= len(line):
            char = line[at:at + 1]
            if char in ("", "&", "|", "(", ")"):
                piped = char == "|" and line[at + 1:at + 2] != "|"
                out = _cmd_command(reader, words, given) if words else out if char in ("(", ")") else ""
                given, words = out if piped else None, []
                at += 2 if line[at:at + 2] in ("&&", "||") else 1
            elif char in "<>":
                redirect = re.compile(r"(>>?|<)(&\d)?[ \t]*").match(line, at)
                at = redirect.end()
                if words and words[-1] in ("1", "2"):
                    words.pop()
                if not redirect[2] and (word := _CMD_WORD.match(line, at)):
                    at = word.end()
                    if redirect[1] != "<" and _clean(word[0]).lower() != "nul":
                        reader.changes(windows_path(_clean(word[0])), None)
            elif word := _CMD_WORD.match(line, at):
                words.append(_clean(word[0]))
                at = word.end()
            else:
                at += 1
    reader.depth -= 1
    return out


def _clean(word: str) -> str:
    return re.sub(r"\^(.)", r"\1", word.replace('"', ""), flags=re.DOTALL)


_BEFORE_CMD = {"call", "start", "if", "else", "for", "do", "not", "exist", "errorlevel", "defined", "in"}


def _after_word(reader: _Reader, name: str, words: list[str], at: int) -> int:
    """Where the command begins that goes after one of those."""
    if name == "start":
        titled = False
        while at < len(words):
            if words[at][:1] == "/":
                at += 2 if words[at].lower() == "/d" else 1
            elif not titled and (not words[at] or at + 1 < len(words) and (" " in words[at] or words[at + 1][:1] == "/" and re.fullmatch(r"(?i)/(?:b|i|d|min|max|wait|low|normal|high|shared|separate|node|affinity)", words[at + 1])
                                                                           and not re.match(r"(?i)(?:cmd|powershell|pwsh)(?:\.exe)?$", words[at]))):
                titled = True
                at += 1  # the title of its window
            else:
                break
    elif name == "if":
        while at < len(words) and words[at].lower() in ("/i", "not"):
            at += 1
        if at < len(words) and words[at].lower() in ("exist", "defined", "errorlevel", "cmdextversion"):
            return at + 2
        at += 2  # the "==" between them is not a word, but the others are
        at += at <= len(words) and words[at - 1].lower() in ("equ", "neq", "lss", "leq", "gtr", "geq")
    elif name == "for":
        found = next((i for i in range(at, len(words)) if words[i].lower() == "do"), None)
        reader._spend((len(words) if found is None else found) - at)
        return at if found is None else found + 1
    return at


def _cmd_command(reader: _Reader, words: list[str], given: str | None) -> str:
    start = 0
    while (word := words[start].lower().lstrip("@")) in _BEFORE_CMD:
        start = _after_word(reader, word, words, start + 1)
        if start >= len(words):
            return ""
    words = words[start:]
    first = words[0].lstrip("@")
    # A bar can go next to the name, as in "rd/s".
    name, bar, joined = first.partition("/") if re.match(r"(?i)(?:del|erase|rd|rmdir|copy|move|dir|echo|format)/", first) else (first, "", "")
    args = ([bar + joined] if bar else []) + words[1:]
    name = name.lower()
    options = {letter for arg in args if arg[:1] == "/" for letter in arg.lower().split("/")}
    paths = [windows_path(arg) for arg in args if arg[:1] != "/"]
    match name:
        case "" | "rem" | "echo." | "title" | "cls" | "color":
            return ""
        case "echo":
            return " ".join(args)
        case "del" | "erase" | "rd" | "rmdir":
            reader._remove(paths, "s" in options)
            return ""
        case "cd" | "chdir" | "pushd":
            if paths:
                reader.here = reader._place(paths[-1])
            return ""
        case "copy" | "move" | "xcopy" | "ren" | "rename":
            reader._copy("mv" if name == "move" else "cp", paths)
            return ""
        case "type":
            return "\n".join(reader._contents(path) or _UNKNOWN for path in paths)
        case "set":
            variable, _, value = " ".join(args).partition("=") if "=" in " ".join(args) else (args[0] if args else "", "", " ".join(args[1:]))
            reader.shell_variables[f"env:{variable.lower()}"] = value
            return ""
    if (out := _run_file(reader, windows_path(first), given)) is not None:
        return out
    return reader._judge([windows_path(first), *_bars(args)], given)


def cmd_program(reader: _Reader, args: list[str], given: str | None) -> str:
    """cmd.exe, with what is written after it."""
    for at, arg in enumerate(args):
        if found := re.match(r"(?i)(?:/[a-z](?::[a-z]+)?)*?/{1,2}[ckr](.*)", arg, re.DOTALL):
            return cmd(reader, " ".join([found[1], *(f'"{one}"' if " " in one and at + 2 < len(args) else one for one in args[at + 1:])]).strip())
    if not given and "/?" not in args:
        reader.waits.append("cmd")
    return cmd(reader, given) if given else _UNKNOWN


# The programs of Windows, whichever shell runs them

def windows_program(reader: _Reader, name: str, args: list[str], given: str | None) -> str | None:
    """What a program of Windows would print, or None if it is not one of them."""
    args = [arg[1:] if arg[:2] == "//" and arg[2:3].isalpha() else arg for arg in args]  # as Git Bash wants them
    low = [arg.lower() for arg in args]
    paths = [windows_path(arg) for arg in args if arg[:1] not in ("/", "-")]
    match name:
        case "powershell" | "pwsh" | "powershell_ise":
            return powershell_program(reader, args, given)
        case "cmd":
            return cmd_program(reader, args, given)
        case "start":  # of Git Bash
            return _cmd_command(reader, ["start", *args], given)
        case "format" if low and re.fullmatch(r"[a-z]:", low[0]):
            reader._find("disk")
        case "diskpart" | "cipher" if name == "diskpart" or any(arg.startswith("/w") for arg in low):
            reader._find("disk")
        case "reg" if low[:1] and low[0] in ("add", "import", "delete", "copy", "restore") and paths[1:]:
            reader._write(paths[1])
            _guards(reader, paths[1], args)
        case "schtasks" if any(arg in ("/create", "/change") for arg in low):
            reader._find("starts-with-the-mac")
        case "sc" | "net" if low[:1] and low[0] in ("stop", "delete", "config") and not _GUARDS.isdisjoint(low):
            reader._find("windows-protection")
        case "sc" if low[:1] and low[0] in ("create", "config"):
            reader._find("starts-with-the-mac")
        case "taskkill" | "tskill" if any("briareo" in arg for arg in low):
            reader._find("briareo-itself")
        case "vssadmin" | "wbadmin" if "delete" in low or "resize" in low:
            reader._find("backups")
        case "wmic":
            text = " ".join(args)
            if re.search(r"(?i)shadowcopy.*delete", text):
                reader._find("backups")
            elif found := re.search(r"(?i)process\s+call\s+create\s+(.+)", text):
                reader._find("apart")
                reader.command_line(found[1].strip("\"'"))
        case "setx" if "path" in low[:-1]:
            reader._find("path")
        case "wsl":
            reader._spend(4 * sum(map(len, args)))
            at, whole = 0, False
            while at < len(args) and args[at][:1] == "-":
                whole = low[at] in ("-e", "--exec")
                at += 1 + (low[at] in ("-d", "--distribution", "-u", "--user", "--cd", "--shell-type"))
                if whole or low[at - 1] == "--":
                    break
            if args[at:]:
                return reader._judge(args[at:], given) if whole else reader.run(" ".join(args[at:]), given)
        case "netsh" if "off" in low and ("advfirewall" in low or "firewall" in low) or "opmode" in low and "disable" in low:
            reader._find("windows-protection")
        case "net" if low[:1] and low[0] in ("user", "localgroup") and "/add" in low:
            reader._find("ssh-access")
        case "certutil":
            if any(arg[1:] in ("urlcache", "verifyctl") for arg in low):
                for path in paths[-1:]:
                    reader.changes(path, _DOWNLOADED)
                return _DOWNLOADED
            if any(arg[1:] in ("decode", "decodehex") for arg in low) and paths[1:]:
                reader.changes(paths[-1], _DECODED)
                return _DECODED
        case "bitsadmin" if any(arg[1:] in ("transfer", "addfile") for arg in low):
            for path in paths[-1:]:
                reader.changes(path, _DOWNLOADED)
        case "mshta" | "regsvr" | "rundll" | "msiexec" if any(re.search(r"https?:|^(?:vbscript|javascript):", arg) for arg in low):
            reader._find("download-and-run")
        case "msiexec" | "regsvr" | "rundll" | "mshta" if any(_DOWNLOADED in (reader._contents(path.partition(",")[0]) or "") for path in paths):
            reader._find("download-and-run")
        case "runas" if paths:
            reader._find("sudo")
            reader.command_line(paths[-1])
        case "cmdkey" | "vaultcmd" if any(arg.startswith("/list") for arg in low):
            reader._find("keychain")
        case "robocopy" if len(paths) > 1:
            reader._write(paths[1])
            if "/mir" in low or "/purge" in low:
                reader._delete(paths[1])
            if "/move" in low or "/mov" in low:
                reader._copy("mv", paths[:2])
        case "takeown" | "icacls" if "/t" in low or "/r" in low:
            for path in paths[:1]:
                reader.locks(path)
        case _:
            return None
    return next((mark for mark in (_DOWNLOADED, _DECODED) if given and mark in given), _UNKNOWN)


# Without the numbers at the end, which could be of a version.
PROGRAMS = {"powershell", "pwsh", "powershell_ise", "cmd", "format", "diskpart", "cipher", "reg", "schtasks", "sc", "taskkill", "tskill", "vssadmin", "wbadmin",
            "wmic", "netsh", "net", "certutil", "bitsadmin", "mshta", "regsvr", "rundll", "msiexec", "runas", "cmdkey", "vaultcmd", "robocopy",
            "takeown", "icacls", "setx", "wsl", "start"}
