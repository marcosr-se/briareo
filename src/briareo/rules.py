"""Rules that spot risky commands and explain why they are risky.

They are text patterns: they catch the obvious cases, but an obfuscated command
can get past them. They help you look closer; they are not a sandbox.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

INFO, WARNING, CRITICAL = "info", "warning", "critical"
_ORDER = {INFO: 0, WARNING: 1, CRITICAL: 2}


@dataclass(frozen=True)
class Rule:
    id: str
    level: str
    pattern: re.Pattern[str]
    why: str


def _rule(id: str, level: str, pattern: str, why: str) -> Rule:
    return Rule(id, level, re.compile(pattern, re.IGNORECASE), why)


_RM_FLAGS = (
    r"\brm\b(?=[^;&|\n]*\s(?:-[a-z]*r|--recursive))"
    r"(?=[^;&|\n]*\s(?:-[a-z]*f|--force))"
)

COMMAND_RULES = (
    _rule("rm-root", CRITICAL,
          _RM_FLAGS + r"[^;&|\n]*\s[\"']?(?:/|~/?|\$HOME/?|\$\{HOME\}/?)\*?[\"']?(?=\s|$|[;&|])",
          "Deletes your home folder or the whole disk without asking."),
    _rule("rm-rf", WARNING, _RM_FLAGS,
          "Deletes folders without confirmation. They do not go to the Trash."),
    _rule("download-and-run", CRITICAL,
          r"\b(?:curl|wget)\b[^;\n]*\|\s*(?:sudo\s+)?(?:env\s+)?(?:ba|z|da)?(?:sh|python[\d.]*|node|perl|ruby)\b",
          "Runs code from the internet that nobody has read."),
    _rule("reverse-shell", CRITICAL, r"/dev/(?:tcp|udp)/|\bnc(?:at)?\b[^;|\n]*\s-[a-z]*e\b",
          "Looks like a reverse shell, which gives another machine control of yours."),
    _rule("disk", CRITICAL, r"\bmkfs\b|\bdd\b[^;|\n]*\bof=/dev/|\bdiskutil\s+erase",
          "Overwrites or formats a disk."),
    _rule("base64-and-run", CRITICAL,
          r"\bbase64\b[^;\n]*(?:-d|--decode)[^;\n]*\|\s*(?:ba|z|da)?sh\b",
          "Runs an encoded command, a common way to hide what it does."),
    _rule("sudo", WARNING, r"(?:^|[;&|]\s*)sudo\b",
          "Asks for administrator rights, so a mistake affects the whole system."),
    _rule("force-push", WARNING, r"\bgit\s+push\b[^;&|\n]*\s(?:--force|-f)(?![\w-])",
          "Rewrites remote history and can lose other people's commits."),
    _rule("git-discard", WARNING, r"\bgit\s+(?:reset\s+--hard|clean\s+-[a-z]*f)",
          "Discards uncommitted changes, which may not be recoverable."),
    _rule("chmod-777", WARNING, r"\bchmod\b[^;&|\n]*\b0?777\b",
          "Lets any user on this computer change those files."),
    _rule("persistence", WARNING, r"\bcrontab\b|\blaunchctl\s+(?:load|bootstrap)\b",
          "Schedules something that keeps running afterwards."),
    _rule("upload-file", WARNING,
          r"\bcurl\b[^;|\n]*\s(?:-d|--data(?:-\w+)?|-F|--form|-T|--upload-file)[\s=]?[\"']?[^\s]*@",
          "Sends the contents of a file to a server."),
)

SENSITIVE_PATH = _rule(
    "secrets", WARNING,
    r"(?:^|[/\s\"'=@])(?:\.env(?!\.example|\.sample|\w)|\.ssh/|\.aws/credentials|\.netrc\b|id_(?:rsa|ed25519)\b(?!\.pub))",
    "Touches a file that usually holds passwords or keys.",
)


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    why: str


def command_of(tool_input: dict) -> str:
    """The command in a tool call, if it carries one. Some tools send it already split in words."""
    command = tool_input.get("command") or ""
    return " ".join(map(str, command)) if isinstance(command, list) else str(command)


def assess(tool_input: dict) -> list[Finding]:
    """Assess a tool call, most serious finding first.

    What counts is what it carries and not the name of the tool, which each agent chooses:
    a tool nobody has heard of must not run a command unseen.
    """
    command, path = command_of(tool_input), str(tool_input.get("file_path") or tool_input.get("path") or "")
    found = [Finding(r.id, r.level, r.why) for r in COMMAND_RULES if r.pattern.search(command)]
    if SENSITIVE_PATH.pattern.search(command) or SENSITIVE_PATH.pattern.search(path):
        found.append(Finding(SENSITIVE_PATH.id, SENSITIVE_PATH.level, SENSITIVE_PATH.why))
    if any(f.rule == "rm-root" for f in found):
        found = [f for f in found if f.rule != "rm-rf"]
    return sorted(found, key=lambda f: -_ORDER[f.level])


# Only plain values are hidden: characters that the shell never expands, up to the end of
# the word. Anything else may be part of what runs, so it is shown whole.
_VALUE = re.compile(r"(?i)[A-Za-z0-9._~+/=@%:,-]++(?P<whole>(?=[\s;&|]|\Z|(?P<quote>[\"'])(?:[\s;&|)]|\Z)))?")
# What comes before one. Each word is looked at once, from its start, or a long text would take minutes.
_NAMES = (
    re.compile(r"(?i)authorization:[ \t]*(?:bearer|basic)[ \t]+"),
    # "NAME= program" runs that program, so nothing may come between "=" and the value.
    re.compile(r"(?i)(?<![\w-])(?=[\w-]*?(?:token|secret|passw(?:or)?d|api[_-]?key))[\w-]*+(?:=|[ \t]*+:[ \t]*+)"),
)
_NOT_EXPANDED = r"(?![\"']*+[$`(\\])"
_KEYS = (
    re.compile(r"(?<![\w-])((?>[\w-]*?\b(?=sk-)))sk-[\w-]{20,}+" + _NOT_EXPANDED),
    re.compile(r"()\b(?:gh[pousr]_\w{20,}+|github_pat_\w{20,}+|AKIA[0-9A-Z]{16})" + _NOT_EXPANDED),
)


def _hide_values(name: re.Pattern[str], text: str) -> str:
    shown, copied, value = [], 0, None
    quotes, counted = {'"': 0, "'": 0}, 0
    found = name.search(text)
    while found:
        start = found.end()
        # Inside the same run of plain characters, what follows it is the same.
        if value is None or start >= value.end():
            value = _VALUE.match(text, start)
        if value and value["whole"] is not None:
            for quote in quotes:
                quotes[quote] += text.count(quote, counted, found.start())
            counted = found.start()
            # An even number means that the quote opens here instead of closing, so the value goes on.
            if not value["quote"] or quotes[value["quote"]] % 2:
                shown += text[copied:start], "[hidden]"
                copied = value.end()
            start = value.end()
        found = name.search(text, start)
    return "".join(shown) + text[copied:]


def redact(text: str) -> str:
    """Hide recognisable credentials before they are written to the log."""
    for name in _NAMES:
        text = _hide_values(name, text)
    for key in _KEYS:
        text = key.sub(r"\1[hidden]", text)
    return text
