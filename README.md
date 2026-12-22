<img src="assets/logo.svg" alt="A colossus with many arms watching three terminals" width="180">

# Briareo

A macOS app for running several Claude Code agents at once and keeping an eye on what they execute.

<img src="assets/screenshot.png" alt="Briareo stopping a dangerous command and asking what to do">

- Each agent works in its own terminal and its own folder. The list shows who is working, who is idle, who needs you and who Briareo cannot see.
- The sidebar shows how much of your Claude subscription you have used, both in the current 5-hour session and in the week, and when each one resets.
- Every tool call shows up live in the activity panel.
- Risky commands come with a short explanation of why they are risky.
- Critical ones, such as `curl … | bash` or `rm -rf ~`, stop until you press **Reject** or **Allow**. One of the colossus's heads turns orange, in the window and in the Dock, and you get a notification.

In Greek mythology, Briareus was a giant with a hundred arms and fifty heads.

## Install

You need macOS, [uv](https://docs.astral.sh/uv/) and [Claude Code](https://code.claude.com/docs) 2.1.295 or later.

```sh
git clone https://github.com/marcosr-se/briareo.git
cd briareo
uv run pyinstaller --noconfirm Briareo.spec
cp -R dist/Briareo.app /Applications/
```

To run it without building the app: `uv run briareo ~/project-a ~/project-b`.

`⌘T` starts an agent, and `⌘1` to `⌘9` switch between them.

## How it works

| File | What it does |
|---|---|
| `window.py`, `web/` | The window, the Dock icon and the notifications, with pywebview and xterm.js |
| `hub.py` | Starts the agents, follows their logs and passes on your answers |
| `pty_process.py` | Runs each agent in a pseudo-terminal |
| `events.py` | The Claude Code hooks: they log every action and wait for your answer |
| `usage.py` | Reads the subscription usage that Claude Code reports |
| `rules.py` | The rules that classify commands |

Hooks are passed with `claude --settings`, so your own configuration is not modified. Claude Code only runs them once you trust the folder: if no event arrives within 30 seconds, the agent is shown as **not watched** until one does. The usage figures come from Claude Code's status line and refresh with each agent's replies. Briareo never reads your credentials. Logs are stored in `~/.local/state/briareo`.

If you don't answer a warning within nine minutes, Claude Code's own permission prompt takes over. It is never approved for you.

## Limits

The rules are text patterns, so an obfuscated command can get past them. They do not replace Claude Code's permissions or a sandbox, and a malicious program running under your user could forge an answer. The log hides the most recognisable credentials, but it cannot catch them all.

## Tests

```sh
uv run pytest
```

[xterm.js](https://xtermjs.org) is included under its MIT license.
