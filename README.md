<img src="assets/logo.svg" alt="A colossus with many arms watching three terminals" width="180">

# Briareo

An app for macOS and Windows for running several coding agents at once, from any maker, and keeping an eye on what they execute.

<img src="assets/screenshot.png" alt="Three example agents side by side, and Briareo stopping a dangerous command of one of them until you answer">

- **See them all at once.** Up to four agents side by side, each in its own folder, and a list that says who is working, who has finished and who needs you.
- **It stops dangerous commands.** When an agent it watches wants to do something like `rm -rf ~` or `curl … | bash`, it stops and Briareo shows you the whole command until you press **Reject** or **Allow**.
- **Do something else meanwhile.** You get a notification when an agent waits for you, and only then.
- **Any agent.** Briareo watches Claude Code, OpenCode and Codex. Any other works too, always marked as **not watched**, because there it can't see or stop anything.
- **Private.** Briareo has no server and no account, and what it keeps stays on your computer. Each agent still talks to its own maker, as always.

It is a help, not a guarantee: read its [limits](#limits) before you trust it with something important.

## Install

You need macOS 13.3 or later, or Windows 11, and at least one coding agent. Briareo watches [Claude Code](https://code.claude.com/docs) from version 2.1.332, [OpenCode](https://opencode.ai) from version 2.6.7 and [Codex](https://learn.chatgpt.com/docs/codex/cli) from version 0.180.0.

Download it from [Releases](https://github.com/marcosr-se/briareo/releases): `apple` for a Mac with an Apple chip (M1 or later), `intel` for the other Macs and `windows` for a PC.

**On a Mac**, open the zip and move Briareo to your Applications folder.

Briareo isn't signed with a paid Apple account, so the first time macOS says that it can't check it. Close that message, go to **System Settings → Privacy & Security** and, near the end, press **Open Anyway**. macOS only asks once for each version.

**On Windows**, extract the zip to a folder of yours where it can stay, such as `%LOCALAPPDATA%\Programs`, and open `Briareo.exe` in it. It isn't signed either, so Windows says that it protected your PC: press **More info** and then **Run anyway**. If your PC has Smart App Control on, Windows doesn't let you open it.

What you download was built by GitHub from the code in this repository. You can check it with [GitHub's program](https://cli.github.com):

```sh
gh attestation verify Briareo-*.zip --repo marcosr-se/briareo
```

To build it yourself, you also need [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/marcosr-se/briareo.git
cd briareo
uv run pyinstaller --noconfirm Briareo.spec
cp -R dist/Briareo.app /Applications/  # on Windows it is the folder dist\Briareo
```

To run it without building the app: `uv run briareo ~/project-a ~/project-b`.

Briareo doesn't look for new versions by itself: you can **Watch** this repository to know of them. To update it, quit Briareo, move the old app to the Trash and install the new one in the same way. Don't copy it over the old one, or macOS may not open it. On Windows, quit it and put the new folder in place of the old one. What it keeps stays.

To uninstall it, move the app to the Trash and delete `~/.local/state/briareo` and `~/.cache/briareo`. On Windows, delete its folder and `%LOCALAPPDATA%\Briareo`. The isolated copies stay in your projects until you remove them, because your work may be in them.

`⌘T` starts an agent, `⇧⌘T` opens a terminal, `⌘1` to `⌘9` switch between them, `⌘J` goes to the dangerous command that waits (then `Tab` to the answers), `⌘D` turns Quiet on or off, and `⌘,` opens the settings.

On Windows they are `Ctrl+Shift+N`, `Ctrl+Shift+T`, `Ctrl+1` to `Ctrl+9`, `Ctrl+Shift+J`, `Ctrl+Shift+D` and `Ctrl+,`. In a terminal, `Ctrl+C` copies if something is selected and otherwise goes to the agent, and `Ctrl+V` pastes.

## On Windows

It does the same as on a Mac, with these differences:

- Closing the window leaves Briareo by the clock, where its icon brings it back. To quit, right-click that icon.
- There is **no safe mode**, because the sandbox of Claude Code doesn't work on Windows. Briareo still stops the dangerous commands that it recognises, in PowerShell, `cmd` and Bash, but nothing else holds the rest.
- **New terminal** opens PowerShell, and an agent is noticed there when you type its name.
- Windows lets any program press keys in the windows of others. Briareo stops the commands that do it in the usual ways, but a program made for it could answer a card in your place. On a Mac, the system asks you first.
- Agents inside WSL are not watched.
- What it stores is in `%LOCALAPPDATA%\Briareo`.
- It is new, and has been tried much less than on a Mac.

## Everything it does

- Each agent works in its own terminal and its own folder. The list shows who is working, who is idle, who is waiting for you and who Briareo cannot see.
- Each time you open a folder you choose the agent: one of those you have installed, or any other command. Briareo **watches** Claude Code, OpenCode and Codex, so it sees their commands and can stop them. The rest, such as Gemini CLI, work as in any terminal, always under a notice that they are **not watched**.
- Select text in a terminal and **Send to…** takes it to another agent, with a message of yours if you want. You see all of it first. If Briareo doesn't watch that agent, or it is a Codex that isn't working, it leaves the text there and you press Enter. In programs that use the mouse, such as OpenCode, hold ⌥ to select.
- **−** takes an agent out of the way, to the bottom left, while it goes on working. Click it there to bring it back, or **×** to close it. Its warnings show up all the same.
- **New terminal** opens your own shell in your home folder, without an agent. **Terminal**, in the list of agents, opens it in the folder you chose. Briareo neither checks nor records what you do there. If you type the name of an agent, such as `claude`, that terminal becomes the agent until it ends, and it is watched if it can be. This works in zsh and bash, and in PowerShell on Windows.
- Up to four agents are in sight at once: a big one on the left and the rest on its right. Drag the title of a panel onto another to swap them, or the space between them to change their size. **Reset layout** lets Briareo place them again, and **One** shows only the agent you are using.
- Claude Code and, on a Mac, Codex open in **safe mode**: its commands can only change files in the project. You can turn it off for a project in the list where you choose the agent, and the window shows **Safe** or **Standard** next to the name. OpenCode has no safe mode.
- Click the name of an agent, above its terminal, to change it. If you open an agent in a project where another one is at work, Briareo offers an **isolated copy**, so that they don't overwrite each other's files.
- The sidebar shows the usage of the agent in front of you. With Claude Code, how much of your subscription is used in the current 5-hour session and in the week, and when each one resets. With OpenCode, the cost and the tokens of its conversation. Codex doesn't tell it.
- When an agent can't start, closes or stops because of an error, it says what happened and what to do, with a button to open it again.
- The red button only closes the window: the agents go on, their warnings still reach you, and the Dock icon brings everything back as it was. `⌘Q` stops them and quits.
- What you close stays at the bottom left, also the next time you open Briareo. Click it to go on with its conversation, or **×** to take it off the list. Nothing is resumed until you ask.
- Every tool call of a watched agent shows up live in the activity panel.
- Risky commands come with a short explanation of why they are risky.
- Critical ones, such as `curl … | bash` or `rm -rf ~`, stop until you press **Reject** or **Allow**. One of the colossus's heads turns orange, in the window and in the Dock, and you get a notification. The card shows the whole command, with the dangerous part marked, blank lines counted and invisible characters written with their code. If it doesn't fit, **Allow** waits until you have scrolled to its end. Allowing it doesn't turn safe mode off, so it may still be stopped.
- You can tell who is waiting without reading the terminals. `!` is a dangerous command. `?` is the agent asking for permission or asking you a question, which you answer in the terminal: the Dock icon jumps once and you get a notification. `✓` is a turn that ended while you were not looking, with only a notification.
- Briareo tells you once when 80% of the Claude session or week is used, and once more at 95%. While an agent works it keeps the Mac from sleeping by itself, only if it is plugged in. Both can be turned off in **Settings**, next to the size of the text.
- **Quiet** keeps all of that from interrupting you: no sound, no bouncing and no notifications. Dangerous commands still turn the icon and the window orange, and they still wait for your answer.

In Greek mythology, Briareus was a giant with a hundred arms and fifty heads.

## How it works

| File | What it does |
|---|---|
| `window.py`, `web/` | The window, the Dock icon and the notifications, with pywebview and xterm.js |
| `hub.py` | Starts the agents, hears what they do and passes on your answers |
| `channel.py`, `listener.py` | The two ends of the way between an agent and Briareo, where each one checks who is at the other |
| `windows/` | What is done in another way on Windows: the terminals, the channel, the processes and the window |
| `powershell.py` | Reads the commands of PowerShell and `cmd` for the rules |
| `processes.py` | Asks the system which process is which, and which one started it |
| `mailbox.py` | Holds the warnings, the activity and the terminal output until the window takes them |
| `pty_process.py` | Runs each agent in a pseudo-terminal |
| `agents/` | The agents it can open. `claude.py`, `opencode.py` and `codex.py` launch each one and have its hooks, which tell Briareo every action and wait for your answer |
| `opencode/` | The plugin that OpenCode loads to be watched |
| `events.py` | What the events of an agent mean and the log where they are kept, the same for any agent |
| `logs.py` | Who can read the logs and how long they are kept |
| `saved.py` | Keeps the list of conversations to offer next time and your settings |
| `awake.py` | Keeps the computer from sleeping while an agent works |
| `names.py` | Makes the names of the agents short, visible and different from each other |
| `copies.py` | Tells when two agents would share their files, and makes the isolated copies |
| `usage.py` | Reads the usage that the agents report |
| `rules.py` | Reads each command, finds what is risky in it and hides credentials from the log |
| `card.py` | What the card of a dangerous command shows, with nothing out of sight |

An agent that is not watched is only a program in a terminal: Briareo doesn't read what it does, doesn't know which conversation it was in, so when you open it again you have to look for it there, and never counts it as "all good". A command that you type is not read by a shell, and its program is never looked for in the folder you open.

The hooks of Claude Code are passed with `claude --settings`, so your own configuration is not modified. Claude Code only runs them once you trust the folder: if no event arrives within 30 seconds, the agent is shown as **not watched** until one does. The usage figures come from Claude Code's status line and refresh with each agent's replies. Briareo never reads your credentials.

OpenCode is watched by a small plugin, named in an environment variable, so your configuration is not modified either. It needs OpenCode 2.6.7 or later. Each one that Briareo opens has a server of its own (`opencode --standalone`), apart from the one that your other OpenCode windows share, and the same list of conversations. Before each tool the plugin asks Briareo, and whatever is not a clear yes, also nobody answering in nine minutes, means that it does not run. The commands are checked again at the last moment, in case another plugin has changed them.

OpenCode does not ask whether you trust a folder: it loads the plugins that a project has as soon as you open it, and they run inside OpenCode, next to Briareo's. A project cannot turn off Briareo's from its configuration, but a malicious plugin could get around it. **Do not open with OpenCode a project that you do not trust.**

Briareo does not call you about the agent you have in front, and calls once for each thing that waits, at most every 30 seconds per agent until you look at it. While a dangerous command needs an answer, the other calls are put off. An agent whose subagents are still running has not finished. Claude Code does not say when you accept a permission, only when the command ends, so Briareo takes Enter or the number of an option in that terminal as your answer.

Warnings do not wait for the terminals. If an agent prints more than the window can show, Briareo skips the oldest output of that terminal, says so there and in the activity panel, and asks Claude Code to repaint its screen.

Codex is watched by hooks too, given among its arguments (`-c`), so your configuration is not modified. Codex only runs the hooks that somebody has approved, and Briareo approves its own ones, only for that session. Those of a project still wait for you. It needs Codex 0.180.0 or later, and each one that Briareo opens works by itself (`--no-daemon`), apart from the server that your other Codex windows can share. Whatever is not a clear yes, also a failure of the hook or nobody answering in nine minutes, means that the tool does not run. Codex says nothing until your first message: until then its agent is **ready**, and if Briareo still doesn't hear it after that, it says that it is not watched.

Conversations are resumed by their own agent (`claude --resume`, `opencode --session`, `codex resume`), in the same folder. Briareo offers the ones you closed and those that were in the window when it ended, even if it was killed. It leaves out terminals and the agents where nothing was written, also since the last `/clear`. They stay in the list until you resume or remove them; removing them does not delete the conversations from Claude Code. An agent opened with a command that you typed is only in the list until Briareo ends.

Safe mode is the [sandbox of Claude Code](https://code.claude.com/docs/en/sandboxing), which Briareo turns on for each agent without changing your settings. In it:

- A command can't write out of the project, apart from temporary files. If Claude Code can't start the sandbox, it doesn't start.
- The settings of the project can't loosen it, and Claude can't ask to run a command out of it.
- Neither the commands nor the tools that edit files can change Briareo, what it stores, or the settings, hooks, skills and plugins of Claude Code.
- What uv, pip and npm download goes to `~/.cache/briareo`, apart from your own caches. You can delete it at any time.
- Some things fail: `git worktree add`, changing the configuration of git or, usually, using your SSH keys, as in `git push`. Do them in your own terminal, or turn safe mode off for that project.

Turning it off or on counts from the next agent that you open or resume in that project, also in its subfolders and copies. The agents that are open go on as they were.

Closing an agent, or Briareo, also ends what it left running in the background, such as a development server. A program of macOS, or one that hides, can stay if it separated from the agent on purpose. The apps that it opened stay open, and so does what you leave running from your own terminal.

Two agents share their files if they are in the same git repository, also through a link or in different subfolders, or in the same folder outside git. Opening a folder like that asks you first; any other opens straight away. The isolated copy is a git worktree on its own branch. Claude Code makes its own with `claude --worktree`, in `.claude/worktrees/briareo-…` of the repository and on the branch `worktree-briareo-…`. Briareo makes those of the other agents, in `.briareo/worktrees/briareo-…` and on the branch `briareo-…`:

- It starts from the last commit of the folder you opened. Uncommitted changes and ignored files, such as `.env`, are not in it. With Claude Code, a [`.worktreeinclude`](https://code.claude.com/docs/en/worktrees) file can ask for them.
- It needs a git repository with at least one commit, and, for Claude Code, a folder you already trust in it. If it cannot be made, the agent does not start in the same folder instead.
- The window shows which agents are in a copy and where it is. If Claude leaves its copy to go on in the project, the window says so from its next action.
- A conversation that was in a copy is resumed in that copy. If the copy is gone, Briareo says it was not found.
- Briareo never deletes a copy or its branch: merge the branch and use `git worktree remove` when you are done (`git worktree unlock` first if git says it is locked). Claude Code itself does delete a copy with no changes when you leave it with `/exit`.
- When Briareo makes a copy, git runs no hook or filter, so nothing of the project is executed. That is why files kept with Git LFS are only pointers in it, until you run `git lfs pull` there, and submodules are empty.
- You may want `.claude/worktrees/` in your `.gitignore`, so that the copies are not listed as untracked files.

The hooks talk to Briareo through a local socket, or a named pipe on Windows, that only your user can open, and each end asks the system who is at the other one. An agent only takes an answer from the Briareo that opened it, and Briareo only listens to what runs inside its agents, so nothing that an agent runs can approve its own commands. If a hook cannot reach Briareo, or something else answers it, the tool does not run. The same happens in an agent that you send to the background, because it no longer runs inside Briareo: open it again to go on. What runs inside an agent can still send false events about that agent, but they cannot approve anything or take a warning away.

What Briareo stores is in `~/.local/state/briareo`, readable only by you:

- The log of each agent: its actions, the commands it ran and the folder it was in. Logs go after 30 days without changes, and the oldest ones before that if all of them take more than 50 MB. **Delete history**, in the settings, removes them all.
- `state.json`: the folder, the session id and the name of the agent of each conversation to offer, and nothing of what was said. In an isolated copy, the folder is that of the copy. It also remembers your settings, the projects where safe mode is off and which usage warnings you have had. A conversation is removed when you take it off the list, and only the last 50 are kept; the settings stay. If two copies of Briareo are open, only the first one uses this file: the second starts with the initial settings, and forgets your choices when it ends.
- `usage.json`: the latest usage figures.

If you don't answer a warning within nine minutes, Claude Code's own permission prompt takes over. It is never approved for you.

## Limits

In a terminal, an agent is only noticed when you type its name: not by its full path, nor from an alias or a function of yours, a script or another shell. It works in zsh, bash and PowerShell.

Briareo only checks the commands of watched agents. It can neither see nor stop those of the others.

The rules read a command much as a shell would, without running anything: what counts is the programs it runs and what they are given, not the text it carries. These stop the agent:

- Deleting your home folder, one of its main folders, those of the system, or a folder that contains the project.
- Running what has just been downloaded or decoded, opening a reverse shell, or erasing a disk.
- Changing what runs by itself later: the startup files of your shell, `LaunchAgents`, git hooks and the settings of Claude Code, OpenCode and Codex. Also Briareo itself and what it stores.
- On Windows, also pressing keys in other windows, starting a program apart from the agent, changing where programs are looked for, and turning off its protections.
- Reading passwords from your keychain, or starting another agent in a way that it does not ask before running commands.

Other risky commands only get a warning, and so does a command that Briareo couldn't fully read. The rules catch the usual ways of writing each thing, but a command made to hide what it does can get past them. They don't look inside the scripts and programs that a command runs, unless that same command wrote them, nor at what is run in a container or in another computer, and see only the most obvious in Python, JavaScript and other languages. They do not replace Claude Code's permissions or a sandbox. The card shows credentials as they are, so that nothing in the command is hidden from you. The log hides the most recognisable ones, but it cannot catch them all.

In Codex, what it types in a program that is already open doesn't go through the hooks, nor do its web searches. That is why opening `bash`, `python` or another interpreter with nothing to run stops it. A program of another kind that takes orders, such as a database client, is not noticed. What you have allowed for ever in its own rules (`~/.codex/rules`) runs out of its sandbox, but Briareo still checks it. At the end of a `/review` it can still say that it is working until your next message. The way in which Briareo approves its hooks is not documented by OpenAI: if a new version changes it, the agent is marked as not watched.

Safe mode limits the commands that the agent runs. In Codex it is its own sandbox, without network, and you can change it from inside with `/permissions`: Briareo doesn't notice. What follows is about Claude. It doesn't limit what they read, except for some places with credentials, nor Claude's own tools to edit files, MCP servers, the hooks of the project or what you type after `!`. Anthropic says that it isn't a security boundary: for code that you don't trust, use a container or a virtual machine.

## Tests

```sh
uv run pytest
```

## License

[MIT](LICENSE). [xterm.js](https://xtermjs.org) is included under its own MIT license.
