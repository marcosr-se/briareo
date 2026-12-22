<img src="assets/logo.svg" alt="A colossus with many arms watching three terminals" width="180">

# Briareo

A macOS app for running several Claude Code agents at once and keeping an eye on what they execute.

<img src="assets/screenshot.png" alt="Briareo stopping a dangerous command and asking what to do">

- Each agent works in its own terminal and its own folder. The list shows who is working, who is idle, who is waiting for you and who Briareo cannot see.
- The sidebar shows how much of your Claude subscription you have used, both in the current 5-hour session and in the week, and when each one resets.
- When you open it again, it offers to resume the conversations from last time, one by one or all together. Nothing is resumed until you ask.
- Every tool call shows up live in the activity panel.
- Risky commands come with a short explanation of why they are risky.
- Critical ones, such as `curl … | bash` or `rm -rf ~`, stop until you press **Reject** or **Allow**. One of the colossus's heads turns orange, in the window and in the Dock, and you get a notification.
- You can tell who is waiting without reading the terminals. `!` is a dangerous command. `?` is Claude Code asking for permission or asking you a question, which you answer in the terminal: the Dock icon jumps once and you get a notification. `✓` is a turn that ended while you were not looking, with only a notification.
- **Quiet** keeps all of that from interrupting you: no sound, no bouncing and no notifications. Dangerous commands still turn the icon and the window orange, and they still wait for your answer.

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

`⌘T` starts an agent, `⌘1` to `⌘9` switch between them, and `⌘D` turns Quiet on or off.

## How it works

| File | What it does |
|---|---|
| `window.py`, `web/` | The window, the Dock icon and the notifications, with pywebview and xterm.js |
| `hub.py` | Starts the agents, follows their logs and passes on your answers |
| `mailbox.py` | Holds the warnings, the activity and the terminal output until the window takes them |
| `pty_process.py` | Runs each agent in a pseudo-terminal |
| `events.py` | The Claude Code hooks: they log every action and wait for your answer |
| `saved.py` | Keeps the list of conversations to offer next time, and whether Quiet is on |
| `usage.py` | Reads the subscription usage that Claude Code reports |
| `rules.py` | The rules that classify commands |

Hooks are passed with `claude --settings`, so your own configuration is not modified. Claude Code only runs them once you trust the folder: if no event arrives within 30 seconds, the agent is shown as **not watched** until one does. The usage figures come from Claude Code's status line and refresh with each agent's replies. Briareo never reads your credentials.

Briareo does not call you about the agent you have in front, and calls once for each thing that waits, at most every 30 seconds per agent until you look at it. While a dangerous command needs an answer, the other calls are put off. An agent whose subagents are still running has not finished. Claude Code does not say when you accept a permission, only when the command ends, so Briareo takes Enter or the number of an option in that terminal as your answer.

Warnings do not wait for the terminals. If an agent prints more than the window can show, Briareo skips the oldest output of that terminal, says so there and in the activity panel, and asks Claude Code to repaint its screen.

Conversations are resumed with `claude --resume`, in the same folder. Briareo offers the ones that were in the window when it ended, even if it was killed. It leaves out the agents you closed with **Close agent** and those where nothing was written, also since the last `/clear`. The offer stays, next to any new agents, until you resume or dismiss it; dismissing it does not delete the conversations from Claude Code.

What Briareo stores is in `~/.local/state/briareo`, readable only by you:

- The log of each agent: its actions and the commands it ran.
- `state.json`: the folder and the session id of each conversation to offer, and nothing of what was said. It also remembers whether Quiet is on. A conversation is removed when you close the agent or dismiss the offer; the Quiet setting stays. If two copies of Briareo are open, only the first one uses this file: the second starts with Quiet off, and forgets your choice when it ends.
- `usage.json`: the latest usage figures.

If you don't answer a warning within nine minutes, Claude Code's own permission prompt takes over. It is never approved for you.

## Limits

The rules are text patterns, so an obfuscated command can get past them. They do not replace Claude Code's permissions or a sandbox, and a malicious program running under your user could forge an answer. The log hides the most recognisable credentials, but it cannot catch them all.

## Tests

```sh
uv run pytest
```

[xterm.js](https://xtermjs.org) is included under its MIT license.
