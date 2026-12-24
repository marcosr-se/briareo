# Security

## Telling about a problem

Please don't open a public issue. Use [Report a vulnerability](https://github.com/marcosr-se/briareo/security/advisories/new), which only the author can read, and say:

- The version of Briareo and of the agent.
- The exact steps, with something harmless in place of the dangerous command, such as `touch /tmp/seen`.
- What happened and what you expected.

This is a personal project of one person, so an answer can take some days. Only the latest version gets fixes.

## What counts

- A command that the README says that stops the agent, and that runs without its card in a watched agent.
- A command approved without you pressing **Allow**, or a card that shows something other than what runs.
- Briareo saying that all is well about an agent that it no longer sees.
- Something of a project that runs only because you open its folder with Claude Code, Codex or a terminal.
- Briareo installing something that its author has not signed, or an older version than the one that you have.
- Another program, or another page, that uses the functions of the window.

What the README already gives as a [limit](README.md#limits) is not a flaw, but if you have an idea to improve it, open an issue.
