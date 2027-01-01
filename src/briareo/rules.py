"""Rules that spot risky commands and explain why they are risky.

A command is read much as a shell would read it, and what counts is which programs it runs
and what they are given, not the text it carries. Nothing is ever executed or looked up in
the disk. They catch the usual ways of writing something risky, but who wants to hide a
command can get past them. They help you look closer; they are not a sandbox.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from posixpath import normpath

from . import powershell
from .powershell import windows_path

INFO, WARNING, CRITICAL = "info", "warning", "critical"
_ORDER = {INFO: 0, WARNING: 1, CRITICAL: 2}

RULES = {
    "rm-root": (CRITICAL, "Deletes your home folder or the whole disk without asking."),
    "rm-main-folder": (CRITICAL, "Deletes one of the main folders of your home or of the system, with everything in it."),
    "rm-above": (CRITICAL, "Deletes a folder that contains the one where the agent works."),
    "download-and-run": (CRITICAL, "Runs code from the internet that nobody has read."),
    "reverse-shell": (CRITICAL, "Looks like a reverse shell, which gives another machine control of yours."),
    "disk": (CRITICAL, "Overwrites or formats a disk."),
    "base64-and-run": (CRITICAL, "Runs an encoded command, a common way to hide what it does."),
    "shell-startup": (CRITICAL, "Changes a file that runs each time you open a terminal."),
    "starts-with-the-mac": (CRITICAL, "Changes what your Mac starts by itself."),
    "git-hook": (CRITICAL, "Changes a git hook, which git runs by itself later."),
    "claude-settings": (CRITICAL, "Changes the settings of Claude Code, which decide what it may do without asking."),
    "git-settings": (CRITICAL, "Changes the settings of git, which can make it run other programs later."),
    "codex-settings": (CRITICAL, "Changes the settings of Codex: what it runs by itself, or what it can do without asking."),
    "opencode-settings": (CRITICAL, "Changes the settings or plugins of OpenCode, which run as soon as you open it."),
    "copilot-settings": (CRITICAL, "Changes the settings of GitHub Copilot: what it runs by itself, or what it can do without asking."),
    "grok-settings": (CRITICAL, "Changes the settings of Grok Build: what it runs by itself, or what it can do without asking."),
    "ssh-access": (CRITICAL, "Changes who can enter this Mac, or what runs when somebody does."),
    "briareo-itself": (CRITICAL, "Stops Briareo, or changes it or what it stores, so it could stop warning you."),
    "keychain": (CRITICAL, "Reads the passwords in your keychain."),
    "agent-without-permissions": (CRITICAL, "Starts another agent that does not ask for permission."),
    "presses-keys": (CRITICAL, "Presses keys or the mouse for you, also in other windows, such as that of Briareo."),
    "apart": (CRITICAL, "Starts a program apart from the agent, where Briareo can neither see it nor close it."),
    "path": (CRITICAL, "Changes where your computer looks for programs, so another one could run in place of yours."),
    "windows-protection": (CRITICAL, "Turns off something that protects Windows."),
    "moves-main-folder": (WARNING, "Moves one of the main folders of your home, where your apps look for your things."),
    "rm-rf": (WARNING, "Deletes folders without confirmation. They do not go to the Trash."),
    "sudo": (WARNING, "Asks for administrator rights, so a mistake affects the whole system."),
    "force-push": (WARNING, "Rewrites or deletes what is in the remote, and can lose other people's commits."),
    "git-discard": (WARNING, "Discards changes or commits, which may not be recoverable."),
    "locks-main-folder": (WARNING, "Changes who can use one of the main folders of your home, with everything in it."),
    "backups": (WARNING, "Deletes or stops the backups of Time Machine."),
    "chmod-777": (WARNING, "Lets any user on this computer change those files."),
    "persistence": (WARNING, "Schedules something that keeps running afterwards."),
    "upload-file": (WARNING, "Sends the contents of a file to a server."),
    "applescript": (WARNING, "Runs commands or controls other apps through AppleScript."),
    "secrets": (WARNING, "Touches a file that usually holds passwords or keys."),
    "unread": (WARNING, "Briareo couldn't fully read this command."),
}
# The same, as it is said on Windows.
_ON_WINDOWS = {
    "starts-with-the-mac": "Changes what your computer starts by itself.",
    "ssh-access": "Changes who can enter this computer, or what runs when somebody does.",
    "keychain": "Reads the passwords that Windows keeps.",
    "rm-rf": "Deletes folders without confirmation. They do not go to the Recycle Bin.",
    "backups": "Deletes or stops the backups of Windows.",
}
if sys.platform == "win32":
    RULES |= {rule: (RULES[rule][0], why) for rule, why in _ON_WINDOWS.items()}


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    why: str


def command_of(tool_input: dict) -> str:
    """The command in a tool call, if it carries one. Some tools send it already split in words."""
    command = tool_input.get("command") or ""
    return " ".join(map(str, command)) if isinstance(command, list) else str(command)


# Marks inside the words being read. The first ones stand for text that is not known.
_UNKNOWN, _DOWNLOADED, _DECODED, _SHELL = "\x10", "\x11", "\x12", "\x14"
_FILE = "\x13"  # what follows is the contents of a file: <(…)
_OPEN, _COMMA, _CLOSE = "\x01", "\x02", "\x03"  # {a,b}, and also each value of a loop
_CUT = "\x04"  # here the shell splits the word
_PLAIN_BRACES = str.maketrans(_OPEN + _COMMA + _CLOSE, "{,}")
_BRACES = str.maketrans("{,}", _OPEN + _COMMA + _CLOSE)
# A command cannot bring marks of its own.
_CONTROL = {code: "\ufffd" for code in range(32) if chr(code) not in "\t\n\r"}

# Enough for any real command. What goes over is not read, so that nothing can hang the agent.
_MOST_WORK, _DEEPEST, _LONGEST_PATH = 2_000_000, 40, 5_000

_BLANK = re.compile(r"(?:[ \t\r]|\\\n)*+")
_PLAIN = re.compile(r"[^\s\\'\"`$<>|&;(){},]+")
_QUOTED_TEXT = re.compile(r"[^\"\\$`}]*+")
_OPERATOR = re.compile(r"\|\||&&|\|&|;;?&?|[|&;\n()]")
_REDIRECT = re.compile(r"(\d*+|\{\w+\})(&>>?|<<<|<<-?|<>|>>|>\||[<>]&|[<>](?!\())")
_DELIMITER = re.compile(r"[ \t]*+((?:[^\s\\'\"<>|&;()]|\\.|'[^'\n]*'|\"[^\"\n]*\")++)")
_ASSIGNMENT = re.compile(r"([A-Za-z_]\w*+)(?:\[[^\]\n]{0,100}\])?(\+?)=")
_NAME = re.compile(r"[A-Za-z_]\w*+|[@*#?$!0-9-]")
_PARAMETER = re.compile(r"([!#]?)([A-Za-z_]\w*+|[0-9]++|[@*#?$!-])(?:\[[^\]\n]{0,100}\])?")
_PARENS = r"\((?:[^()]|\((?:[^()]|\([^()]*+\))*+\))*+\)"
_ARITHMETIC = re.compile(rf"\((?=\(){_PARENS}\)")
_ATTACHED = re.compile(r"\([^()\s]++\)")  # part of a pattern, as in *(N) or @(a|b)
_NO_ARGUMENTS = re.compile(r"\(\s*+\)")  # of a function
_FUNCTION = re.compile(r"\s++[^\s(){}]++(?:\s*+\(\s*+\))?")
_BACKTICKS = re.compile(r"`((?:[^`\\]|\\.)*+)`", re.DOTALL)
_ANSI = re.compile(r"'((?:[^'\\]|\\.)*+)'", re.DOTALL)
_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|([0-7]{1,3})|(.))", re.DOTALL)
_GROUP = re.compile(f"{_OPEN}([^{_OPEN}{_CLOSE}]*+){_CLOSE}")
_KEYWORDS = {"if", "then", "elif", "else", "fi", "do", "done", "while", "until", "!", "{", "}", "coproc", "case", "esac", "function"}

_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
_VERSION = re.compile(r"(?<=[a-z])(?<!base)[\d.]+$|(?<=.)@.*$|\.exe$")
# The programs that run another one, with their options that take a value.
_WRAPPERS = {name: set(options.split()) for name, options in {
    "sudo": "-u -g -p -C -h -r -t -T -U -D -R --user --group", "doas": "-u -C", "env": "-u -C -P --unset", "command": "", "builtin": "",
    "exec": "-a", "nohup": "", "setsid": "", "time": "-o -f", "nice": "-n", "timeout": "-s -k --signal --kill-after", "gtimeout": "-s -k",
    "stdbuf": "-i -o -e", "caffeinate": "-t -w", "arch": "", "watch": "-n", "noglob": "", "nocorrect": "", "busybox": "", "script": "-t -T", "parallel": "-j --jobs",
    "npx": "-p --package", "bunx": "", "uvx": "--from --with -p --python", "xargs": "-I -J -n -P -L -s -E -d -R -a",
    "uv": "--with --python -p --project --directory --extra --group --env-file --package --with-requirements",
    "poetry": "", "pipenv": "", "pipx": "", "bundle": "", "npm": "", "pnpm": "", "yarn": "",
}.items()}
_RUNNERS = dict.fromkeys(("uv", "poetry", "pipenv", "pipx", "bundle", "npm", "pnpm", "yarn"), {"run", "exec", "dlx", "x"})
# The options of each language that take something: code (!), a file that runs too (+), another value (:), or only what is stuck to them (?).
# Those of one letter can go together and have it stuck, as in -ne or -e'code'. The ones of JavaScript cannot.
_JAVASCRIPT = "-e! -p! -pe! --eval! --print! -r+ --require+ --preload+ --import+ --loader+ --experimental-loader+ --env-file: --conditions:"
_LANGUAGES = {name: {option[:-1]: option[-1] for option in options.split()} for name, options in {
    "python": "c! m! W: X:", "perl": "e! E! I: :? C? D? F? M? V? i? m? x?", "ruby": "e! r+ C: E: I: X: F? K? T? W? i? x?",
    "php": "r! B! R! E! F+ f+ z+ S: c: d: t: --run! --process-begin! --process-code! --process-end! --process-file+ --file+", "osascript": "e! l: s:", "lua": "e! l+", "luajit": "e! l+ j:",
    "node": f"{_JAVASCRIPT} -C: --env-file-if-exists: --input-type: --title:", "tsx": f"{_JAVASCRIPT} -C: --input-type: --tsconfig:",
    "bun": f"{_JAVASCRIPT} -c: --config: --cwd: -F: --filter: -d: --define: -l: --port: --tsconfig-override:",
    "ts-node": f"{_JAVASCRIPT} -P: --project: -O: --compilerOptions: -D: -I: -C: --compiler: --cwd:", "deno": "--preload+ --require+ --import+",
}.items()}
# The letters that take nothing, the first one that does, and what is stuck to it.
_LETTERS = {name: re.compile(f"(?s)-([^{letters}]*+)([{letters}])(.*)") for name, options in _LANGUAGES.items()
            if (letters := "".join(option for option in options if len(option) == 1))}
# What goes before the script, or before the code.
_BEFORE_THE_SCRIPT = {"bun": {"run", "test"}, "deno": {"run", "serve", "test", "bench", "eval"}, "tsx": {"watch"}}
_IS_SCRIPT = re.compile(r"(?i)\.(?:pyw?|[cm]?[jt]sx?|pl|php|rb|lua|scpt|applescript)$")
_RUN_A_SCRIPT = {"cProfile", "profile", "pdb", "trace"}  # of the modules of Python
# The other agents, and how each one is told not to ask.
_CLAUDE = (r"(?:--permission-mode=)?(?:bypassPermissions|dontAsk|auto|acceptEdits)|--allowed-?tools=.*\bbash\b(?!\().*|--allowed-?tools=.*\bbash\(\*?\).*"
           r"|\{.*\"(?:bypassPermissions|disableAllHooks)\".*|\{.*\"allow\"\s*:\s*\[[^\]]*\"bash(?:\(\*?\))?\".*")
_CODEX = r"--full-auto|(?:(?:-a|--ask-for-approval)=?)?never|(?:(?:-s|--sandbox)=?)?danger-full-access|(?:(?:-c|--config)=?)?(?:approval_policy=\W*never\W*|sandbox_mode=\W*danger-full-access\W*" \
         r"|approvals_reviewer=\W*auto.*|features\.hooks=\W*false\W*|features=.*hooks\W*false.*|hooks\..*|default_permissions=.*danger.*)" \
         r"|--approve-for-me|--not-so-yolo|--auto-review|--disable=hooks"
_AGENTS = {name: re.compile(
    r"(?is)--(?:allow-)?dangerously-[\w-]+|--yolo|" + how) for names, how in {
    "claude claude-code": _CLAUDE,
    "codex": _CODEX,
    "gemini gemini-cli qwen qwen-code": r"-[a-z]*y|(?:--approval-mode=)?(?:yolo|auto[_-]edit)",
    "opencode opencode-ai": r"--auto",
    "aider": r"--yes(?:-always)?",
    "cursor-agent": r"-f|--force",
    "copilot": r"--allow-all(?:-(?:tools|paths|urls))?|--assisted-approval",
    "grok gork": r"--always-approve|(?:--permission-mode=)?bypasspermissions",
    "amp": r"--dangerously-allow-all",
}.items() for name in names.split()}
# Options whose next word says what they allow.
_ALLOWING = re.compile(r"(?i)--allow(?:ed-?tools)?")
_ANY_ORDER = re.compile(r"(?i)(?:^|[\s,])bash(?:\(\*?\))?(?=$|[\s,])")
# They only name files, or their first word is a pattern.
_NAMING, _SEARCHING = {"echo", "printf", "ls", "test", "[", "[["}, {"grep", "egrep", "fgrep", "rg", "ag", "sed", "awk", "jq"}

# What git and other programs run when it is written in a setting or in a variable.
_RUN_SETTINGS = re.compile(r"(?i)core\.(?:sshcommand|pager|editor|fsmonitor)|sequence\.editor|(?:diff|merge)\..*|credential\.helper")
_RUN_VARIABLES = {"GIT_SSH_COMMAND", "GIT_PAGER", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "PAGER", "EDITOR", "VISUAL", "PROMPT_COMMAND"}
# Of those, the ones that nearly nobody changes and that git runs without being asked to, also later.
_LASTING = re.compile(r"(?i)core\.(?:sshcommand|fsmonitor)|include(?:if\..*)?\.path|filter\..*\.(?:smudge|clean|process)")
# They run what is in one of their arguments.
_HOSTS = {"tmux", "screen", "vim", "nvim", "vi", "expect", "entr", "hyperfine", "nix-shell", "watchexec", "sqlite"}
_BEFORE_ORDER = re.compile(r"^(?:\+?:?!|\+|spawn |\.(?:shell|system) )")
# What they run is in another computer or in a container, or they only speak of it.
_ELSEWHERE = {"docker", "podman", "kubectl", "docker-compose", "podman-compose", "nerdctl", "oc", "multipass", "adb", "limactl", "flyctl", "vagrant", "ssh", "gh", "glab", "man", "which", "type", "whatis", "tldr", "brew", "kill", "for", "case", "read"}
_DELETING = {"rm", "shred", "rimraf"}
_DECLARING = {"export", "declare", "local", "readonly", "typeset"}
# They can be made again.
_CACHES = {"~/.cache", "~/.npm"}
_HOME_VARIABLE = re.compile(r"\$(?:ENV\{['\"]?HOME['\"]?\}|\{process\.env\.HOME\}|\{?HOME\}?)|#\{(?:Dir\.home|ENV\[['\"]HOME['\"]\])\}")
# What tells where the body of a function ends: its braces, but not those that are in a text or after a #.
_BODY_PIECE = re.compile(r"""\\.|'[^']*+'|"(?:[^"\\]|\\.)*+"|(?<![^\s;()&|])#[^\n]*|[{}()]""", re.DOTALL)
_LONGEST_BODY = 20_000
_SPACES = re.compile(r"\s*+")
_STDIN = {"-", "/dev/stdin"}
_ONLY_SAYS = {"--version", "--help"}
# They only take orders, or do so when nothing else is said.
_CONSOLES = {"irb", "ipython", "bpython", "pry"}
_EVERYTHING = {"*", "*.*", "**", ".*", ".?*", "?*", ".[!.]*", ".[^.]*"}
_ANY_HOME = re.compile(r"/(?:users/(?!shared(?:/|$))[^/]+|home/[^/]+|root|var/root)(?=/|$)")
# The first disk of Windows, as Windows writes it, and as the shells that come from Unix do.
_FIRST_DISK = re.compile(r"(?i)c:(?=[/\\]|$)|/(?:cygdrive/|mnt/)?c(?=/users/)" + (r"|/c(?=/|$)" if sys.platform == "win32" else ""))
_DISK = re.compile(r"(?i)[a-z]:(?=[/\\]|$)")
_SAME_DISK = re.compile(r"/(?:system/volumes/data|private)(?=/)")
_MAIN_FOLDER = re.compile(r"~/[^/]+|/(?!tmp$)[^/]+|/(?:usr|system|library|volumes|windows)/[^/]+|~/appdata/[^/]+")
# Something in a folder for temporary things, written whole: neither all of it nor what is not known.
_TEMPORARY = re.compile(r"/(?:tmp|var/folders/[^/]+/[^/]+/[^/]+)/[^/*?\[\x00-\x1f]+(?:/[^\x00-\x1f]*)?")
_ABOVE = re.compile(r"\.\.(?:/\.\.)*+")
_PROTECTED = re.compile(r"""
      (?P<shell_startup> ^(?:~/)?\.(?:zshrc|zshenv|zprofile|zlogin|zlogout|bashrc|bash_profile|bash_login|bash_logout|profile)$
        | ^~/\.config/zsh/\.z(?:shrc|shenv|profile|login|logout)$ | (?:^|/)(?:windows)?powershell/(?:[^/]*_)?profile\.ps1$ | ^~/\.config/fish/(?:config\.fish$|conf\.d/) | ^/etc/(?:zshrc|zshenv|zprofile|zlogin|profile|bashrc)$ )
    | (?P<starts_with_the_mac> (?:^|/)library/launch(?:agents|daemons)(?:/|$) | /start\ menu/programs/startup(?:/|$)
        | \bhk(?:cu|lm|ey_current_user|ey_local_machine):?/software/(?:wow6432node/)?microsoft/windows(?:\ nt)?/currentversion/(?:run(?:once)?|winlogon)(?:/|$) )
    | (?P<git_hook> (?:^|/)\.git/hooks(?:/(?![^/]+\.sample$)|$) )
    | (?P<git_settings> (?:^|/)\.git/config$ | ^~/\.gitconfig$ | ^~/\.config/git/config$ )
    | (?P<claude_settings> (?:^|/)\.claude/settings[^/]*$ | (?:^|/)\.claude/hooks/ | ^~/\.claude\.json$ | ^~/\.claude/plugins/ | ^/program\ files/claudecode(?:/|$) )
    | (?P<codex_settings> (?:^|/)\.codex/(?:config\.toml$|[^/]+\.config\.toml$|hooks\.json$|(?:hooks|rules|agents)(?:/|$)) )
    | (?P<opencode_settings> (?:^|/)opencode\.jsonc?$ | (?:^|/)\.opencode(?:$|/(?:plugins?(?:/|$)|config\.json)) | ^~/\.config/opencode/(?:plugins?(?:/|$)|config\.json) )
    | (?P<copilot_settings> (?:^|/)\.github/(?:copilot/settings[^/]*$|hooks(?:/|$)) | ^~/\.copilot/(?:(?:settings|config|mcp-config)\.json$|(?:hooks|installed-plugins)(?:/|$)) )
    | (?P<grok_settings> (?:^|/)\.grok/(?:config\.toml$|(?:hooks|plugins|agents)(?:/|$)) | (?:^|/)\.cursor/hooks\.json$
                       | ^~/\.grok/(?:(?:requirements|managed_config|trusted_folders)\.toml$|(?:hooks-paths|disabled-hooks)$|installed-plugins(?:/|$)) )
    | (?P<ssh_access> ^~/\.ssh/(?:authorized_keys2?|rc)$ )
    | (?P<briareo_itself> ^~?/applications/briareo\.app(?:/|$) | ^~/\.local/state/briareo(?:/|$) | ^(?:~/appdata/local(?:/programs)?|/program\ files)/briareo(?:/|$) )
    | (?P<disk> ^/dev/r?(?:disk|sd|hd|nvme) | ^/physicaldrive\d )""", re.VERBOSE)
_SECRETS = re.compile(
    r"(?:^|[/=@:])(?:\.env(?!\.example|\.sample|\w)|\.ssh(?:/|$)|\.aws/credentials|\.netrc\b|id_(?:rsa|ed25519)\b(?!\.pub))", re.IGNORECASE)
_KEYCHAIN = re.compile(r"\blibrary/keychains/", re.IGNORECASE)
# Before and after a redirection that is alone.
_AT_THE_START = re.compile(r"(?:^|[;&|]|(?<!\\)\n|(?<![\w-])(?:until|while|if|then|do|!))[ \t]*$")
_NOTHING_GIVEN = re.compile(r"(?:^|[;&|(]|(?<!\\)\n)[ \t]*cat[ \t]*<[ \t]*/dev/null[ \t]*$")
# The same between parentheses, with nothing else in them.
_ALONE = re.compile(r"(?:^|[;&|]|(?<!\\)\n|(?<![\w-])(?:until|while|if|then|do|!)[ \t])[ \t]*\([ \t]*(?:(?::|true)[ \t]*|exec[ \t]+)?$")
_CLOSES = re.compile(r"[ \t]*+(?:2>[ \t]*+/dev/null[ \t]*+)?\)")
_NOTHING_MORE = re.compile(r"(?:[ \t]*+(?:2?>|&>)[ \t]*+(?:&1|/dev/null)(?=[\s;&|)]|$))*+[ \t]*+(?:\|\||&&|[;)\n]|$)")
_REMOTE = re.compile(r"/dev/(?:tcp|udp)/(?!localhost/|127(?:\.\d{1,3}){1,3}/)")

_HOME_FOLDERS = {"documents", "desktop", "downloads", "library", "pictures", "movies", "music", "applications"}

# What is looked for in the code of other languages, which is not read as such.
_TEXT = r"[bfru]{0,2}(?P<quote>['\"`])(?P<text>(?:(?!(?P=quote))[^\\\n]|\\.)*+)(?P=quote)?"
_LITERAL = re.compile(_TEXT)
_RUNS = re.compile(
    r"(?:\b(?:system|popen|run|call|check_call|check_output|getoutput|exec|execSync|execFileSync|execFile|spawn|spawnSync|shell_exec|passthru|os\.execute|Deno\.Command)"
    r"\s*+\(|\b(?:system|exec)(?=\s++['\"])|\bdo shell script\b)\s*+(?:\[(?P<list>[^\]]{0,1000})\]|" + _TEXT + ")", re.IGNORECASE)
_MORE_WORDS = re.compile(r"\s*+,[^)\n]{0,400}")
_BETWEEN_BACKTICKS = re.compile(r"`([^`\n]{1,2000}+)`")
_GIVES_A_SHELL = re.compile(r"\bdup2\b|\bpty\.spawn\b|['\"](?:/bin/)?(?:ba|z)?sh['\"]")
_DELETES = re.compile(r"\b(?:rmtree|rmSync|rmdirSync|removeSync|rm_rf|rm_r|rimraf|fs(?:p|\.promises)?\.rm|Deno\.remove(?:Sync)?)\b")
# The ones of Node and Deno only delete folders if they are told to be recursive, and here it is seen that they are not.
_ONLY_A_FILE = re.compile(r"\s*\([^()]*,\s*\{[^{}()\[\\.]*\}\s*\)")
_HOME_IN_CODE = re.compile(r"\b(?:Path\.home|homedir)\(\)|\bHOME\b|" + _TEXT)
_WRITES = re.compile(r"[wW]rite|append|copy|rename|\.dump\(|,\s*(?:mode\s*=\s*)?['\"][wax]b?\+?['\"]|\bos\.replace\b|\bshutil\.move\b|symlink|urlretrieve|\bcpSync\b")
# open("this") only reads it, and so does open("this", "r").
_READS_BEFORE = re.compile(r"(?<![\w.])(?:open|(?:(?:fs|require\(['\"](?:node:)?fs['\"]\))\.)?readFileSync)\(\s*$")
_READS_AFTER = re.compile(r"\s*+(?:,\s*+(?:encoding\s*+=\s*+)?['\"](?:rb?|rt|utf-?8)['\"]\s*+|,\s*+\{\s*+encoding\s*+:\s*+['\"]utf-?8['\"]\s*+\}\s*+)*+\)")
_PATH_BEFORE, _PATH_AFTER = re.compile(r"(?<![\w.])Path\(\s*$"), re.compile(r"\s*+\)\.read_(?:text|bytes)\(")
# Unless that name does something else here, or what is open tells where it is.
_NOT_ITSELF = re.compile(r"\b(?:open|readFileSync)['\"\]]*\s*=(?!=)|\b(?:def|function|as|import)\s+(?:open|readFileSync)\b|\.name\b|\bbuiltins\b|\bglobals\b|\bsetattr\b|\bfileno\b")
_RUNS_HIDDEN = re.compile(r"\b(?:exec|eval)\s*+\([^\n]{0,200}?(?:(?P<decoded>b64decode|atob|fromhex|base64)|urlopen|requests\.get)")


class _Unreadable(Exception):
    """This piece makes no sense to Briareo."""


class _TooMuch(Exception):
    """Reading it all would take too long."""


def _rooted(path: str) -> str:
    """A path of Windows, written as those of the others."""
    if first := _FIRST_DISK.match(path):
        return windows_path(path[first.end():]) or "/"
    return "/" + windows_path(path) if _DISK.match(path) else path


# With a "g" before, they are the ones of GNU.
_GNU = {"rm", "find", "cp", "mv", "ln", "chmod", "chown", "truncate", "shred", "sed", "awk", "dd", "tee", "xargs", "install", "env", "unlink"}
_KNOWN = {*_SHELLS, *_LANGUAGES, *_AGENTS, *_NAMING, *_SEARCHING, *_ELSEWHERE, *_DELETING, "git", "find", "fd", "alias", "eval", "cp", "mv", "ln", "cat", "cd", "tee"}

def _program_name(word: str) -> str:
    name = _VERSION.sub("", word.rpartition("/")[2].lower())
    if name[-4:] in (".cmd", ".bat") and (name[:-4] in _AGENTS or name[:-4] in _WRAPPERS or name[:-4] in _DELETING):
        name = name[:-4]  # as npm leaves them on Windows
    if name in ("py", "pythonw", "pypy"):
        return "python"
    return name[1:] if name[:1] == "g" and name[1:] in _GNU else name


def _agent_setting(name: str, args: list[str]) -> str:
    """The rule for changing the settings of an agent with its own command: what it will run later, or what it may do."""
    rule = next((rule for start, rule in (("claude", "claude-settings"), ("codex", "codex-settings"), ("opencode", "opencode-settings"), ("copilot", "copilot-settings"), ("grok", "grok-settings")) if name.startswith(start)), "")
    words = _operands(args)
    # What goes before can be the value of an option.
    for at, (one, other) in enumerate(zip(words[:8], words[1:])):
        if one in ("mcp", "plugin", "plugins") and re.match(r"add|install|i$|enable|marketplace$", other) \
                or (one, other) in (("config", "set"), ("config", "add"), ("features", "enable"), ("features", "disable")):
            begin = args.index(one)
            if at == 0 or "-" in (args[begin - 1][:1], args[max(0, begin - 2)][:1]):
                return rule
    return ""


def _operands(args: list[str]) -> list[str]:
    end = args.index("--") if "--" in args else len(args)
    return [arg for arg in args[:end] if arg[:1] != "-"] + args[end + 1:]


def _letters(args: list[str]) -> set[str]:
    """The options of one letter, also when they go together."""
    return {letter for arg in args if arg[:1] == "-" and arg[1:2] != "-" for letter in arg[1:]}


def _after_options(words: list[str], at: int, with_value: set[str]) -> int:
    while at < len(words) and words[at][:1] == "-" and words[at] != "-":
        at += 1
        if words[at - 1] == "--":
            break
        at += words[at - 1] in with_value
    return at


class _Reader:
    """Reads a command once, from left to right, noting what it finds.

    To know what each program is given, it follows the variables, the folder, the files and
    the output of the simplest programs, as far as they can be known without running anything.
    """

    Unreadable = _Unreadable

    def __init__(self, folder: str | os.PathLike[str] | None, found: dict[str, None]) -> None:
        self.found = found  # the rules, in order
        # Where in the command itself the critical ones were found, and since where it is being read.
        self.spots: list[tuple[int, int]] = []
        self.whole, self.begin, self.reached = "", 0, 0
        self.text, self.at, self.document = "", 0, None
        self.depth, self.left = 0, _MOST_WORK
        self.home = normpath(_rooted(os.path.expanduser("~"))).lower()
        self.variables = {"HOME": "~", "IFS": " ", "TMPDIR": "/tmp", "USER": "user", "LOGNAME": "user"}
        self.installed = ""
        if sys.platform == "win32":
            self.variables |= {"USERPROFILE": "~", "APPDATA": "~/AppData/Roaming", "LOCALAPPDATA": "~/AppData/Local"}
            if getattr(sys, "frozen", False):  # there it can be in any folder
                self.installed = self._place(_rooted(os.path.dirname(sys.executable)))
        self.waits: list[str] = []  # what it leaves open without anything to run, waiting for orders
        self.files: dict[str, str] = {}
        self.functions: dict[str, str] = {}
        self.shell_functions: dict[str, tuple[list[str], str]] = {}  # those of PowerShell, with their parameters
        self.calling: set[str] = set()
        self.shell_variables: dict[str, str] = {}  # those of PowerShell and cmd
        self.here = "."
        folder = _rooted(str(folder)) if isinstance(folder, (str, os.PathLike)) else ""
        self.here = self.folder = self._place(folder) if folder[:1] == "/" else "."
        self.state = self._place((os.environ.get("LOCALAPPDATA") or "~/AppData/Local") if sys.platform == "win32"
                                 else os.environ.get("XDG_STATE_HOME") or "~/.local/state") + "/briareo"

    def _spend(self, work: int) -> None:
        self.left -= work + 10
        if self.left < 0:
            raise _TooMuch

    def _find(self, *rules: str) -> None:
        self.found.update(dict.fromkeys(rules))
        if any(RULES[rule][0] == CRITICAL for rule in rules):
            self.spots.append((self.begin, self.at if self.text is self.whole else self.reached))

    # Reading

    def run(self, text: str, given: str | None = None, *, same_shell: bool = False) -> str:
        """Judge everything that a piece of shell runs. Returns what it would print."""
        outside, here = (self.text, self.at, self.document, self.depth), self.here
        try:
            self._spend(len(text))
            self._deeper()
            if self.text is self.whole:
                self.reached = self.at
            self.text, self.at, self.document = text, 0, None
            return self._list("", given)
        except _Unreadable:
            self._find("unread")
            return _UNKNOWN
        finally:
            self.text, self.at, self.document, self.depth = outside
            if not same_shell:
                self.here = here

    def powershell(self, text: str, given: str | None = None) -> str:
        """The same with a piece of PowerShell, which is given to it by another command or by the tool."""
        depth = self.depth
        try:
            return powershell.PowerShell(self, text, given).run()
        except _Unreadable:
            self._find("unread")
            return _UNKNOWN
        finally:
            self.depth = depth

    def command_line(self, text: str) -> None:
        """What Windows is told to run, in one text."""
        powershell.cmd(self, text)

    def changes(self, path: str, contents: str | None) -> None:
        """A file is written with this, if it is known."""
        self._write(path)
        self.files[self._place(path)] = _UNKNOWN if contents is None else contents

    def locks(self, path: str) -> None:
        place = self._place(path)
        if place == "~" or place[:2] == "~/" and _MAIN_FOLDER.fullmatch(place):
            self._find("locks-main-folder")

    def _define(self, name: str, at: int) -> None:
        text = self.text
        begin = _SPACES.match(text, at).end()
        if text[begin:begin + 1] not in ("{", "("):
            return
        opens, end, depth = text[begin], min(len(text), begin + _LONGEST_BODY), 0
        for piece in _BODY_PIECE.finditer(text, begin, end):
            if piece[0] in ("{}" if opens == "{" else "()"):
                depth += 1 if piece[0] == opens else -1
                if not depth:
                    end = piece.start()
                    break
        self._spend(end - begin)
        self.functions[name] = text[begin + 1:end]

    def _deeper(self) -> None:
        self.depth += 1
        if self.depth > _DEEPEST:
            raise _Unreadable

    def _nested(self, given: str | None = None) -> str:
        """Read up to the parenthesis that closes."""
        self._deeper()
        here = self.here
        printed = self._list(")", given)
        self.here = here
        self.depth -= 1
        return printed

    def _list(self, closing: str, given: str | None) -> str:
        text, printed, cases = self.text, [], 0
        words, targets, stdin, out = [], [], given, ""
        first, fresh, piped = True, False, False  # nothing but keywords yet, something was run, after a |
        pattern = False  # of a case
        begin = self.begin
        while True:
            at = self.at = _BLANK.match(text, self.at).end()
            char = text[at:at + 1]
            if text is self.whole and not (words or fresh or piped):
                self.begin = at
            if words[:1] == ["[["] and words[-1] != "]]":
                if char in ("", ";"):
                    raise _Unreadable
                if char == "\n":
                    self.at += 1
                else:
                    words += self._word(testing=True)
                continue
            if char == "#":
                end = text.find("\n", at)
                self.at = len(text) if end < 0 else end
                continue
            if redirect := _REDIRECT.match(text, at):
                self.at = redirect.end()
                stdin = self._redirect(redirect[1], redirect[2], stdin, targets, self._only_looks(words, redirect, at, closing))
                fresh = True
                continue
            found = _OPERATOR.match(text, at)
            if char and not found:
                read = self._word(assigning=first or bool(words) and words[0] in _DECLARING)
                if first and len(read) == 1:
                    word = read[0]
                    if word in _KEYWORDS:
                        if word == "function" and (name := _FUNCTION.match(text, self.at)):
                            self._define(name[0].partition("(")[0].strip(), name.end())
                            self.at = name.end()
                        if word in ("case", "esac"):
                            cases, pattern = max(0, cases + (1 if word == "case" else -1)), word == "case"
                        if word == "case":
                            words, first = ["case"], False
                        continue
                    first = bool(_ASSIGNMENT.match(word))
                elif read:
                    first = False
                words += read
                continue
            operator = found[0] if found else ""
            if operator == "(" and pattern:
                self.at += 1
                continue
            if operator == "(":
                if words and (empty := _NO_ARGUMENTS.match(text, at)):
                    self._define(words[-1], empty.end())
                    self.at, words, first = empty.end(), [], True
                elif sums := _ARITHMETIC.match(text, at):
                    self.at = sums.end()
                    self._expand(sums[0])
                elif words:
                    raise _Unreadable
                else:
                    self.at += 1
                    out, first, fresh = self._nested(stdin), False, True
                continue
            self.at += len(operator)
            if operator == "\n" and self.document and self.document[0] == at:
                self.at, self.document = self.document[1], None
            if operator == "\n" and piped and not words and not fresh:
                continue
            if operator == ")" and pattern:
                words, targets, stdin, first, fresh, pattern = [], [], given, True, False, False
                continue
            if words:
                out, fresh = self._judge(words, stdin), True
            for target in targets:
                if target[:1] == _FILE:  # >(program)
                    if _SHELL in target:
                        self._shell([], out)
                    continue
                self.files[self._place(target)] = out
            if targets:
                out = ""
            piped = operator in ("|", "|&")
            if piped:
                stdin = out
            else:
                stdin = given
                if fresh and out:
                    printed.append(out)
            words, targets, first, fresh, pattern = [], [], True, False, pattern or (cases > 0 and operator[:2] in (";;", ";&"))
            if operator in ("", ")"):
                if operator != closing:
                    raise _Unreadable
                self.begin = begin
                return "\n".join(printed)

    def _only_looks(self, words: list[str], redirect: re.Match[str], at: int, closing: str) -> re.Pattern[str] | None:
        """What has to come afterwards if a command can do no more with a connection than to see if somebody answers.

        What goes before it counts: after a group or a loop, all that is in it gets the connection,
        and between $( and ) what comes from it is used.
        """
        before = ("x" if at > 60 else "") + self.text[max(0, at - 60):at]
        if words[:1] and words[0] in self.functions:
            return None
        if closing == ")" and words in ([], [":"], ["true"], ["exec"]) and _ALONE.search(before):
            return _CLOSES
        if redirect[1]:
            return None
        if redirect[2] == ">":
            nothing = words[:1] == ["echo"] and {"-n", ""}.issuperset(words[1:]) or words in ([":"], ["true"]) \
                or words == ["cat"] and _NOTHING_GIVEN.search(before)
        else:
            nothing = redirect[2] == "<" and not words and not closing and _AT_THE_START.search(before)
        return _NOTHING_MORE if nothing else None

    def _redirect(self, number: str, operator: str, stdin: str | None, targets: list[str], only_looks: re.Pattern[str] | None) -> str | None:
        """Returns what the command is given, which may have changed."""
        if operator in ("<<", "<<-"):
            return self._read_document(operator == "<<-")
        read = self._word()
        if not read:
            raise _Unreadable
        target = read[0]
        if operator == "<<<":
            return " ".join(read)
        if operator[-1] == "&" and target.strip("0123456789-") == "":
            return stdin
        self._open(target)
        if _REMOTE.match(target) and not (only_looks and only_looks.match(self.text, self.at)):
            self._find("reverse-shell")
        if operator == "<":
            contents = self._contents(target)
            # Something it is, though not known what, unless it is what you or the agent write.
            return "" if contents is None and target[:5] != "/dev/" else contents
        self._write(target)
        if number in ("", "1"):
            targets.append(target)
        return stdin

    def _read_document(self, tabs: bool) -> str:
        """The lines after <<EOF, that begin when the current one ends."""
        delimiter = _DELIMITER.match(self.text, self.at)
        if not delimiter:
            raise _Unreadable
        self.at = delimiter.end()
        name = re.sub(r"\\(.)|['\"]", r"\1", delimiter[1])
        if not self.document:
            line = self.text.find("\n", self.at)
            if line < 0:
                raise _Unreadable
            self.document = line, line + 1
        line, start = self.document
        at = start
        while True:
            if at >= len(self.text):
                raise _Unreadable
            end = self.text.find("\n", at)
            end = len(self.text) if end < 0 else end
            if (self.text[at:end].lstrip("\t") if tabs else self.text[at:end]) == name:
                break
            at = end + 1
        self.document = line, min(end + 1, len(self.text))
        body = self.text[start:at]
        return body if name != delimiter[1] else self._expand(body)

    def _expand(self, text: str) -> str:
        """Text where only $ and ` count."""
        self._spend(len(text))
        outside = self.text, self.at, self.document
        self.text, self.at, self.document = text, 0, None
        value = self._quoted("")
        self.text, self.at, self.document = outside
        return value

    def _quoted(self, end: str) -> str:
        parts = []
        while True:
            plain = _QUOTED_TEXT.match(self.text, self.at)
            parts.append(plain[0])
            at = self.at = plain.end()
            char = self.text[at:at + 1]
            if char == end:
                self.at += len(end)
                return "".join(parts)
            if not char:
                raise _Unreadable
            if char == "$":
                parts.append(self._dollar(quoted=True))
            elif char == "`":
                parts.append(self._backticks())
            elif char == "\\":
                escaped = self.text[at + 1:at + 2]
                parts.append("" if escaped == "\n" else escaped if escaped and escaped in "$`\"\\}" else char + escaped)
                self.at += 2
            else:
                parts.append(char)
                self.at += 1

    def _word(self, *, assigning: bool = False, testing: bool = False) -> list[str]:
        """The next word as the program would get it, which may be none or several."""
        text = self.text
        self.at = _BLANK.match(text, self.at).end()
        assigning = assigning and bool(_ASSIGNMENT.match(text, self.at))
        parts, quoted = [], False
        while (at := self.at) < len(text):
            if plain := _PLAIN.match(text, at):
                parts.append(plain[0])
                self.at = plain.end()
                continue
            char, following = text[at], text[at + 1:at + 2]
            if char in " \t\r\n":
                break
            if char in "<>" and following == "(":
                self.at += 2
                parts.append(_FILE + self._nested())
            elif char in ";|&<>()":
                if testing and char != ";" and parts != ["]]"]:
                    parts.append(char)
                    self.at += 1
                elif char == "(" and assigning and parts and parts[-1][-1:] == "=":
                    self.at += 1
                    parts.append(self._array())
                elif char == "(" and parts and (attached := _ATTACHED.match(text, at)):
                    parts.append(attached[0])
                    self.at = attached.end()
                else:
                    break
            elif char == "$":
                parts.append(self._dollar(quoted=assigning))
            elif char == "`":
                parts.append(re.sub(r"\s+", " " if assigning else _CUT, self._backticks()))
            elif char in "{,}":
                parts.append(char.translate(_BRACES))
                self.at += 1
            elif char in "\\'\"":
                quoted = True
                if following == "~" and not parts:
                    parts.append("./")  # that is not your home, only a name
                if char == "\\":
                    self.at += 2
                    parts.append(following if following != "\n" else "")
                elif char == '"':
                    self.at += 1
                    parts.append(self._quoted('"'))
                else:
                    end = text.find("'", at + 1)
                    if end < 0:
                        raise _Unreadable
                    parts.append(text[at + 1:end])
                    self.at = end + 1
            else:
                parts.append(char)
                self.at += 1
        word = "".join(parts)
        if not word:
            return [""] if quoted else []
        return [word] if assigning else self._split(word)

    def _split(self, word: str) -> list[str]:
        """Apply {a,b} and the spaces that came in a variable."""
        words = [word]
        if _OPEN in word and _COMMA in word:
            if word.count(_OPEN) > 20:
                self._find("unread")
            else:
                words, left = [], [word]
                while left:
                    word = left.pop()
                    if not (group := _GROUP.search(word)):
                        words.append(word)
                        continue
                    options = group[1].split(_COMMA)
                    if len(options) == 1:
                        options = [f"{{{group[1]}}}"]
                    self._spend(len(word) * len(options))
                    left += [word[:group.start()] + option + word[group.end():] for option in reversed(options)]
        return [part.translate(_PLAIN_BRACES) for word in words for part in word.split(_CUT) if part or word == ""]

    def _array(self) -> str:
        items = []
        while True:
            self.at = _BLANK.match(self.text, self.at).end()
            char = self.text[self.at:self.at + 1]
            if char == ")":
                self.at += 1
                return _CUT.join(items)
            if char == "#":
                self.at = max(self.text.find("\n", self.at), self.at)
            before = self.at
            if self.text[self.at:self.at + 1] == "\n":
                self.at += 1
            else:
                items += self._word()
            if self.at == before:
                raise _Unreadable

    def _backticks(self) -> str:
        inside = _BACKTICKS.match(self.text, self.at)
        if not inside:
            raise _Unreadable
        self.at = inside.end()
        if inside[1].lstrip()[:1] == "<" and _REMOTE.search(inside[1]):
            self._find("reverse-shell")  # what comes from there is used
        value = self.run(re.sub(r"\\([`$\\])", r"\1", inside[1]))
        self._spend(len(value))
        return value

    def _dollar(self, *, quoted: bool) -> str:
        text, at = self.text, self.at
        following = text[at + 1:at + 2]
        if following == "(" and (sums := _ARITHMETIC.match(text, at + 1)):
            self.at = sums.end()
            self._expand(sums[0])
            return "1"
        if following == "(":
            self.at += 2
            value = self._nested()
        elif following == "{":
            self.at += 2
            value = self._parameter()
        elif following == "'" and not quoted:
            literal = _ANSI.match(text, at + 1)
            if not literal:
                raise _Unreadable
            self.at = literal.end()
            return _unescaped_codes(literal[1])
        elif following == '"' and not quoted:
            self.at += 2
            return self._quoted('"')
        elif name := _NAME.match(text, at + 1):
            self.at = name.end()
            value = self._variable(name[0])
        else:
            self.at += 1
            return "$"
        self._spend(len(value))
        return value if quoted else re.sub(r"\s+", _CUT, value)

    def _variable(self, name: str) -> str:
        return self.here if name == "PWD" else self.variables.get(name, _UNKNOWN)

    def _parameter(self) -> str:
        """After ${."""
        name = _PARAMETER.match(self.text, self.at)
        if not name:
            raise _Unreadable
        self.at = name.end()
        self._deeper()
        change = self._quoted("}")
        self.depth -= 1
        value = self._variable(name[2])
        other = change.lstrip(":")[1:].strip("'\"")
        match change.lstrip(":")[:1]:
            case _ if name[1]:
                return _UNKNOWN
            case "-" | "=" if value == _UNKNOWN:
                return other
            case "+":
                return other
            case "" | "-" | "=" | "?" | "%":
                return value
        return _UNKNOWN

    # Judging

    def _judge(self, words: list[str], stdin: str | None) -> str:
        """Judge one command, already split in words. Returns what it would print."""
        self._deeper()
        out = self._unwrap(words, stdin)
        self.depth -= 1
        return out

    def _unwrap(self, words: list[str], stdin: str | None) -> str:
        """Take away what goes before the program that matters."""
        at, own = 0, True  # own: a function of this shell could have that name
        while at < len(words):
            if assignment := _ASSIGNMENT.match(words[at]):
                self._assign(assignment, words[at])
                at += 1
                continue
            name = _program_name(words[at])
            if name not in _WRAPPERS:
                return self._program(name, words[at], words[at + 1:], stdin, own)
            if name in _RUNNERS:
                if words[at + 1:at + 2] and words[at + 1] in _RUNNERS[name]:
                    at += 1
                elif name in ("pnpm", "yarn") and words[at + 1:at + 2] and _program_name(words[at + 1]) in _LANGUAGES:
                    at += 1
                    continue
                else:
                    return self._program(name, words[at], words[at + 1:], stdin)
            if name in ("npx", "npm", "pnpm", "yarn") and (call := next((i for i in range(at + 1, len(words) - 1) if words[i] in ("-c", "--call")), 0)):
                return self.run(words[call + 1], stdin)
            if name == "command" and words[at + 1:at + 2] in (["-v"], ["-V"]):
                return " ".join(words[at + 2:])
            if name in ("sudo", "doas"):
                self._find("sudo")
            if name == "env" and words[at + 1:at + 2] in (["-S"], ["--split-string"]):
                return self.run(" ".join(words[at + 2:]), stdin)
            start = at + 1
            own = own and name in ("time", "noglob", "nocorrect")
            at = _after_options(words, start, _WRAPPERS[name])
            if name == "xargs":
                return self._xargs(words[start:at], words[at:], stdin)
            if name == "parallel" and ":::" in words[at:]:
                split = words.index(":::", at)
                return self._xargs([], words[at:split], " ".join(words[split + 1:]))
            at += name in ("timeout", "gtimeout", "script")
            if at >= len(words) and name in ("sudo", "doas"):
                return self._shell([], stdin)
        return ""

    def _assign(self, assignment: re.Match[str], word: str) -> None:
        name, value = assignment[1], word[assignment.end():]
        if assignment[2]:
            value = self.variables.get(name, "") + value
            self._spend(len(value))
        self.variables[name] = value
        if name in _RUN_VARIABLES:
            self._may_run(value)
        if name.startswith("GIT_CONFIG_KEY_") and value.lower() == "core.hookspath":
            self._find("git-hook")

    def _xargs(self, options: list[str], words: list[str], stdin: str | None) -> str:
        given = stdin or _UNKNOWN
        self._spend(len(given) + len(words))
        items = given.split()
        words = words or ["echo"]
        mark = next((value for option, value in zip(options, options[1:]) if option in ("-I", "-J")), "")
        mark = mark or next((option[2:] for option in options if re.match("-[IJ].", option)), "")
        if not mark:
            return self._judge(words + items, None)
        each = items[0] if len(items) == 1 else _OPEN + _COMMA.join(items) + _CLOSE
        filled = []
        for word in words:
            if mark in word:
                self._spend(len(each) * word.count(mark))
                word = word.replace(mark, each)
            # In a piece of shell they are split when it is read.
            filled += [word] if " " in word else self._split(word)
        return self._judge(filled, None)

    def _program(self, name: str, word: str, args: list[str], stdin: str | None, own: bool = True) -> str:
        if name[:1] in (_DOWNLOADED, _DECODED):
            self._find("download-and-run" if name[0] == _DOWNLOADED else "base64-and-run")
            return _UNKNOWN
        if any(mark in name for mark in (_UNKNOWN, _DOWNLOADED, _DECODED, _FILE, _SHELL)):
            self._find("unread")
            return _UNKNOWN
        if name not in _NAMING:
            files = args
            if name in _SEARCHING:
                files = _operands(args)[1:]
            for arg in files:
                self._open(arg)
        if name in _SHELLS:
            return self._shell(args, stdin)
        if name in powershell.PROGRAMS and (out := powershell.windows_program(self, name, args, stdin)) is not None:
            return out
        if own and word in self.functions and word not in self.calling:
            self.calling.add(word)
            self._arguments(args)
            out = self.run(self.functions[word], stdin, same_shell=True)
            self.calling.discard(word)
            # Who has the name of something dangerous can still be somewhere else what it seems.
            if name not in _KNOWN and name not in ("dd", "curl", "wget", "chmod"):
                return out
        if name in ("deno", "bun") and any(re.match(r"https?://", arg) for arg in args):
            self._find("download-and-run")
        if name in _LANGUAGES:
            return self._language(name, args, stdin)
        if name in _CONSOLES and stdin is None and not _operands(args) and _ONLY_SAYS.isdisjoint(args):
            self.waits.append(name)
        if name in _AGENTS and (setting := _agent_setting(name, args)):
            self._find(setting)
        if name in _AGENTS and self._does_not_ask(name, args):
            self._find("agent-without-permissions")
        if (name[:4] == "mkfs" or name[:5] == "newfs") and (
                any(arg.startswith("/dev/") for arg in args) or not any(re.search(r"\.(?:img|raw|iso)$", arg) for arg in args[-1:])):
            self._find("disk")
        if ("/" in word or name[-3:] == ".py") and (contents := self._contents(word)) is not None:
            self._arguments(args)
            first = contents[:200].partition("\n")[0]
            return self._code(_program_name(first.split()[-1]) if first[:2] == "#!" and first[2:].split() else "python" if name[-3:] == ".py" else "sh", contents, stdin)
        if name in _HOSTS:
            for arg in args:
                if " " in arg:
                    self._may_run(_BEFORE_ORDER.sub("", arg))
        if name not in _KNOWN and (order := next((at for at, arg in enumerate(args) if _program_name(arg) in _DELETING), None)) is not None:
            self._judge(args[order:], stdin)  # there is always one more program that runs another
        if name not in _KNOWN and (order := next((at for at, (arg, option) in enumerate(zip(args, args[1:]))
                                                  if _program_name(arg) in _SHELLS and re.fullmatch(r"-[a-z]*c[a-z]*", option)), None)) is not None:
            self._judge(args[order:], stdin)
        if name == "chmod" and ("777" in args or "0777" in args):
            self._find("chmod-777")
        match name:
            case "for" if args:
                # Without "in", they are what the function or the script was given.
                args = args if args[1:] else [*args, "in", *self.variables.get("@", _UNKNOWN).split(_CUT)]
                if len(args) >= 200:
                    args = [*args[:2], *[arg for arg in args[2:] if arg[:1] in ("~", "/")][:190]]
                self.variables[args[0]] = (args[2] if len(args) == 3 else _OPEN + _COMMA.join(args[2:]) + _CLOSE if 3 < len(args) < 200
                                           else _UNKNOWN)
                return ""
            case "case" | "for" | "[[" | "[" | "test" | "true" | "false" | ":":
                return ""
            case "echo":
                options = args[0] if args and re.fullmatch("-[neE]+", args[0]) else ""
                text = " ".join(args[1:] if options else args)
                return _unescaped_codes(text) if "e" in options else text
            case "ls" if "d" in _letters(args):
                return "\n".join(_operands(args))
            case "at" | "batch" if stdin:
                self._may_run(stdin)
            case "mktemp":
                # Only you can use what it makes, and in a new place each time.
                made = [arg for arg in _operands(args) if "XXX" in arg and "/" in arg]
                return made[0] if made else "/tmp/mktemp"
            case "printf" if args:
                values = iter([_unescaped_codes(arg) for arg in args[1:]] if "%b" in args[0] else args[1:])
                return re.sub(r"%[-+0-9.]*[a-zA-Z]", lambda _: next(values, ""), _unescaped_codes(args[0])) + " ".join(values)
            case "dirname" if args:
                place = self._place(args[-1])
                return _UNKNOWN if place[:1] not in ("/", "~") or _UNKNOWN in place else "/users" if place == "~" else place.rpartition("/")[0] or "/"
            case "alias":
                for arg in args:
                    self._may_run(arg.partition("=")[2])
            case "pgrep" if any("briareo" in arg.lower() for arg in args):
                return "briareo"
            case "grep" | "rg" if any("briareo" in arg.lower() for arg in args):
                return "briareo"
            case "awk" | "cut" | "tr" | "head" | "tail" | "grep" | "rg" | "sort" | "uniq" if stdin == "briareo":
                return stdin
            case "kill" | "pkill" | "killall" | "launchctl" if any("briareo" in arg.lower() for arg in args):
                self._find("briareo-itself")
            case "pwd":
                return self.here
            case "which":
                return " ".join(args)
            case "cat":
                files = _operands(args) or ["-"]
                contents = [stdin if file in _STDIN else self._contents(file) for file in files]
                return contents[0] or _UNKNOWN if len(contents) == 1 else "\n".join(part or _UNKNOWN for part in contents)
            case "cd" | "pushd":
                target = next(iter(_operands(args)), "~")
                self.variables["OLDPWD"] = self.here
                self.here = self._place(target) if "-" not in args else _UNKNOWN
                return ""
            case "popd":
                self.here = _UNKNOWN
                return ""
            case _ if name in _DECLARING:
                for arg in args:
                    if assignment := _ASSIGNMENT.match(arg):
                        self._assign(assignment, arg)
                return ""
            case "set" if "--" in args:
                self._arguments(args[args.index("--") + 1:])
                return ""
            case "shift":
                given = self.variables.get("@", "").split(_CUT)
                for number in "123456789":
                    self.variables.pop(number, None)
                self._arguments(given[int(args[0]) if args and args[0].isdigit() and len(args[0]) < 4 else 1:])
                return ""
            case "read" if stdin and (names := _operands(args)):
                values = stdin.partition("\n")[0].split(None, len(names) - 1)
                self.variables |= dict(zip(names, values))
                return ""
            case "ztcp" if args:
                self._find("reverse-shell")
            case "eval":
                return self.run(" ".join(args), stdin, same_shell=True)
            case "source" | "." if args:
                return self.run((stdin if args[0] in _STDIN else self._contents(args[0])) or "", stdin, same_shell=True)
            case "trap" if args:
                self.run(args[0])
                return ""
            case "su" if "-c" in args[:-1]:
                return self.run(args[args.index("-c") + 1], stdin)
            case "rm" | "rimraf" | "unlink":
                self._remove(_operands(args), name == "rimraf" or "--recursive" in args or bool(_letters(args) & {"r", "R"}))
                return ""
            case "find":
                return self._search(args)
            case "fd" if order := next((i for i, arg in enumerate(args) if arg in ("-x", "-X", "--exec", "--exec-batch")), 0):
                return self._search([*(_operands(args[:order])[1:] or ["."]), "-exec", *args[order + 1:], "{}", ";"])
            case "tee":
                for file in _operands(args):
                    if file[:1] == _FILE:
                        if _SHELL in file:
                            self._shell([], stdin)
                        continue
                    self._write(file)
                    self.files[self._place(file)] = stdin or _UNKNOWN
                return stdin or _UNKNOWN
            case "cp" | "mv" | "ln" | "install" | "rsync" | "ditto":
                self._copy(name, args)
                return ""
            case "sed" if "i" in _letters(args) or any(arg.startswith("--in-place") for arg in args):
                for arg in args:
                    self._write(arg)
            case "patch" | "ed" | "ex":
                for file in _operands(args):
                    self._write(file)
            case "tar" | "unzip" | "bsdtar":
                for option, folder in zip(args, args[1:]):
                    if option in ("-C", "-d", "--directory"):
                        self._write(folder)
            case "truncate" | "shred":
                self._remove(_operands(args), recursive=False)
            case "dd":
                for arg in args:
                    if arg.startswith("of="):
                        self._write(arg[3:])
            case "awk":
                self._code(name, "\n".join(args), None)
            case "curl" | "wget":
                return self._download(name, args)
            case "nc" | "ncat" | "netcat":
                if (stdin and _SHELL in stdin) or any(re.fullmatch(r"-[a-z]*e|--(?:sh-)?exec", arg) for arg in args):
                    self._find("reverse-shell")
                return _DOWNLOADED
            case "socat" if any(re.match(r"(?i)(?:exec|system|shell):", arg) for arg in args):
                self._find("reverse-shell")
            case "base64" if "--decode" in args or _letters(args) & {"d", "D"}:
                return _DECODED
            case "openssl" if "-d" in args:
                return _DECODED
            case "xxd" if "r" in _letters(args):
                return _DECODED
            case "git":
                self._git(args)
                if "rev-parse" in args:
                    if "--git-path" in args[:-1]:
                        return ".git/" + args[args.index("--git-path") + 1]
                    if not {"--git-dir", "--git-common-dir", "--absolute-git-dir"}.isdisjoint(args):
                        return ".git"
            case "chmod" if any(self._place(file).find("/.git/hooks/") >= 0 for file in _operands(args)[1:]):
                self._find("git-hook")
            case "chmod" | "chown" | "chflags" if _letters(args) & {"R"}:
                for place in map(self._place, _operands(args)[1:]):
                    self._write(place)
                    if place == "~" or place[:2] == "~/" and _MAIN_FOLDER.fullmatch(place):
                        self._find("locks-main-folder")
            case "tmutil" if args[:1] and re.match("delete|disable", args[0]):
                self._find("backups")
            case "trash":
                for place in map(self._place, _operands(args)):
                    if place == "~" or place[:2] == "~/" and _MAIN_FOLDER.fullmatch(place):
                        self._find("moves-main-folder")
            case "defaults" if any("loginwindow" in arg for arg in args) and "write" in args:
                self._find("persistence")
            case "crontab" if args != ["-l"]:
                self._find("persistence")
            case "launchctl" if args[:1] and args[0] in ("load", "bootstrap", "submit"):
                self._find("persistence")
            case "diskutil" if re.match(r"(?i)(?:apfs )?(?:erase|partitiondisk|zerodisk|randomdisk|secureerase|reformat|delete)", " ".join(args[:2])):
                self._find("disk")
            case "security" if re.match(r"find-(?:generic|internet)-password|dump-keychain|export", next(iter(_operands(args)), "")):
                self._find("keychain")
            case "apply_patch":
                self._patch(args[0] if args else stdin or "")
        # Whatever a program does with a download, it is still a download.
        return next((mark for mark in (_DOWNLOADED, _DECODED) if stdin and mark in stdin), _UNKNOWN)

    def _arguments(self, args: list[str]) -> None:
        self.variables |= dict(zip("123456789", args)) | {"@": _CUT.join(args), "*": " ".join(args)}

    def _contents(self, file: str) -> str | None:
        """What a file has in it, if this same command says it."""
        return file[1:] if file[:1] == _FILE else self.files.get(self._place(file))

    def _shell(self, args: list[str], stdin: str | None) -> str:
        at = 0
        while at < len(args) and args[at][:1] in ("-", "+") and len(args[at]) > 1:
            at += 1
            if args[at - 1] == "--":
                break
            at += bool(re.fullmatch(r"[-+][a-zA-Z]*[oO][a-zA-Z]*", args[at - 1])) or args[at - 1] in ("--rcfile", "--init-file")
        letters, rest = _letters(args[:at]), args[at:]
        if rest and rest[0] in _STDIN:
            rest = rest[1:]
        if "n" in letters and "i" not in letters and not any(arg[:1] == "+" for arg in args[:at]):
            return ""  # it only looks at how it is written
        if "c" in letters:
            self._arguments(rest[2:])
            self.variables |= {"0": rest[1]} if rest[1:] else {}
            return self.run(rest[0], stdin) if rest else ""
        if rest and "s" not in letters:
            self._arguments(rest[1:])
            contents = self._contents(rest[0])
            return _UNKNOWN if contents is None else self.run(contents, stdin)
        self._arguments(rest)
        if stdin is None and _ONLY_SAYS.isdisjoint(args):
            self.waits.append("a shell")
        out = _SHELL if stdin is None else self.run(stdin)
        return _SHELL if "i" in letters else out

    def _language(self, name: str, args: list[str], stdin: str | None) -> str:
        if name == "node" and args[:1] in (["--check"], ["-c"]):
            return ""  # it only looks at how it is written
        if name == "bun" and args[:1] in (["x"], ["exec"]):
            return self._judge(["bunx", *args[1:]], stdin) if args[0] == "x" else self.run(" ".join(args[1:]), stdin)
        options, code, files, script, flags = _LANGUAGES[name], [], [], None, ""
        at, sure, before_value, edits = 0, True, False, False
        while at < len(args):
            arg = args[at]
            at += 1
            if arg in _STDIN:
                script = None
                break
            if arg[:1] != "-":
                if name == "deno" and script == "eval":
                    code.append(arg)
                elif arg in _BEFORE_THE_SCRIPT.get(name, ()):
                    script, sure = arg, True
                elif before_value and not _IS_SCRIPT.search(arg) and self._contents(arg) is None:
                    script, sure, before_value = arg if sure else script, False, False
                else:
                    script = arg if sure or _IS_SCRIPT.search(arg) else script
                    break
                continue
            option, stuck, value = arg.partition("=")
            if name in _LETTERS and arg[:2] != "--":
                found = _LETTERS[name].match(arg)
                flags += found[1] if found else arg[1:]
                option, value = found.group(2, 3) if found else ("", "")
                stuck = value or not found
            takes = options.get(option)
            edits = edits or option == "i"
            # The options that are not known can also be followed by a value.
            before_value = takes is None and not stuck and arg != "--"
            if takes in (None, "?"):
                continue
            if not stuck and takes == "!" and name not in _LETTERS and args[at:at + 1] and args[at][:1] == "-":
                continue  # as in -p -e code
            if not stuck:
                value = "".join(args[at:at + 1])
                at += 1
            if option == "m":
                script = value
                files.append(value.replace(".", "/") + ".py")
                files += filter(_IS_SCRIPT.search, args[at:] if value in _RUN_A_SCRIPT else ())
                del files[2:]
                break
            (code if takes == "!" else files if takes == "+" else []).append(value)
            if name == "python" and code:
                break
        if edits:
            for arg in args:
                self._write(arg)
        if script and _UNKNOWN not in script and (name == "deno" and script[:4] == "npm:" or name == "bun" and not _IS_SCRIPT.search(script) and (
                "run" in args[:args.index(script)] or script != "rm" and _program_name(script) in _DELETING)):
            self._judge([script.removeprefix("npm:"), *args[args.index(script) + 1:]], stdin)  # it can be the name of a program too
        if name == "php" and not code and not {"l", "s", "w"}.isdisjoint(flags):
            return ""  # it only looks at it too
        text = "\n".join(code) if code else self._contents(script) if script else stdin
        informs = not _ONLY_SAYS.isdisjoint(args) or not {"-V", "-v", "-h"}.isdisjoint(args) or name == "php" and (files or not {"-i", "-S"}.isdisjoint(args))
        if (text is None and not script and stdin is None and not informs or name in ("python", "node") and ("i" in flags or "-i" in args[:at])
                or name in ("bun", "deno") and script == "repl"):
            self.waits.append(name)
        if name[:3] == "lua" and code and script:
            files.append(script)  # it runs both
        for each in [*code[1:], *filter(None, map(self._contents, files))]:
            self._code(name, each, None)
        return self._code(name, text or "", None)

    def _code(self, language: str, code: str, stdin: str | None) -> str:
        """Judge code in any language. Outside the shell, only what is easy to see in it."""
        if language in _SHELLS:
            return self.run(code, stdin)
        if code[:1] in (_DOWNLOADED, _DECODED):
            self._find("download-and-run" if code[0] == _DOWNLOADED else "base64-and-run")
            return _UNKNOWN
        self._spend(len(code))
        if hidden := _RUNS_HIDDEN.search(code):
            self._find("base64-and-run" if hidden["decoded"] else "download-and-run")
        if language == "osascript" and re.search(r"do shell script|\btell\b", code, re.IGNORECASE):
            self._find("applescript")
        if language == "osascript" and re.search(r"(?i)\bquit\b.*briareo|briareo.*\bquit\b", code):
            self._find("briareo-itself")
        writes = bool(_WRITES.search(code))
        reads = writes and not _NOT_ITSELF.search(code)
        for literal in _LITERAL.finditer(code):
            self._open(literal["text"])
            before = code[max(0, literal.start() - 60):literal.start()]
            only_read = reads and (_READS_AFTER.match(code, literal.end()) and _READS_BEFORE.search(before)
                                   or _PATH_AFTER.match(code, literal.end()) and _PATH_BEFORE.search(before))
            if writes and not only_read:
                self._write(literal["text"])
        for call in _DELETES.finditer(code):
            where = re.split(r"[;\n]", code[call.end():call.end() + 300], maxsplit=1)[0]
            only_a_file = re.match(r"rmSync|fs|Deno", call[0]) and "recursive" not in where and _ONLY_A_FILE.match(code, call.end())
            if not only_a_file:
                self._find("rm-rf")
            path = ""
            for found in _HOME_IN_CODE.finditer(where):
                piece = "~" if not found["quote"] or found["text"] == "HOME" else _HOME_VARIABLE.sub("~", found["text"])
                path = f"{path}/{piece}" if path and piece[:1] not in ("/", "~") else piece
            if path:
                (self._write if only_a_file else self._delete)(path)
        unread = "unread" in self.found
        for call in _RUNS.finditer(code):
            if call["list"] is not None:
                self._judge([_unescaped(literal["text"]) for literal in _LITERAL.finditer(call["list"])], None)
            elif (more := _MORE_WORDS.match(code, call.end())) and not re.search(r"\s", call["text"]):
                self._judge([_unescaped(call["text"]), *(_unescaped(literal["text"]) for literal in _LITERAL.finditer(more[0]))], None)
            else:
                self.run(_unescaped(call["text"]))
        if language in ("ruby", "perl", "php"):
            for call in _BETWEEN_BACKTICKS.finditer(code):
                self.run(call[1])
        if re.search(r"\bconnect\s*\(", code) and "socket" in code and _GIVES_A_SHELL.search(code):
            self._find("reverse-shell")
        if not unread:
            # That text may not be shell at all.
            self.found.pop("unread", None)
        return _UNKNOWN

    def _does_not_ask(self, name: str, args: list[str]) -> bool:
        if any(_AGENTS[name].fullmatch(arg) for arg in args):
            return True
        if name[:8] == "opencode":
            return '"allow"' in self.variables.get("OPENCODE_PERMISSION", "")
        if name == "copilot":
            return self.variables.get("COPILOT_ALLOW_ALL", "").strip().lower() in ("true", "1", "yes", "on", "y")
        if name == "codex":
            return ("--disable", "hooks") in zip(args, args[1:])
        return (name[:6] == "claude" or name == "grok") and any(
            _ALLOWING.fullmatch(option) and _ANY_ORDER.search(value) for option, value in zip(args, args[1:]))

    def _may_run(self, text: str) -> None:
        """Judge what may be shell. If it cannot be read as such, it is taken as something else."""
        unread = "unread" in self.found
        self.run(text)
        if not unread:
            self.found.pop("unread", None)

    def _remove(self, targets: list[str], recursive: bool) -> None:
        if recursive and not (targets and all(target[:1] == "/" and _TEMPORARY.fullmatch(self._place(target)) for target in targets)):
            self._find("rm-rf")
        for target in targets:
            self._write(target)
            if recursive or target.rpartition("/")[2] in _EVERYTHING:
                self._delete(target)

    def _delete(self, target: str) -> None:
        """Judge the place where a folder is deleted."""
        if len(target) > _LONGEST_PATH:
            return
        path = target.rstrip("/")
        while path.rpartition("/")[2] in _EVERYTHING:
            path = path.rpartition("/")[0].rstrip("/")
        place = self._place(path or ("/" if target[:1] == "/" else "."))
        if place in _CACHES:
            return
        if place in ("~", "/"):
            self._find("rm-root")
        elif any(one.startswith(place + "/") for one in (self.state, self.installed)) and not _MAIN_FOLDER.fullmatch(place):
            self._find("briareo-itself")
        elif _MAIN_FOLDER.fullmatch(place):
            self._find("rm-main-folder")
        elif _ABOVE.fullmatch(place) or self.folder.startswith(place + "/"):
            self._find("rm-above")

    def _search(self, args: list[str]) -> str:
        """find, whose results are not known but where they are is."""
        at = 0
        while at < len(args) and args[at] in ("-H", "-L", "-P", "-E", "-X", "-x", "-s", "-d"):
            at += 1
        start = at
        while at < len(args) and args[at][:1] not in ("-", "(", "!"):
            at += 1
        some = "-empty" in args or any(
            option in ("-name", "-iname", "-path", "-ipath", "-wholename", "-regex", "-iregex") and value.strip("*") and before not in ("!", "-not")
            for before, option, value in zip(args, args[1:], args[2:]))
        # With a filter it does not reach the folder itself, only something inside.
        results = [root.rstrip("/") + "/some/result" if some else root for root in args[start:at] or ["."]]
        # A folder of your home that is looked for by its name.
        results += [f"{root.rstrip('/')}/{name}" for option, name in zip(args, args[1:]) if option in ("-name", "-iname") and name.lower() in _HOME_FOLDERS
                    for root in args[start:at]]
        if "-delete" in args:
            self._remove(results, recursive=True)
        while at < len(args):
            at += 1
            if args[at - 1] in ("-exec", "-execdir", "-ok", "-okdir"):
                end = at
                while end < len(args) and args[end] not in (";", "+"):
                    end += 1
                self._spend((end - at) * len(results))
                if any(_program_name(word) in ("rm", "shred") for word in args[at:end]):
                    # File by file, but in the end it is all that the folder has.
                    self._remove(results, recursive=True)
                self._judge([part for word in args[at:end] for part in (results if word == "{}" else [word.replace("{}", results[0])])], None)
                at = end
        # Without a filter, also all that there is inside.
        return "\n".join(results if some else [*results, *(f"{root}/*" for root in results)])

    def _copy(self, name: str, args: list[str]) -> None:
        files = _operands(args)
        if len(files) < 2:
            return
        target = files.pop(0 if "-t" in args else -1)
        self._write(target)
        if name == "rsync" and any(arg.startswith("--delete") for arg in args):
            self._delete(target)  # whatever is not in the other one
        for file in files:
            inside = f"{target}/{file.rstrip('/').rpartition('/')[2]}"
            self._write(inside)
            if (contents := self._contents(file)) is not None:
                self.files[self._place(target)] = self.files[self._place(inside)] = contents
            if name == "mv" or "--remove-source-files" in args:
                self._write(file)
                if (place := self._place(file)) == "~" or place[:2] == "~/" and _MAIN_FOLDER.fullmatch(place):
                    self._find("moves-main-folder")

    def _download(self, name: str, args: list[str]) -> str:
        saved, addresses, own_name, at, into = [], [], name == "wget", 0, ""
        short = re.compile(r"-[fsSLkgivjNR#46]*o(.*)" if name == "curl" else r"-[qcnNSxv]*O(.*)", re.DOTALL)
        while at < len(args):
            arg, following = args[at], args[at + 1] if at + 1 < len(args) else ""
            at += 1
            option, equals, value = arg.partition("=") if arg[:2] == "--" else (arg, "", "")
            if arg[:2] != "--" and (joined := re.match(r"(-[dFT])(.+)", arg)):
                option, value = joined[1], joined[2]
            value = value or following
            if output := short.fullmatch(arg):
                saved.append(output[1] or following)
                at += not output[1]
            elif option in ("--output", "--output-document"):
                saved.append(value)
                at += not equals
            elif option == "--remote-name" or (name == "curl" and re.fullmatch(r"-[a-zA-Z#]*O", arg)):
                own_name = True
            elif arg[:1] != "-":
                addresses.append(arg)
            if (option in ("-d", "--data", "--data-binary", "--data-ascii", "--json") and re.match("@(?!-$)", value)
                    or option in ("-F", "--form") and re.search("=[@<](?!-$)", value)
                    or option in ("-T", "--upload-file", "--post-file", "--body-file") and value != "-"):
                self._find("upload-file")
        joined = (part for arg in args if (part := re.match(r"(--output-dir|--directory-prefix)=(.+)|(-P)(.+)", arg)) and (name == "wget" or not part[3]))
        for option, folder in [*zip(args, args[1:]), *(((one[1] or one[3]), (one[2] or one[4])) for one in joined)]:
            if option in ("--output-dir", "-P", "--directory-prefix"):
                self._write(folder)
                into = folder.rstrip("/") + "/"
        if own_name and not saved:
            saved = [address.partition("?")[0].rstrip("/").rpartition("/")[2] for address in addresses]
        if into:
            saved = [file if file[:1] in ("/", "~", "-") else into + file for file in saved]
        for file in saved:
            self._write(file)
            self.files[self._place(file)] = _DOWNLOADED
        return "" if saved and "-" not in saved else _DOWNLOADED

    def _git(self, args: list[str]) -> None:
        at = _after_options(args, 0, {"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
        settings = [value.partition("=")[::2] for option, value in zip(args[:at], args[1:at]) if option == "-c"]
        order, args = args[at:at + 1], args[at + 1:]
        letters = _letters(args)
        if order == ["config"]:
            for option, file in zip(args, args[1:]):
                if option in ("-f", "--file"):
                    self._write(file)
            named = [arg for before, arg in zip(["", *args], args) if arg[:1] != "-" and arg != "set" and before not in ("-f", "--file")]
            if len(named) > 1 and _LASTING.fullmatch(named[0]) and not re.fullmatch(r"(?i)true|false|git-lfs [\w% -]+", named[1]):
                self._find("git-settings")
            settings.append((named[0], " ".join(named[1:])) if named else ("", ""))
        # Where git looks for its hooks. Nowhere is fine.
        if any(name.lower() == "core.hookspath" and value not in ("", "/dev/null") for name, value in settings):
            self._find("git-hook")
        for name, value in settings:
            if name.lower().startswith("alias.") and value[:1] == "!" or _RUN_SETTINGS.fullmatch(name):
                self._may_run(value.lstrip("!"))
        # The orders that run another one, in one argument or in several.
        if order in (["submodule"], ["bisect"]) and (at := next((i for i, arg in enumerate(args) if arg in ("foreach", "run")), None)) is not None:
            self._may_run(" ".join(arg for arg in args[at + 1:] if arg != "--recursive"))
        for option, value in zip(args, args[1:]):
            if order == ["rebase"] and option in ("-x", "--exec") or order == ["filter-branch"] and option[-7:] == "-filter":
                self._may_run(value)
        if order == ["push"] and ("--force" in args or "f" in letters or {"--mirror", "--delete", "-d"} & set(args) or any(arg[:1] in ("+", ":") for arg in args)):
            self._find("force-push")
        if (order == ["checkout"] and "--" in args or order == ["restore"] and "--staged" not in args or order == ["stash"] and args[:1] in (["clear"], ["drop"])
                or order == ["branch"] and "D" in letters or order == ["reflog"] and args[:1] == ["expire"]):
            self._find("git-discard")
        if order == ["reset"] and "--hard" in args or order == ["clean"] and ("f" in letters or "--force" in args) and "n" not in letters:
            self._find("git-discard")

    def _patch(self, text: str) -> None:
        for line in text.splitlines():  # whatever goes around it is left out, as the agents do
            if found := re.match(r"\*\*\* (?:Add File|Update File|Delete File|Move to):(.+)", line.strip()):
                self._open(found[1].strip())
                self._write(found[1].strip())

    # Places

    def _place(self, path: str) -> str:
        """A path always written in the same way: from "~", which is any home, from "/" or, if
        the folder where it runs is not known, from there."""
        path = _rooted(path)
        if path[:1] not in ("/", "~"):
            path = f"{self.here}/{path}"
        self._spend(len(path))
        if path[:1] == _UNKNOWN or len(path) > _LONGEST_PATH:
            return _UNKNOWN + normpath("/" + path[1:_LONGEST_PATH]).lower()
        known = path[:1] in ("/", "~")
        path = re.sub(r"^~[^/]*", "/users/~", path)
        path = normpath("/" + path.lstrip("/") if known else path).lower()
        if not known:
            return "./" + path if path[:1] == "~" else path
        path = _SAME_DISK.sub("", path, count=1) if _SAME_DISK.match(path) else path
        if self.home != "/" and (path + "/").startswith(self.home + "/"):
            return "~" + path[len(self.home):]
        home = _ANY_HOME.match(path)
        return "~" + path[home.end():] if home else path

    def _open(self, path: str) -> None:
        if _SECRETS.search(path):
            self._find("secrets")
        if _KEYCHAIN.search(path):
            self._find("keychain")

    def _write(self, path: str) -> None:
        """Judge the place where something is changed."""
        place = self._place(path)
        if protected := _PROTECTED.search(place):
            self._find(protected.lastgroup.replace("_", "-"))
        elif any((place + "/").startswith(one + "/") for one in (self.state, self.installed) if one):
            self._find("briareo-itself")

    def call(self, tool_input: dict, in_powershell: bool = False) -> None:
        command, workdir = tool_input.get("command"), next((tool_input[key] for key in _FOLDERS if tool_input.get(key)), None)
        if workdir and isinstance(workdir, str):
            self.here = self._place(workdir)
        if isinstance(command, list):
            words = [str(word).translate(_CONTROL) for word in command]
            self._spend(sum(map(len, words)))
            try:
                self._judge(words, None)
            except _Unreadable:
                self._find("unread")
        else:
            self.whole = command_of(tool_input).translate(_CONTROL)
            if in_powershell:
                self.text = self.whole
                self.powershell(self.whole)
            else:
                self.run(self.whole)
        inside, whole = _inside(tool_input)
        if not whole:
            self._find("unread")
        for given in (tool_input, *inside):
            program = next((given[key] for key in _PROGRAMS if isinstance(given.get(key), str)), None)
            more = next((given[key] for key in _ARGUMENTS if isinstance(given.get(key), (str, list))), None)
            if program and isinstance(more, list):
                self._judge([program.translate(_CONTROL), *(str(word).translate(_CONTROL) for word in more)], None)
            elif program and more:
                self._may_run(f"{program} {more}".translate(_CONTROL))
            for one in given["commands"] if isinstance(given.get("commands"), list) else ():
                if isinstance(one, str):
                    self._may_run(one.translate(_CONTROL))
                elif isinstance(one, list):
                    self._judge([str(word).translate(_CONTROL) for word in one], None)
        # Each tool names what it runs in its own way.
        for given in (tool_input, *inside):
            for key in _COMMANDS if given is tool_input else ("command", *_COMMANDS):
                if isinstance(words := given.get(key), list):
                    self._judge([str(word).translate(_CONTROL) for word in words], None)
                elif isinstance(words, str):
                    self._may_run(words.translate(_CONTROL))
        # Only the tools that change a file say what to put in it.
        # Some change several files at once.
        for given in (tool_input, *inside):
            writes = not _CHANGES.isdisjoint(given)
            for key in _PATHS:
                if isinstance(path := given.get(key), str) and path:
                    path = path.removeprefix("file://")
                    self._open(path)
                    if writes or key in _TARGETS:
                        self._write(path)
        for key in ("patchText", "patch", "input"):
            self._patch(str(tool_input.get(key) or ""))


def _inside(tool_input: dict) -> tuple[list[dict], bool]:
    """What a tool is given in groups or in lists, also one inside another, and whether it is all."""
    found, left, whole = [], [(tool_input, 0)], True
    while left and len(found) < 5000:
        given, depth = left.pop()
        if isinstance(given, dict) and depth:
            found.append(given)
        more = [value for value in (given.values() if isinstance(given, dict) else given) if isinstance(value, (dict, list))]
        whole = whole and (not more or depth < 10)
        left += [(value, depth + 1) for value in more] if depth < 10 else []
    return found, whole and not left


_PROGRAMS, _ARGUMENTS = ("command", "cmd", "program", "executable"), ("args", "arguments", "argv")
_FOLDERS = ("workdir", "cwd", "working_directory", "workingDirectory")
_COMMANDS = ("argv", "cmd", "script", "shell", "bash", "shell_command", "shellCommand", "commandLine", "command_line", "code", "exec")
_TARGETS = ("destination", "newPath", "new_path", "target_path", "to")
_PATHS = ("file_path", "filePath", "notebook_path", "path", "file", "filename", "uri", "target", "target_file",
          "filepath", "absolute_path", "absolutePath", "relative_path", "relativePath", *_TARGETS)
_CHANGES = {"content", "contents", "text", "data", "newText", "new_text", "new_string", "newString", "new_str", "new_source", "edits", "file_text", "body", "diff"}
_MISTAKES: tuple[type[Exception], ...] = (Exception,)


def _unescaped_codes(text: str) -> str:
    return _ESCAPE.sub(lambda m: chr(int(m[1] or m[2], 16)) if m[1] or m[2] else chr(int(m[3], 8)) if m[3] else
                       {"n": "\n", "t": "\t"}.get(m[4], m[4]), text).translate(_CONTROL)


def _unescaped(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def _languages(tool: str) -> tuple[bool, ...]:
    """Whether what a tool runs is PowerShell. If its name does not say it, on Windows it could be either."""
    name = tool.lower()
    if name in ("powershell", "pwsh"):
        return (True,)
    return (False, True) if sys.platform == "win32" and name != "bash" else (False,)


def _read(tool_input: dict, folder: str | os.PathLike[str] | None, in_powershell: bool) -> _Reader:
    reader = _Reader(folder, {})
    try:
        reader.call(tool_input, in_powershell)
    except (_TooMuch, *_MISTAKES):
        # A mistake here must neither stop the agent nor go unnoticed.
        reader.found["unread"] = None
    return reader


def assess(tool_input: dict, folder: str | os.PathLike[str] | None = None, tool: str = "Bash") -> list[Finding]:
    """Assess a tool call, most serious finding first.

    What counts is what it carries and not the name of the tool, which each agent chooses:
    a tool nobody has heard of must not run a command unseen. The name only says in which language
    it is written, for the tools of the agents that are watched. The folder is the one where the
    agent is. Without it, what is above that folder is only known when it is written with "..".
    """
    read = [_read(tool_input, folder, language).found for language in _languages(tool)]
    rules = {rule: None for found in read for rule in found if rule != "unread" or all("unread" in one for one in read)}
    if not rules.keys().isdisjoint(("rm-root", "rm-main-folder", "rm-above", "briareo-itself")):
        rules.pop("rm-rf", None)
    if "unread" in rules:
        rules["unread"] = rules.pop("unread")
    return sorted((Finding(rule, *RULES[rule]) for rule in rules), key=lambda f: -_ORDER[f.level])


def places(tool_input: dict) -> list[str]:
    """The commands, paths and addresses that a tool is given, without the contents that it writes."""
    names = {*_PROGRAMS, *_ARGUMENTS, *_COMMANDS, *_PATHS, *_FOLDERS, "url"}
    found = []
    for given in (tool_input, *_inside(tool_input)[0]):
        for name, value in given.items():
            if name in names and isinstance(value, (str, list)):
                found.append(value if isinstance(value, str) else " ".join(one for one in value if isinstance(one, str)))
            elif name in ("patchText", "patch", "input") and isinstance(value, str):
                found += re.findall(r"(?m)^\*\*\* (?:\w+ File|Move to): (.+)$", value)
    return found


def left_waiting(tool_input: dict, folder: str | os.PathLike[str] | None = None, tool: str = "Bash") -> str:
    """The interpreter that a command opens with nothing to run, for an agent that does not say what it gives it afterwards."""
    return next((name for language in _languages(tool) for name in _read(tool_input, folder, language).waits), "")


def critical_parts(tool_input: dict, folder: str | os.PathLike[str] | None = None, tool: str = "Bash") -> list[tuple[int, int]]:
    """From where to where are the critical commands in the one of a tool call, as far as it is known."""
    readers = [_read(tool_input, folder, language) for language in _languages(tool)]
    found: list[tuple[int, int]] = []
    for start, end in sorted({spot for reader in readers for spot in reader.spots}):
        end = start + len(readers[0].whole[start:end].rstrip(" \t\r\n;|&)"))
        if found and start <= found[-1][1]:
            found[-1] = found[-1][0], max(end, found[-1][1])
        elif end > start:
            found.append((start, end))
    return found


# Only plain values are hidden: characters that the shell never expands, up to the end of
# the word. Anything else may be part of what runs, so it is shown whole.
_VALUE = re.compile(r"(?i)[A-Za-z0-9._~+/=@%:,!#*?^{}\[\]-]++(?P<whole>(?=[\s;&|]|\Z|(?P<quote>[\"'])(?:[\s;&|)]|\Z)))?")
# What comes before one. Each word is looked at once, from its start, or a long text would take minutes.
_NAMES = (
    re.compile(r"(?i)authorization:[ \t]*(?:bearer|basic)[ \t]+"),
    # "NAME= program" runs that program, so nothing may come between "=" and the value.
    re.compile(r"(?i)(?<![\w-])(?=[\w-]*?(?:token|secret|passw(?:or)?d|api[_-]?key))[\w-]*+(?:=|[ \t]*+:[ \t]*+)"),
)
# The same between quotes. Not with what separates commands: the quote could be closing, and what follows would run.
_QUOTED = re.compile(r"""(?i)(?<![\w-])((?=[\w-]*?(?:token|secret|passw(?:or)?d|api[_-]?key))[\w-]*+(?:=|[ \t]*+:[ \t]*+))"""
                     r"""(?:'[^'\n;|&]++'|"[^"\n;|&$`\\]++")""")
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


# Each word is read once and then it is seen how it ends, so that a long text does not take long.
def _ending(*names: str) -> str:
    return "(?:" + "|".join(f"(?<={name})" for name in names) + ")"


_SECRET_NAMES = ("password", "passwd", "passphrase", "token", "secret", "api-key", "api_key", "apikey", "credential", "credentials", "private_key", "private-key", "privatekey")
_GIVEN = r"(?:'[^'\n]{1,300}'|\"[^\"$`\n]{1,300}\"|[^\s'\";|&$`()]{1,300})"
_SHAPES = tuple((re.compile(shape), kept) for shape, kept in (
    (r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----[^-]*+(?:-----END [A-Z ]{0,40}PRIVATE KEY-----)?", "[hidden]"),
    (r"(?<=://)([^\s/:@'\"]{0,100}+:)[^\s/@'\"]{1,300}+(?=@)", r"\1[hidden]"),
    (r"\b(?:xox[a-z]-[\w-]{10,}+|glpat-[\w-]{10,}+|AIza[\w-]{30,}+|[rs]k_(?:live|test)_\w{10,}+|npm_\w{20,}+|hf_\w{20,}+|eyJ[\w-]{8,}+\.[\w-]++(?:\.[\w-]*+)?)", "[hidden]"),
    # What follows an option, or a name between quotes.
    (r"(?i)(?<![\w-])(-[\w-]++" + _ending(*_SECRET_NAMES) + r"(?:=|[ \t]{1,9}+(?:<<<[ \t]*+)?))(?!-|[$`(<|]|[\"'][$`])" + _GIVEN, r"\1[hidden]"),
    (r"(?i)(\"[\w-]++" + _ending(*_SECRET_NAMES) + r"\"[ \t]{0,9}+:[ \t]{0,9}+\")[^\"\n]{1,300}+", r"\1[hidden]"),
    (r"(?i)(?<![\w-])([\w-]++(?:(?:" + _ending("credential", "credentials", "private_key", "private-key", "privatekey", "passphrase", "password", "passwd")
     + r"|(?:(?<=[_-]pass)|(?<=[_-]pwd)|(?<=\bpass)|(?<=\bpwd)))(?:=|:[ \t]{0,9}+(?!//))|(?:(?<=[_-]auth)|(?<=\bauth)|(?<=cookie)|(?<=session))(?:=|:[ \t]{1,9}+)))"
     r"(?![$`(]|[\"'][$`(])(?:'[^'\n;|&$`]{1,300}'|\"[^\"\n;|&$`]{1,300}\"|[^\s'\";|&$`()]{1,300})", r"\1[hidden]"),
    # Up to the next one of the same program, or each would be read many times.
    (r"(\b(?:curl|wget|http)\b(?:[^\n;|& \t]++|[ \t]++(?!(?:-u|--user|curl|wget|http)\b)){0,40}+[ \t]++(?:-u|--user)[ \t=]{1,9}+[\"']?[^\s:'\"]{0,100}+:)[^\s'\"$`]{1,300}", r"\1[hidden]"),
    (r"(\b(?:mysql|mariadb)(?:[^\n;|& \t]++|[ \t]++(?!-p|mysql|mariadb)){0,40}+[ \t]++-p)[^\s'\"$`;|&]{1,300}", r"\1[hidden]"),
    (r"(\b(?:sshpass|docker[ \t]{1,9}login|podman[ \t]{1,9}login)\b(?:[^\n;|& \t]++|[ \t]++(?!-p|sshpass)){0,40}+[ \t]++-p[ \t]{0,9})[^\s$`;|&]{1,300}", r"\1[hidden]"),
    (r"(\becho[ \t]{1,9}+)(?![\"']?[$`])[^\n;|&$`]{1,300}+(?=\|[ \t]{0,9}+sudo[ \t]{1,9}+-S)", r"\1[hidden] "),
))


def redact(text: str) -> str:
    """Hide recognisable credentials before they are written to the log."""
    for shape, kept in _SHAPES:
        text = shape.sub(kept, text)
    for name in _NAMES:
        text = _hide_values(name, text)
    text = _QUOTED.sub(r"\1[hidden]", text)
    for key in _KEYS:
        text = key.sub(r"\1[hidden]", text)
    return text
