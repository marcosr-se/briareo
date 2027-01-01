<img src="assets/logo.svg" alt="A colossus with many arms watching three terminals" width="180">

# `>briareo_`

A desktop app for macOS and Windows that runs several coding agents side by side, such as Claude Code, OpenCode, Codex, GitHub Copilot and Grok Build, and stops their dangerous commands until you answer.

<img src="assets/screenshot.png" alt="Three example agents side by side, and Briareo stopping a dangerous command of one of them until you answer">

It is for people who use coding agents in the terminal and want to have more than one at work. With several terminal tabs, you have to look at each one to know which has finished and which is waiting for you. Briareo keeps them in one window:

- **See them all at once.** Up to four agents in sight, each in its own folder, and a list that says who is working, who has finished and who needs you.
- **It stops dangerous commands.** When an agent it watches wants to run something like `rm -rf ~` or `curl … | bash`, the agent waits and Briareo shows you the whole command until you press **Reject** or **Allow**.
- **Do something else meanwhile.** You get a notification when an agent that it watches needs you or has finished. On a Mac, click it to go to that agent; macOS asks you the first time whether Briareo can send them.
- **Any agent.** Briareo watches Claude Code, OpenCode, Codex, GitHub Copilot and Grok Build, which is the new name of Cursor's agent for the terminal. Any other opens too, always marked as **not watched**, because Briareo can't see or stop what it does.
- **Local models.** Claude Code, OpenCode and Codex can also work with a model that runs on your computer, in Ollama or LM Studio, and Briareo watches them in the same way.
- **Private.** Briareo has no server and no account, and what it keeps stays on your computer. The only thing it asks the internet for is a newer version of itself, and you can turn that off. Each agent still talks to its own maker, as always.

**It is a help, not a guarantee.** A command made to hide what it does can get past it. Read the [limits](#limits) before you trust it with something important.

## Install

You need macOS 13.3 or later, or Windows 11, and at least one coding agent, which Briareo doesn't install for you. These are the ones it watches:

| Agent | From version |
|---|---|
| [Claude Code](https://code.claude.com/docs) | 2.1.332 |
| [OpenCode](https://opencode.ai) | 2.6.7 |
| [Codex](https://learn.chatgpt.com/docs/codex/cli) | 0.180.0 |
| [GitHub Copilot CLI](https://docs.github.com/copilot/concepts/agents/about-copilot-cli) | 1.0.129 |
| [Grok Build](https://docs.grok.com/build/overview) | 2.0.31 |

Download Briareo from [Releases](https://github.com/marcosr-se/briareo/releases): `apple` for a Mac with an Apple chip (M1 or later), `intel` for the other Macs and `windows` for a PC. It isn't signed with a paid Apple account, nor signed on Windows, so the system warns you the first time.

**On a Mac**

1. Open the zip and move Briareo to your Applications folder.
2. Open it. macOS says that it can't check it. Close that message.
3. Go to **System Settings → Privacy & Security** and, near the end, press **Open Anyway**. macOS only asks once for each version.

**On Windows**

1. Extract the zip to a folder of yours where it can stay, such as `%LOCALAPPDATA%\Programs`.
2. Open `Briareo.exe` in it. Windows says that it protected your PC.
3. Press **More info** and then **Run anyway**. If your PC has Smart App Control on, Windows doesn't let you open it.

The downloads are built by GitHub from the code in this repository. If you have an account there, you can check yours with [GitHub's program](https://cli.github.com), signed in, and the name of your file, for example:

```sh
gh attestation verify Briareo-v1.5.0-apple.zip --repo marcosr-se/briareo
```

You can also [build it yourself](#build-it-yourself).

## First steps

1. Press **New agent** and choose the folder of a project.
2. Choose the agent. The list says which ones Briareo watches and, if one of them can use safe mode, lets you turn it off for that project.
3. Work with the agent in its terminal, as always. If it asks you to sign in or to trust the folder, answer there. Until you trust the folder, Claude Code can't be watched.
4. Open more agents in the same way. If another one is already at work in that project, Briareo offers an **isolated copy**, so that they don't overwrite each other's files.

## What you see

| Sign | What it means |
|---|---|
| `!` | A dangerous command waits for your answer in Briareo. The icon of the app turns orange |
| `?` | The agent asks for permission or has a question. Answer in its terminal |
| `✓` | It finished while you were not looking |
| **ready** | Codex, before your first message. It says nothing until then |
| **Not watched** | Briareo can't see or stop what this agent does |

- **The card of a dangerous command** shows all of it, with the dangerous part marked and invisible characters written with their code. If it doesn't fit, **Allow** waits until you have scrolled to its end. If it is too long to be shown whole, you can only reject it. If you allow it, safe mode stays on, so it may still be stopped.
- **Layout.** Drag the title of a panel onto another to swap them, or the space between them to change their size. With the keyboard, `⌘L` (`Ctrl+Shift+L` on Windows) and then `Tab` reach that space, and the arrows move it. **Reset layout** lets Briareo place them again, and **One** shows only the agent you are using. Briareo remembers how you left them, and an agent that you go back to returns to its place. Click the name of an agent, above its terminal, to change it.
- **Your own rules.** In **Settings**, under **Always ask me before**, write some words, such as `git push` or `notes.md`. When an agent that is watched uses all of them in that order in the same command, or in the path or address that it gives to a tool, it stops and you are asked, as with a dangerous command. It counts from the next command on, in every project. They only add questions, and what an agent writes inside a file does not count.
- **What was stopped.** In **Settings**, under **History**, **See what was stopped** lists the dangerous commands of the last 30 days, with why they stopped and what you answered. If one was harmless, you can note there that it was a false alarm: it stays on your computer and changes no rule.
- **Changes**, next to the name of a watched agent, shows what each of your messages has changed in its folder: the files, and the lines added and removed in each. It is only to read. The folder has to be in a git repository, but it makes no difference whether the agent commits. What you or another agent change in the same folder while it works is there too.
- **Local models.** **New agent** also opens Claude Code, OpenCode or Codex with a local model, and shows those you have in [Ollama](https://ollama.com) or [LM Studio](https://lmstudio.ai). Get one there that can use tools, give it a context of 64,000 or more in the settings of that program, and leave the program running. Briareo downloads none. A small model can be slow or fail often.
- **Names.** Claude Code and OpenCode give a title to each conversation, and the agent is called like that, with its folder next to it. The others have the name of their folder. To choose another one, for an agent or a terminal, double-click it in the list or click it at the top. It stays until you leave it empty.
- **Activity.** With only one agent in sight, a panel lists each tool call of the agent in front, if it is watched. Risky commands that don't stop have there a short explanation of why they are risky. Those of an agent that you are not looking at are marked with ⚠ in the list. With several in sight, the last one is said in the title of its panel: click it to see the activity.
- **−** takes an agent out of the way while it goes on working. Click it at the bottom left to bring it back, or **×** there to close it.
- **Links.** Click an address in a terminal and Briareo shows you where it really goes. It opens in your browser only if you say so, because an agent can write any address.
- **Files.** Drop them on a terminal and it writes where they are, as if you had typed it. Nothing is sent until you press Enter.
- **Closed agents** stay at the bottom left, under **Closed**, also the next time you open Briareo. Those that you close with **×** once they are minimized don't. Click one to go on with its conversation. Nothing is resumed until you ask.
- **Send to…** appears when you select text in a terminal, and takes it to another agent. You see all of it first. If Briareo doesn't watch that agent, or it is a Codex that isn't working, it leaves the text there and you press Enter. In programs that use the mouse, such as OpenCode, hold `⌥` to select (`Shift` on Windows).
- **New terminal** opens your own shell. Briareo neither checks nor records what you do there. If you type the name of an agent, such as `claude`, that terminal becomes the agent until it ends, and it is watched if it can be.
- **Usage.** For Claude Code, how much of your subscription is used in the 5-hour session and in the week, with a notification at 80% and at 95% that you can turn off in **Settings**. For OpenCode, the cost and the tokens of the conversation. Codex doesn't tell it.
- **Model and context.** In the list, which model each Claude Code agent uses and how much of its context is full. From 80% on it is in orange: soon it will have to sum up the conversation. The other agents don't tell it.
- **Effort.** Next to the name of a Claude Code agent, how hard its model thinks: low, medium, high… It changes as soon as you use `/effort`. The other agents don't tell it.
- **Quiet** turns off sounds, bouncing and notifications. Dangerous commands still turn the icon and the window orange, and still wait for your answer.
- **Sleep.** While a watched agent works, Briareo keeps the computer from sleeping by itself, only if it is plugged in. You can turn this off in **Settings**.

Closing the window doesn't stop the agents: they go on, and their warnings still reach you. On a Mac, the Dock icon brings the window back and `⌘Q` stops the agents and quits.

### Shortcuts

| | Mac | Windows |
|---|---|---|
| New agent | `⌘T` | `Ctrl+Shift+N` |
| New terminal | `⇧⌘T` | `Ctrl+Shift+T` |
| Go to an agent | `⌘1` to `⌘9` | `Ctrl+1` to `Ctrl+9` |
| Leave the terminal for the list of agents, and from there `Tab` | `⌘L` | `Ctrl+Shift+L` |
| Give the agent you are in the big place | `⌘↩` | `Ctrl+Shift+Enter` |
| Go to the dangerous command, then `Tab` to the answers. If there is none, go to the next agent that waits for you or has finished | `⌘J` | `Ctrl+Shift+J` |
| Quiet | `⌘D` | `Ctrl+Shift+D` |
| Text size | `⌘+`, `⌘−`, `⌘0` | `Ctrl` and `+`, `−`, `0` |
| Settings | `⌘,` | `Ctrl+,` |

In a terminal on Windows, `Ctrl+C` copies if something is selected and otherwise goes to the agent, and `Ctrl+V` pastes.

## Safe mode

On a Mac, Claude Code and Codex open in **safe mode**: the commands they run can only change files in the project, apart from temporary files and some downloads. It is the sandbox of each agent, which Briareo turns on without changing your settings. The window shows **Safe** or **Standard** next to the name. OpenCode, GitHub Copilot and Grok Build have no safe mode in Briareo, and on Windows there is none for any agent.

In safe mode some things fail: `git worktree add`, changing the configuration of git or, usually, using your SSH keys, as in `git push`. Do them in your own terminal, or turn safe mode off for that project. The change counts from the next agent that you open or resume there. [More about safe mode](docs/how-it-works.md#safe-mode).

## On Windows

- It is new, and has been tried much less than on a Mac.
- There is **no safe mode**. The sandbox of Claude Code doesn't work on Windows, and that of Codex has to be prepared first by an administrator. Briareo still stops the dangerous commands that it recognises, in PowerShell, `cmd` and Bash, but nothing else holds the rest.
- Windows lets any program press keys in the windows of others. Briareo stops the commands that do it in the usual ways, but a program made for it could answer a card in your place. On a Mac, the system asks you first.
- Agents inside WSL are not watched.
- Closing the window leaves Briareo by the clock, where its icon brings it back. To quit, right-click that icon.
- **New terminal** opens PowerShell.

## Limits

**Only watched agents are checked.** Briareo can neither see nor stop the commands of the others. In a terminal, an agent is only noticed when you type its name in zsh, bash or PowerShell: not by its full path, nor from an alias or a function of yours, a script or another shell.

**These commands stop a watched agent:**

- Deleting your home folder, one of its main folders, those of the system, or a folder that contains the project.
- Running what has just been downloaded or decoded, opening a reverse shell, or erasing a disk.
- Changing what runs by itself later: the startup files of your shell, `LaunchAgents`, git hooks, the settings of git that make it run other programs, and those of Claude Code, OpenCode, Codex, GitHub Copilot and Grok Build, also with their own commands, such as `claude mcp add`. Also who can enter your computer with SSH, and Briareo itself and what it stores.
- Reading passwords from your keychain, or starting another agent in a way that it does not ask before running commands.
- On Windows, also pressing keys in other windows, starting a program apart from the agent, changing where programs are looked for, and turning off its protections.

Other risky commands only get a warning, and so does a command that Briareo couldn't fully read. That warning is a line in the activity panel and, if you are not looking at that agent, a mark in the list or a text in the title of its panel. It doesn't stop the agent.

**The rules can miss things.** They read a command much as a shell would, without running anything, and catch the usual ways of writing each thing. But:

- A command made to hide what it does can get past them.
- They don't look inside the scripts and programs that a command runs, unless that same command wrote them, nor at what is run in a container or in another computer.
- They see only the most obvious in Python, JavaScript and other languages.
- They do not replace the permissions of the agent or a sandbox.

**OpenCode** does not ask whether you trust a folder: it loads the plugins of a project as soon as you open it, and a malicious one could get around Briareo. **Do not open with OpenCode a project that you do not trust.**

**Codex:**

- Briareo has been tried with the real program, but with a stand-in for its model, not yet with an account of OpenAI. If something fails with yours, [say it](https://github.com/marcosr-se/briareo/issues).
- What it types in a program that is already open doesn't go through Briareo, nor do its web searches. That is why opening `bash`, `python` or another interpreter with nothing to run stops it. A program of another kind that takes orders, such as a database client, is not noticed.
- What you have allowed for ever in its own rules (`~/.codex/rules`) runs out of its sandbox, but Briareo still checks it.
- The way in which Briareo approves its hooks is not documented by OpenAI. If a new version changes it, the agent is marked as not watched.

**GitHub Copilot:**

- Briareo has not been tried yet with an account of GitHub. If something fails with yours, [say it](https://github.com/marcosr-se/briareo/issues).
- Settings with `disableAllHooks`, yours or those of the project, would leave Briareo blind. If they are there when you open it, Briareo doesn't open it and says which file it is.
- If its hook takes more than ten minutes, Copilot goes on with its own permissions. Briareo answers before, but a computer that sleeps or is very slow could get there.
- With the sandbox of Copilot on, its hooks run inside it. If they can't reach Briareo, its tools don't run.
- It doesn't tell when you stop it with Esc, so it can go on as working in the list until your next message.

**Grok Build:**

- Briareo has not been tried yet with an account of it. If something fails with yours, [say it](https://github.com/marcosr-se/briareo/issues).
- The older programs, `cursor-agent` and Grok 1, open as not watched or ask you to update them.
- If your organisation only lets its own hooks run, or you share one process among sessions (`use_leader`), Briareo would be blind. It doesn't open it, and says which file it is.
- What you send to the cloud runs there, where Briareo can't see it.
- It only tells the beginning of what is very long (128 KB), so that does not run.
- You can turn off the hooks of Briareo inside Grok, in `/hooks`. From then on that session isn't watched, and Briareo may not notice.

**Safe mode only limits the commands that the agent runs.**

- In Claude Code it doesn't limit what they read, except for some places with credentials, nor Claude's own tools to edit files, MCP servers, the hooks of the project or what you type after `!`. Anthropic says that it isn't a security boundary: for code that you don't trust, use a container or a virtual machine.
- In Codex it is its own sandbox, without network. You can change it from inside with `/permissions`, and Briareo doesn't notice.

**Credentials.** The card shows them as they are, so that nothing in the command is hidden from you. The log hides the most recognisable ones, but it cannot catch them all.

**If you don't answer** within nine minutes, a dangerous command is never approved for you. In OpenCode, Codex, GitHub Copilot and Grok Build it does not run. In Claude Code, its own permission prompt takes over, after only one minute if the screen is locked or off so that it can reach your phone, or it does not run if it comes from a skill, because there is no prompt there.

## What it keeps

Briareo keeps its files in `~/.local/state/briareo`, or `%LOCALAPPDATA%\Briareo` on Windows, and only your user can read them:

- **A log of each agent**: its actions, the commands it ran, what you answered to the dangerous ones and its folder. Logs go after 30 days without changes, and the oldest ones before that if all of them take more than 50 MB. **Delete history**, in the settings, removes them all.
- **The list of closed agents**: folder, session id and name of the last 50 conversations. The name can be the title that the agent gave to it, and nothing else of what was said is kept.
- **What each message changed**: copies of the files that change in the folder of each open agent, so that **Changes** can show them. What git ignores in your project is not copied, nor any file of more than 5 MB. They go when you close the agent or Briareo. The first line of each message is shown there too, but it is never written on the disk.
- Your settings and the latest usage figures.
- The version before the one that you have, once you have updated.

It never reads your credentials.

## New versions

When it opens and once a day, Briareo asks GitHub which version is the last, and tells you at the bottom left if yours is older. GitHub gets the address of your connection, as in any visit to a page, and that it is Briareo who asks. You can turn it off in **Settings**: **Tell me about new versions**.

Nothing is downloaded until you press **Update**, and nothing changes until you press **Restart**. Then Briareo:

1. Checks that the download is the one that its author signed for that version and for your computer. The key that signs is not on GitHub, so getting into the account there is not enough to send you something else. It never installs an older version either.
2. Closes, puts the new one in its place and opens again. The conversations of your agents wait for you in the list.
3. If the new one doesn't open, puts back the one you had and tells you.

The version before stays in the folder where Briareo keeps its files. A program that already runs on your computer as you could change Briareo, as it could any other app of yours, and this doesn't prevent it.

**By hand**, from 1.0.0 or if Briareo can't change its own folder: quit it, move the old app to the Trash and install the new one in the same way. Don't copy it over the old one, or macOS may not open it. On Windows, quit it and put the new folder in place of the old one. What it keeps stays.

**To uninstall**, move the app to the Trash and delete `~/.local/state/briareo` and `~/.cache/briareo`. On Windows, delete its folder and `%LOCALAPPDATA%\Briareo`. The isolated copies stay in your projects until you remove them, because your work may be in them.

## Build it yourself

You need git and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/marcosr-se/briareo.git
cd briareo
uv run pyinstaller --noconfirm Briareo.spec
cp -R dist/Briareo.app /Applications/  # on Windows it is the folder dist\Briareo
```

To run it without building the app: `uv run briareo ~/project-a ~/project-b`. To run the tests: `uv run pytest`.

[How it works](docs/how-it-works.md) explains how each agent is watched, what each file of the code does, and the details of safe mode and the isolated copies.

## Security

To report a security problem, follow [SECURITY.md](SECURITY.md). Please don't open a public issue for it.

## License

[MIT](LICENSE). [xterm.js](https://xtermjs.org) is included under its own MIT license.

Briareo is an independent project. It is not affiliated with, endorsed or sponsored by Anthropic, OpenAI or the makers of OpenCode. The names of their products belong to their owners, and are only used to say what Briareo works with.

In Greek mythology, Briareus was a giant with a hundred arms and fifty heads.

---

Made by [`>mr_`](https://github.com/marcosr-se)
