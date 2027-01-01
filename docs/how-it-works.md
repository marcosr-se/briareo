# How Briareo works

The [README](../README.md) says what Briareo does, and its [limits](../README.md#limits). Here are the details.

- [How agents are watched](#how-agents-are-watched)
- [When it calls you](#when-it-calls-you)
- [Conversations](#conversations)
- [Safe mode](#safe-mode)
- [Isolated copies](#isolated-copies)
- [Closing](#closing)
- [What it stores](#what-it-stores)
- [The code](#the-code)

## How agents are watched

Each watched agent has hooks that tell Briareo every action before it happens, and wait for your answer if it is dangerous. Briareo gives them when it opens the agent, so your own configuration is not modified.

The hooks talk to Briareo through a local socket, or a named pipe on Windows, that only your user can open, and each end asks the system who is at the other one. An agent only takes an answer from the Briareo that opened it, and Briareo only listens to what runs inside its agents, so nothing that an agent runs can approve its own commands. If a hook cannot reach Briareo, or something else answers it, the tool does not run. The same happens in an agent that you send to the background, because it no longer runs inside Briareo: open it again to go on.

What runs inside an agent can still send false events about that agent, but they cannot approve anything or take a warning away.

### Claude Code

- The hooks are passed with `claude --settings`.
- Claude Code only runs them once you trust the folder. If no event arrives within 30 seconds, the agent is shown as **not watched** until one does.
- If you don't answer a warning within nine minutes, Claude Code's own permission prompt takes over. With the screen locked or off that is after one minute, because with Remote Control its prompt can reach your phone and Briareo's card can't. It is Briareo who looks at the screen, and what it says to the hook is never a yes. A command that a skill runs while it loads has no such prompt, so it does not run.
- The usage figures, the effort, the model and how full its context is come from its status line. The figures refresh with each agent's replies, so what you use outside Briareo shows after the next one. Briareo never reads your credentials.

### OpenCode

- It is watched by a small plugin, named in an environment variable.
- Each one that Briareo opens has a server of its own (`opencode --standalone`), apart from the one that your other OpenCode windows share, and the same list of conversations.
- Before each tool the plugin asks Briareo. Whatever is not a clear yes, also nobody answering in nine minutes, means that it does not run. The commands are checked again at the last moment, in case another plugin has changed them.
- OpenCode does not ask whether you trust a folder: it loads the plugins that a project has as soon as you open it, and they run inside OpenCode, next to Briareo's. A project cannot turn off Briareo's from its configuration, but a malicious plugin could get around it. **Do not open with OpenCode a project that you do not trust.**

### Codex

- The hooks are given among its arguments (`-c`). Codex only runs the hooks that somebody has approved, and Briareo approves its own ones, only for that session. Those of a project still wait for you.
- Each one that Briareo opens works by itself (`--no-daemon`), apart from the server that your other Codex windows can share.
- Whatever is not a clear yes, also a failure of the hook or nobody answering in nine minutes, means that the tool does not run.
- Codex says nothing until your first message. Until then its agent is **ready**, and if Briareo still doesn't hear it after that, it says that it is not watched.

### GitHub Copilot

- Each one starts with a plugin of Briareo (`--plugin-dir`), only for that session. It only has hooks, and Briareo writes it among its own files. Your `~/.copilot` stays as it is.
- If the hook fails, Copilot doesn't run the tool. If nobody answers in nine minutes, Briareo says no.
- When you allow a command, Copilot can still ask you with its own permissions.
- Like Codex, it is **ready** until your first message.

### Grok Build

- Each one starts with a plugin of Briareo (`--plugin-dir`), only for that session. It only has hooks, and Briareo writes it among its own files. Your `~/.grok` stays as it is.
- The hook that checks is marked so that a failure of it is a no (`failClosed`). If nobody answers in nine minutes, Briareo says no.
- The plugin has another name each time that Briareo opens, so that the settings of a project can't have it turned off.
- When you allow a command, Grok can still ask you with its own permissions.
- Like Codex, it is **ready** until your first message.

### Agents that are not watched

An agent that is not watched is only a program in a terminal. Briareo doesn't read what it does and never counts it as "all good". It doesn't know which conversation it was in, so when you open it again you have to look for it there.

A command that you type to open an agent is not read by a shell, and its program is never looked for in the folder you open.

## When it calls you

- Briareo does not call you about the agents you have in sight. It calls once for each thing that waits, and leaves at least 30 seconds between calls of an agent for the same reason until you look at it.
- While a dangerous command needs an answer, the other calls are put off.
- An agent whose subagents are still running has not finished.
- Claude Code does not say when you accept a permission, only when the command ends, so Briareo takes Enter or the number of an option in that terminal as your answer.
- Warnings do not wait for the terminals. If an agent prints more than the window can show, Briareo skips the oldest output of that terminal, says so there and in the activity panel, and asks the agent to repaint its screen.

## Conversations

Conversations are resumed by their own agent (`claude --resume`, `opencode --session`, `codex resume`), in the same folder. Briareo offers the ones you closed and those that were in the window when it ended, even if it was killed. It leaves out terminals and the agents where nothing was written, also since the last `/clear`.

They stay in the list until you resume or remove them. Removing them does not delete the conversations from the agent. An agent opened with a command that you typed is only in the list until Briareo ends.

## Safe mode

Safe mode is on by default for Claude Code and Codex on a Mac. You can turn it off for a project in the list where you choose the agent. That counts from the next agent that you open or resume in that project, also in its subfolders and copies. The agents that are open go on as they were.

In Codex it is its own sandbox, without network. You can change it from inside with `/permissions`, and Briareo doesn't notice.

In Claude Code it is its [sandbox](https://code.claude.com/docs/en/sandboxing):

- A command can't write out of the project, apart from temporary files and the folder of downloads below. If Claude Code can't start the sandbox, it doesn't start.
- The settings of the project can't loosen it, and Claude can't ask to run a command out of it.
- Neither the commands nor the tools that edit files can change Briareo in your Applications folder, what it stores, or the settings, hooks, skills and plugins of Claude Code.
- What uv, pip and npm download goes to `~/.cache/briareo`, apart from your own caches. You can delete it at any time.
- Some things fail: `git worktree add`, changing the configuration of git or, usually, using your SSH keys, as in `git push`.

It doesn't limit what the commands read, except for some places with credentials, nor Claude's own tools to edit files, MCP servers, the hooks of the project or what you type after `!`. Anthropic says that it isn't a security boundary: for code that you don't trust, use a container or a virtual machine.

## Isolated copies

Two agents share their files if they are in the same git repository, also through a link or in different subfolders, or in the same folder outside git. If you open an agent where another one is at work, Briareo asks you first.

An isolated copy is a git worktree on its own branch:

| Agent | Who makes it | Folder in the repository | Branch |
|---|---|---|---|
| Claude Code | Claude Code, with `claude --worktree` | `.claude/worktrees/briareo-…` | `worktree-briareo-…` |
| The others | Briareo | `.briareo/worktrees/briareo-…` | `briareo-…` |

- It starts from the last commit of the folder you opened. Uncommitted changes and ignored files, such as `.env`, are not in it. With Claude Code, a [`.worktreeinclude`](https://code.claude.com/docs/en/worktrees) file can ask for them.
- It needs a git repository with at least one commit and, for Claude Code, a folder you already trust in it. If it cannot be made, the agent does not start in the same folder instead.
- The window shows which agents are in a copy and where it is. If Claude leaves its copy to go on in the project, the window says so from its next action.
- A conversation that was in a copy is resumed in that copy. If the copy is gone, Briareo says it was not found.
- Briareo never deletes a copy where an agent has worked, or its branch. Merge the branch and use `git worktree remove` when you are done (`git worktree unlock` first if git says it is locked). Claude Code itself does delete a copy with no changes when you leave it with `/exit`.
- When Briareo makes a copy, git runs no hook or filter, so nothing of the project is executed. That is why files kept with Git LFS are only pointers in it, until you run `git lfs pull` there, and submodules are empty.
- You may want `.claude/worktrees/` in your `.gitignore`, so that the copies are not listed as untracked files.

## Local models

With a local model the agent is still Claude Code, OpenCode or Codex, with the same hooks and the same safe mode. Only who answers it changes.

- When you ask for one, Briareo asks Ollama and LM Studio which models they have, at `127.0.0.1` and in their usual ports, 11434 and 1234. It asks nobody else.
- The models of the cloud of Ollama are not offered, because what you write to them leaves your computer.
- The address of the model goes in the settings of that agent, which count more than those of the project. Your own settings and your other agents stay as they are.
- OpenCode is told not to use any other provider, so its titles and summaries come from that model too. Codex's own web search is off.
- What leaves your computer is not only up to the model: the agent can still read web pages, and its commands and MCP servers can use the network.
- In a slow computer the first answer can take minutes, because the agent says a lot at the start. It waits up to 30 minutes for each one.
- A model has to have a context of 64,000 or more. Ollama gives only 4,000 with less than 24 GB of video memory, and the agent doesn't fit there. You change it in the settings of Ollama.
- Briareo tells the agent how much context the model has, so that it sums up the conversation in time. If the model isn't loaded yet, nobody knows, and it says 64,000.
- Its usage and how full its context is are not shown, because the agent doesn't know them for these models.
- LM Studio with **Require Authentication** on doesn't work yet, nor do other ports or other computers.
- An agent that you open with `ollama launch` in a terminal is not noticed, so it is **not watched**.

## What each message changed

Briareo takes a photo of the folder when you send a message and when the agent ends, and shows what is different between the two.

- A photo is a tree of git in Briareo's own folder. Nothing is written in your project or in its repository.
- A project can choose programs that git runs just to look at its files. Git works here without the settings of the project, so none of them runs.
- It begins when the agent opens. If you resume a conversation, what it changed before is not there.
- If you write another message before the agent ends, the first one ends there, and part of its work can be in the second.
- Submodules and other repositories inside the project are not looked at. Nor is a folder that takes more than ten seconds.
- An agent can tell git not to look at a file, and then its changes are not here. It is a help to read what it did, not a proof.
- OpenCode doesn't tell Briareo the text of your messages, so only their time is shown.

## Closing

Closing an agent, or quitting Briareo, also ends what it left running in the background, such as a development server. A program of macOS, or one that hides, can stay if it separated from the agent on purpose. The apps that it opened stay open, and so does what you leave running from your own terminal.

## What it stores

In `~/.local/state/briareo`, or `%LOCALAPPDATA%\Briareo` on Windows:

- **The log of each agent**: its actions, the commands it ran, what you answered to the dangerous ones and the folder it was in. Logs go after 30 days without changes, and the oldest ones before that if all of them take more than 50 MB.
- **`state.json`**: the folder, the session id and the name of the agent of each conversation to offer, and nothing of what was said. In an isolated copy, the folder is that of the copy. It also remembers your settings, the projects where safe mode is off and which usage warnings you have had. A conversation is removed when you take it off the list, and only the last 50 are kept. The settings stay.
- **`usage.json`**: the latest usage figures.

If two copies of Briareo are open, only the first one uses `state.json`. The second starts with the initial settings, and forgets your choices when it ends.

## The code

| File | What it does |
|---|---|
| `notices.py` | The notifications of the app on a Mac |
| `presence.py` | Whether the screen is locked or off |
| `window.py`, `web/` | The window, the Dock icon and the notifications, with pywebview and xterm.js |
| `hub.py` | Starts the agents, hears what they do and passes on your answers |
| `channel.py`, `listener.py` | The two ends of the way between an agent and Briareo, where each one checks who is at the other |
| `agents/` | The agents it can open. `claude.py`, `opencode.py` and `codex.py` launch each one and have its hooks. `terminal.py` is your own terminal |
| `opencode/` | The plugin that OpenCode loads to be watched |
| `shell/` | What zsh and bash read to notice the agents that you open by name |
| `rules.py` | Reads each command, finds what is risky in it and hides credentials from the log |
| `powershell.py` | Reads the commands of PowerShell and `cmd` for the rules |
| `card.py` | What the card of a dangerous command shows, with nothing out of sight |
| `events.py` | What the events of an agent mean and the log where they are kept, the same for any agent |
| `mailbox.py` | Holds the warnings, the activity and the terminal output until the window takes them |
| `pty_process.py` | Runs each agent in a pseudo-terminal |
| `processes.py` | Asks the system which process is which, and which one started it |
| `copies.py` | Tells when two agents would share their files, and makes the isolated copies |
| `saved.py` | Keeps the list of conversations to offer next time and your settings |
| `logs.py` | Who can read the logs and how long they are kept |
| `history.py` | Reads from the logs what was stopped and what you answered |
| `usage.py` | Reads the usage that the agents report |
| `names.py` | Makes the names of the agents short, visible and different from each other |
| `awake.py` | Keeps the computer from sleeping while an agent works |
| `windows/` | What is done in another way on Windows: the terminals, the channel, the processes and the window |
