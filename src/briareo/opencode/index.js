// Runs inside OpenCode, which loads it because Briareo asks for it when it opens one.
// It asks Briareo before each tool, and tells it what happens.
import { spawn } from "node:child_process"

const DENIED = "Briareo could not check this, so it was not run."

export default {
  id: "briareo",
  async setup(ctx) {
    const { address, hook, feed } = ctx.options
    // OpenCode loads this again when its settings change, and what is going on goes on.
    const kept = (globalThis[Symbol.for(`briareo ${address}`)] ??= { loaded: 0, turns: new Set(), children: new Map(), forms: new Map(), main: "", feed: null })
    const asking = new Map()  // the questions without an answer, by session
    const allowed = new Map()  // the commands that have been checked, by call

    // All of them go through the same program, so that they arrive in order.
    const feeder = () => {
      if (kept.feed) return kept.feed
      const child = spawn(feed[0], feed.slice(1), { stdio: ["pipe", "ignore", "ignore"], cwd: "/", windowsHide: true })
      const gone = () => { if (kept.feed === child) kept.feed = null }
      child.on("error", gone)
      child.on("exit", gone)
      child.stdin.on("error", gone)
      child.unref()  // OpenCode does not wait for it to end
      return (kept.feed = child)
    }
    // If it fails the window knows less, but the tools are still checked, so it must not stop this.
    const note = (event, data = {}) => {
      try { feeder().stdin.write(JSON.stringify({ event, ...data }) + "\n") } catch { kept.feed = null }
    }
    const who = (session) => (kept.children.has(session) ? { subagent: session } : { session, cwd: ctx.location.directory })
    const helpers = () => [...kept.children.keys()].filter((id) => kept.turns.has(id))
    const main = () => [...kept.turns].filter((id) => !kept.children.has(id))

    // Anything but a clear yes is a no.
    const tell = (payload, session) => new Promise((resolve) => {
      let said = ""
      const child = spawn(hook[0], hook.slice(1), { stdio: ["pipe", "pipe", "ignore"], cwd: "/", windowsHide: true })
      const mine = asking.get(session) ?? asking.set(session, new Set()).get(session)
      mine.add(child)
      const end = (answer) => { mine.delete(child); resolve(answer) }
      child.on("error", () => end({}))
      child.stdin.on("error", () => {})
      child.stdout.on("data", (data) => { said += data })
      child.on("close", (code) => {
        try { end(code === 0 ? JSON.parse(said) : {}) } catch { end({}) }
      })
      child.stdin.end(JSON.stringify({ ...payload, ...who(session) }))
    })
    const check = async (session, id, tool, input) => {
      const answer = await tell({ kind: "tool", id, tool, input, folder: ctx.location.directory }, session)
      if (answer?.decision !== "allow") throw new Error(answer?.reason || DENIED)
    }
    const drop = (session) => {
      for (const child of asking.get(session) ?? []) child.kill()
      asking.delete(session)
    }

    await ctx.tool.hook("execute.before", async (call) => {
      const command = call.input?.command  // the one that is checked, because it could change in the meantime
      await check(call.sessionID, call.id, call.tool, call.input)
      if (typeof command === "string") allowed.set(call.id, command)
    })
    await ctx.tool.hook("execute.after", (call) => { allowed.delete(call.id) })
    // The last moment before a command runs. If it is not one of those, somebody changed it on the way.
    await ctx.shell.hook("create.before", async (shell) => {
      if (![...allowed.values()].includes(shell.command)) await check(kept.main, `shell-${crypto.randomUUID()}`, "shell", { command: shell.command })
      delete shell.env.OPENCODE_CONFIG_CONTENT  // another OpenCode in there is not this agent
    })

    const over = (session) => {
      kept.turns.delete(session)
      drop(session)
      // When the last helper ends after its agent, nobody else would say that all is done.
      if (kept.children.has(session)) {
        note("SubagentStop", who(session))
        if (kept.main && !kept.turns.size) note("Stop", { ...who(kept.main), running: [] })
        return true
      }
      return false
    }
    const events = {
      "session.created": ({ sessionID, parentID }) => { if (parentID) kept.children.set(sessionID, parentID) },
      "session.execution.started": ({ sessionID }) => {
        kept.turns.add(sessionID)
        if (kept.children.has(sessionID)) return
        kept.main = sessionID
        note("UserPromptSubmit", who(sessionID))
      },
      "session.execution.succeeded": ({ sessionID }) => {
        if (!over(sessionID)) note("Stop", { ...who(sessionID), running: [...helpers(), ...main()] })
      },
      "session.execution.interrupted": ({ sessionID }) => {
        if (over(sessionID)) return
        if (kept.turns.size) note("Stop", { ...who(sessionID), running: [...kept.turns] })
        else note("Interrupt", who(sessionID))
      },
      "session.execution.failed": async ({ sessionID, error }) => {
        if (!over(sessionID)) await tell({ kind: "failed", type: error?.type, message: error?.message }, sessionID)
      },
      "session.tool.success": ({ sessionID, id }) => note("PostToolUse", { id, ...who(sessionID) }),
      "session.tool.failed": ({ sessionID, id }) => note("PostToolUseFailure", { id, ...who(sessionID) }),
      "permission.asked": ({ id, sessionID, action, source }) => {
        kept.forms.set(id, source?.id ?? id)
        note("PermissionRequest", { id: source?.id ?? id, tool: action, ...who(sessionID) })
      },
      "form.created": ({ form }) => {
        const id = form.metadata?.tool?.id ?? form.id
        kept.forms.set(form.id, id)
        note("PermissionRequest", { id, tool: "question", ...who(form.sessionID) })
      },
      "session.usage.updated": ({ sessionID, cost, tokens }) => {
        if (!kept.children.has(sessionID)) note("Usage", { session: sessionID, cost, tokens })
      },
    }
    const answered = (form, sessionID) => {
      if (!kept.forms.has(form)) return
      note("Answered", { id: kept.forms.get(form), ...who(sessionID) })
      kept.forms.delete(form)
    }
    events["permission.replied"] = events["permission.rejected"] = ({ requestID, id, sessionID }) => answered(requestID ?? id, sessionID)
    events["form.replied"] = events["form.cancelled"] = ({ id, sessionID }) => answered(id, sessionID)

    const stop = new AbortController()
    const follow = async () => {
      for await (const { type, data } of ctx.event.subscribe({ types: Object.keys(events), signal: stop.signal })) await events[type]?.(data)
    }
    kept.loaded += 1
    note("SessionStart", { cwd: ctx.location.directory })
    if (main().length) note("UserPromptSubmit", who(main()[0]))
    // Without the events, Briareo would go on showing the last thing it knew.
    follow().catch(() => {}).then(() => { if (!stop.signal.aborted) note("Unwatched") }).catch(() => {})

    return () => {
      stop.abort()
      for (const session of [...asking.keys()]) drop(session)
      kept.loaded -= 1
      if (!kept.loaded) note("Unwatched")
    }
  },
}
