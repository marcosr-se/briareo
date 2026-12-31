"use strict";
const $ = (id) => document.getElementById(id);
const agents = new Map();  // id -> {info, button, box, term, fit, calls, told}
let active = null;
let shown = null;  // the warning on screen: {agent, id}
let connected = false;  // whether what the page shows is up to date
let page = null;  // the number Briareo gave to this load of the page

const WINDOWS = Number(document.documentElement.dataset.windows);  // its version, or 0 on a Mac
const CODE = "{{code}}";  // Briareo only answers to the page that has it
const ask = (name, ...args) => window.pywebview.api.call(CODE, name, args);
const pause = (time) => new Promise((resolve) => setTimeout(resolve, time));

const call = async (name, ...args) => {
  try { await ask(name, ...args); } catch (error) { console.error(name, error); }
};
// What goes to a terminal waits for the call before it, so keystrokes always arrive in order.
// Only that terminal waits: an answer to a warning must never be behind them.
const callInOrder = (agent, name, ...args) =>
  (agent.calls = agent.calls.then(() => call(name, agent.info.id, ...args)));

const THEME = {
  background: "#0B1311", foreground: "#D6E2DD", cursor: "#2BD46F", cursorAccent: "#0B1311",
  selectionBackground: "#2B4A3E", black: "#1E2F2A", brightBlack: "#7D918A", green: "#2BD46F", brightGreen: "#4BE087",
  yellow: "#FFB454", brightYellow: "#FFC67C", red: "#FF6B6B", brightRed: "#FF8F8F", blue: "#6CB6FF", brightBlue: "#9CCEFF",
  magenta: "#D2A8FF", brightMagenta: "#E2C5FF", cyan: "#56D4DD", brightCyan: "#8CE5EB", white: "#D6E2DD", brightWhite: "#FFFFFF",
};

function add(info) {
  const button = document.createElement("button");
  button.append(document.createElement("i"), document.createElement("b"), document.createElement("small"));
  button.className = "open";
  button.onclick = () => goTo(info.id);
  button.ondblclick = () => rename(info.id);
  const side = document.createElement("button");
  side.className = "side";
  const row = document.createElement("div");
  row.append(button, side);

  const box = document.createElement("div");
  box.className = "pane";
  // The activity on screen is that of one agent, so the last risky command of the others is said here and in the list.
  const warned = document.createElement("button");
  warned.className = "warned";
  warned.hidden = true;
  warned.onclick = () => { show(info.id); seeAll(false); };
  const lines = document.createElement("div");  // its activity
  lines.hidden = true;
  $("log").append(lines);
  const head = document.createElement("div");
  head.className = "head";
  const away = document.createElement("button");
  away.textContent = "−";
  away.title = "Minimize: it keeps working";
  away.onclick = () => putAway(info.id);
  head.append(document.createElement("i"), document.createElement("b"), document.createElement("span"), warned, away);
  const screen = document.createElement("div");
  screen.className = "screen";
  const [unwatched, notice] = ["unwatched", "notice"].map((kind) => {
    const strip = document.createElement("p");
    strip.className = `strip ${kind}`;
    strip.setAttribute("role", "status");
    strip.append(document.createElement("b"), " ", document.createElement("span"));
    return strip;
  });
  const again = document.createElement("button");
  again.onclick = () => call("reopen", info.id);
  notice.append(" ", again);
  box.append(head, unwatched, notice, screen);
  box.addEventListener("focusin", () => focusOn(info.id));
  $("terminals").append(box);
  const term = new Terminal({ theme: THEME, fontFamily: 'Menlo, "Cascadia Mono", Consolas, monospace', ...(WINDOWS && { windowsPty: { backend: "conpty", buildNumber: WINDOWS } }), fontSize: settings.font, lineHeight: 1.15, scrollback: 10000, macOptionIsMeta: false, macOptionClickForcesSelection: true, screenReaderMode: readsAloud });
  noticeLinks(term);
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);

  const agent = { info, button, side, row, box, screen, head, unwatched, notice, warned, lines, term, fit, calls: Promise.resolve() };
  agents.set(info.id, agent);
  minimize(agent, false);
  draggable(agent);
  offerSelection(agent);
  // While you type a name the new agent waits in the list, so as not to take the keys.
  if (!editing) show(info.id);
  term.open(screen);
  update(info);
  fit.fit();
  term.onData((data) => callInOrder(agent, "write", data));
  term.onBinary((data) => callInOrder(agent, "write", data));
  term.onResize(({ cols, rows }) => callInOrder(agent, "resize", cols, rows));
  term.attachCustomKeyEventHandler((event) => (WINDOWS ? keyOfWindows(term, event) : !event.metaKey));
  callInOrder(agent, "start", term.cols, term.rows);
  feed(agent);
  if (!editing) term.focus();
}

// The letter of a key. In an alphabet with others, the one of its place in the keyboard, which the
// keyboards on the screen and those of another computer may not say.
const letter = (event) => (/^[a-z]$/i.test(event.key) ? event.key : /^Key(.)$/.exec(event.code)?.[1] ?? "").toLowerCase();

// The shortcuts of Briareo on Windows. Ctrl alone belongs to the terminals, and with Alt it is
// how some keyboards write @ or |. It gives which one it is, or nothing.
function shortcut(event) {
  if (!WINDOWS) return event.metaKey ? { t: event.shiftKey ? "terminal" : "new", j: "danger", l: "list", d: event.shiftKey ? "" : "quiet", ",": "settings", enter: event.shiftKey ? "" : "big" }[event.key.toLowerCase()] ?? "other" : "";
  if (!event.ctrlKey || event.altKey || event.metaKey) return "";
  if (event.shiftKey && event.key === "Enter") return "big";
  if (event.shiftKey) return { t: "terminal", n: "new", j: "danger", l: "list", d: "quiet" }[letter(event)] ?? (event.key === "+" || event.key === "=" ? "other" : "");
  return event.key === "," ? "settings" : /^[-+=0-9]$/.test(event.key) ? "other" : "";
}

// Whether the terminal takes the key. Ctrl+C copies what is selected and, if nothing is, it is for the agent.
function keyOfWindows(term, event) {
  if (shortcut(event)) return false;
  if (!event.ctrlKey || event.altKey) return true;
  if (letter(event) === "v") return false;  // the page pastes it
  if (letter(event) !== "c" || !(event.shiftKey || term.hasSelection())) return true;
  if (event.type === "keydown") {
    event.preventDefault();
    if (term.hasSelection()) { document.execCommand("copy"); term.clearSelection(); }
  }
  return false;
}

// A program that draws a little all the time would keep the computer busy with each bit of it. So after a small piece
// its terminal rests a moment, longer if you don't see it, and what comes meanwhile arrives together.
const REST = 33;
const REST_OUT_OF_SIGHT = 250;
const SMALL = 20000;  // a longer piece means that there is more waiting, and it has a limit there
const inView = ({ box }) => !document.hidden && box.classList.contains("active");
const rest = (agent) => new Promise((resolve) => {
  agent.wake = resolve;  // it has come into sight
  setTimeout(resolve, inView(agent) ? REST : REST_OUT_OF_SIGHT);
});

// Each terminal asks for its output apart from the messages, and only asks for more when it has
// digested the last piece. That way nothing piles up here in front of a warning.
async function feed(agent) {
  const { id } = agent.info;
  while (agents.get(id) === agent) {
    try {
      const data = await ask("output", page, id);
      if (data === null) return;
      if (data) await new Promise((digested) => agent.term.write(Uint8Array.from(atob(data), (char) => char.charCodeAt(0)), digested));
      if (data && data.length < SMALL) await rest(agent);
    } catch (error) {
      console.error("output", error);
      await pause(1000);
    }
  }
}

// A minimized agent goes on working, out of the way. Only this page knows about it.
function minimize(agent, minimized) {
  const { info: { id }, side, row } = agent;
  agent.minimized = minimized;
  $(minimized ? "minimized" : "agents").append(row);
  side.textContent = minimized ? "×" : "−";
  side.onclick = () => {
    if (minimized) call("close", id, false); else putAway(id);  // it was already put aside, so it does not go to the closed ones
  };
  label(agent);
}

// The terminals are drawn in a way that a screen reader cannot read, unless they are told that there is one.
let readsAloud = false;
async function listenForReader() {
  try { readsAloud = await ask("screen_reader") === true; } catch (error) { console.error("screen_reader", error); }
  for (const { term } of agents.values()) if (term.options.screenReaderMode !== readsAloud) term.options.screenReaderMode = readsAloud;
}
window.addEventListener("focus", () => { if (connected) listenForReader(); });

// From here on little is left of the context of an agent, and soon it will have to sum up the conversation.
const FULL = 80;
function label({ info, button, side, minimized, term }) {
  const { id, name, provider, state, copy, terminal, project, model, context } = info;
  const known = typeof context === "number" && (!minimized || context >= FULL);
  const used = Object.assign(document.createElement("span"), { className: context >= FULL ? "context high" : "context", textContent: `${context}%` });
  const which = model ? model.replace(/ *\(.*/, "") : provider;  // the name of the model already says whose it is
  const parts = terminal && state === "open" ? [provider] : minimized ? [state, ...(known ? [used] : [])]
    : [which, state, ...(known ? [used] : []), ...(copy ? ["copy"] : []), ...(project ? [project] : [])];
  button.lastElementChild.replaceChildren(...parts.flatMap((part, at) => (at ? [" · ", part] : [part])));
  const about = model || typeof context === "number" ? `${[provider, ...(model ? [model] : []), ...(typeof context === "number" ? [`${context}% of its context used`] : [])].join(" · ")}\n` : "";
  button.title = agents.get(id)?.warned.hidden === false ? agents.get(id).warned.title : minimized ? `${about || `${provider}: `}${about ? "Click" : "click"} to bring it back` : state === "ready" ? `${provider} says nothing until your first message` : `${about}Double-click to rename`;
  side.title = minimized ? `Close ${terminal ? "terminal" : "agent"}` : "Minimize: it keeps working";
  term.textarea?.setAttribute("aria-label", `Terminal of ${name}`);
  side.setAttribute("aria-label", `${minimized ? "Close" : "Minimize"} ${name}`);
}

function putAway(id) {
  minimize(agents.get(id), true);
  takeAway(id);
  if (active === id) show(another()); else place();
}

const another = () => panels.ids.find((id) => agents.has(id)) ?? null;

function show(id) {
  if (agents.get(id)?.minimized) minimize(agents.get(id), false);
  if (id) bring(id);
  focusOn(id);
  place();
  const agent = agents.get(id);
  if (agent?.term.element) agent.term.focus();
}

// The one that gets your keys. The panels stay where they are.
function focusOn(id) {
  if (id && active === id) return;
  active = id;
  for (const [key, agent] of agents) {
    agent.box.classList.toggle("front", key === id && $("terminals").classList.contains("several"));
    agent.button.setAttribute("aria-current", key === id);
  }
  render();
}

// Tells Briareo which agents you have in sight, so that it does not call you about them.
// It does not wait behind other calls: saying late that you have left would lose a call.
let looking;
let looks = Promise.resolve();
function look() {
  const now = connected && document.hasFocus() && !document.hidden ? inSight() : [];
  if (now.join() === looking) return;
  looking = now.join();
  looks = looks.then(() => ask("look", now)).catch((error) => console.error("look", error));
}
for (const event of ["focus", "blur"]) window.addEventListener(event, look);
document.addEventListener("visibilitychange", () => {
  look();
  for (const agent of agents.values()) if (inView(agent)) agent.wake?.();
});

function update(info) {
  const agent = agents.get(info.id);
  if (!agent) return;
  const before = agent.info.state;
  agent.info = info;
  if (info.id === changing?.agent && info.state !== before && !$("changes").hidden) readChanges();
  const [, name] = agent.button.children;
  if (name.textContent !== info.name) name.textContent = name.title = info.name;
  label(agent);
  const current = { "dangerous command": "waiting", "waiting for you": "asking", "not watched": "unwatched", open: "terminal", ready: "idle", "stopped by an error": "failed" }[info.state] ?? info.state;
  for (const kind of ["starting", "working", "waiting", "asking", "idle", "finished", "unwatched", "terminal", "failed", "exited"]) {
    for (const part of [agent.button, agent.head]) part.classList.toggle(kind, kind === current);
  }
  drawPanel(agent);
  render();
}

// What the panel of an agent says over its terminal, whether it has your keys or not.
function drawPanel({ info: { name, project, provider, watched, state, notice: said, copy, mode, effort }, head, unwatched, notice }) {
  const [, title, who] = head.children;
  title.textContent = title.title = name;
  who.textContent = [provider, ...(project ? [project] : []), ...(mode ? [mode] : []), ...(effort ? [`${effort} effort`] : []), ...(copy ? ["copy"] : [])].join(" · ");
  unwatched.hidden = state !== "not watched";
  unwatched.children[0].textContent = "Not watched.";
  unwatched.children[1].textContent = watched
    ? `Briareo can't see this agent. If ${provider} is asking you to sign in or to trust this folder, answer in the terminal: Briareo can only watch after that.`
    : `Briareo can't see or stop what ${provider} runs.`;
  notice.hidden = !said;
  if (!said) return;
  const [heading, text, button] = notice.children;
  heading.textContent = said.title;
  text.textContent = said.text;
  button.textContent = said.button ?? "";
  button.hidden = !said.button;
}

function remove(id) {
  const agent = agents.get(id);
  if (!agent) return;
  agent.term.dispose();
  agent.box.remove();
  agent.row.remove();
  agent.lines.remove();
  agents.delete(id);
  if (changing?.agent === id) closeChanges();
  takeAway(id);
  if (editing === id) editing = null;
  if (active === id) show(another()); else place();
  render();
}

// Only agents that are watched and need nothing from you are good. Any other state is named.
const GOOD = ["working", "idle", "finished"];

function summary(warnings) {
  if (warnings) return `${warnings} warning${warnings > 1 ? "s" : ""}`;
  if (!connected) return "Connecting…";
  const those = [...agents.values()].filter(({ info }) => !info.terminal);
  const count = those.length;
  if (!count) return "No agents yet";
  const others = new Map();
  for (const { info } of those) {
    if (!GOOD.includes(info.state)) others.set(info.state, (others.get(info.state) ?? 0) + 1);
  }
  if (count === 1) return `1 agent, ${[...others.keys()][0] ?? "all good"}`;
  const unseen = others.get("not watched");
  if (unseen && others.size === 1) return `${count - unseen} watched, ${unseen} not watched`;
  const states = [...others].map(([state, count]) => `${count} ${state}`);
  return `${count} agents, ${states.join(", ") || "all good"}`;
}

function render() {
  const pending = [...agents.values()].flatMap(({ info }) => info.dangers.map((danger) => ({ ...danger, owner: info.id })));
  document.body.classList.toggle("danger", pending.length > 0);
  const count = agents.size;
  $("summary").textContent = summary(pending.length);
  $("empty").hidden = count > 0 || !connected;
  $("work").hidden = count === 0;
  const agent = agents.get(active);
  $("bar").hidden = !agent;
  $("away").hidden = Boolean(agent) || !count;
  renderPicker();
  renderSend();
  renderUsage();
  renderUpdate();
  if (agent) {
    const { name, folder, copy, terminal, mode, effort } = agent.info;
    $("safe").hidden = !mode;
    $("safe").classList.toggle("off", mode === "standard");
    $("safe").textContent = { safe: "Safe", standard: "Standard" }[mode] ?? "";
    $("safe").title = mode === "safe" ? "Its commands can only change files in this project" : "Its commands can change any of your files";
    $("effort").hidden = !effort;
    $("effort").textContent = effort ? `Effort: ${effort}` : "";
    $("changes-see").hidden = !agent.info.watched || ["not watched", "exited"].includes(agent.info.state);
    $("close").textContent = terminal ? "Close terminal" : "Close agent";
    if (!editing) $("name").value = name;
    $("folder").firstChild.textContent = $("folder").title = folder;
    $("folder").classList.toggle("tail", Boolean(copy));
    $("copy").hidden = !copy;
    $("copy").textContent = copy === "new" ? "New isolated copy of" : "Isolated copy";
    $("close").title = copy ? "The isolated copy and its branch are kept" : "";
  }

  // The one you may be reading stays until you go to another agent. Then the agent on screen goes
  // first, and then the oldest warning.
  const same = shownWith === active && shown && pending.find((danger) => danger.owner === shown.owner && danger.id === shown.id);
  const next = same || (pending.find((danger) => danger.owner === active) ?? pending[0]);
  shownWith = active;
  if (next) $("danger-title").textContent = `${next.agent} wants to run something dangerous`;
  const key = next ? `${next.owner}/${next.id}` : null;
  if (key === (shown && `${shown.owner}/${shown.id}`)) return;
  const instead = Boolean(shown);  // of another one, so a click could be meant for that one
  shown = next ?? null;
  $("danger").hidden = !next;
  if (next) renderDanger(next, instead); else focusQuestion();
  requestAnimationFrame(() => place());
}

// The lines of a command with their numbers.
function drawn(rows) {
  return rows.flatMap(({ line, blank, parts }) => {
    const number = Object.assign(document.createElement("i"), { textContent: blank ? "" : line });
    const text = document.createElement("span");
    if (blank) { text.className = "blank"; text.textContent = `${blank} blank lines`; }
    for (const [part, kind] of parts) {
      text.append(kind ? Object.assign(document.createElement("mark"), { className: kind, textContent: part }) : part);
    }
    return [number, text];
  });
}

// All that it is about to do, with what could go unnoticed in sight.
let shownWith;  // the agent that was in front when it was shown
const reading = { seen: false, ready: false, instead: false, cut: 0 };
let pausing;
function renderDanger({ rows, lines, folder, unsandboxed, safe, cut, why }, instead) {
  // A folder in Arabic or Hebrew must not change the order of the rest.
  const where = Object.assign(document.createElement("bdi"), { dir: "ltr", textContent: folder.length > 80 ? `${folder.slice(0, 25)}…${folder.slice(-54)}` : folder });
  $("danger-about").title = folder;
  $("danger-about").replaceChildren(where, ` · ${lines === 1 ? "1 line" : `${lines} lines`}`);
  if (unsandboxed) $("danger-about").append(" · ", Object.assign(document.createElement("b"), { textContent: "Asks to run outside the sandbox" }));
  $("danger-command").replaceChildren(...drawn(rows));
  $("danger-command").scrollTop = 0;
  $("danger-why").textContent = why;
  $("danger-safe").hidden = !safe;
  Object.assign(reading, { seen: false, ready: false, instead, cut });
  // A moment of pause, so a click meant for something else cannot approve it.
  clearTimeout(pausing);
  pausing = setTimeout(() => { reading.ready = true; checkRead(); }, 600);
  checkRead();
}
// It can only be allowed once its end has been in sight.
function checkRead() {
  const { clientHeight, scrollHeight, scrollTop } = $("danger-command");
  reading.seen ||= clientHeight > 0 && scrollTop + clientHeight >= scrollHeight - 4;
  $("allow").disabled = !(reading.seen && reading.ready) || reading.cut > 0;
  $("danger-hint").textContent = reading.cut ? "It is too long to show it whole, so it can only be rejected"
    : reading.seen ? "" : "Scroll to the end to allow it";
}
$("danger-command").onscroll = checkRead;
new ResizeObserver(checkRead).observe($("danger-command"));

function decide(allow) {
  if (!allow && reading.instead && !reading.ready) return;
  if (shown) call("decide", shown.owner, shown.id, allow);
  agents.get(active)?.term.focus();
}

// The name of the agent in front is a field. While it is being edited nothing else writes in it.
let editing = null;  // the agent whose name you are typing
$("name").onfocus = () => { editing ??= active; };
function stopEditing() {
  if (!editing) return;
  const agent = agents.get(editing);
  if (agent && $("name").value !== agent.info.name) call("rename", editing, $("name").value);
  editing = null;
  render();
}
// Going to another window for a moment does not end it, unless the field has lost its place.
$("name").onblur = () => { if (document.hasFocus()) stopEditing(); };
window.addEventListener("focus", () => setTimeout(() => { if (document.activeElement !== $("name")) stopEditing(); }));
$("name").onkeydown = (event) => {
  event.stopPropagation();  // no shortcuts here
  if (event.isComposing || !["Enter", "Escape"].includes(event.key)) return;
  event.preventDefault();
  if (event.key === "Escape") $("name").value = agents.get(editing)?.info.name ?? "";
  $("name").blur();
  agents.get(active)?.term.focus();
};

// The same in the list, over the name that you double-click.
function rename(id) {
  const { row, info: { name } } = agents.get(id);
  if (row.querySelector(".naming")) return;
  const field = Object.assign(document.createElement("input"), { className: "naming", value: name, maxLength: 80, spellcheck: false, autocomplete: "off" });
  field.setAttribute("aria-label", `New name of ${name}`);
  const shown = row.querySelector(".open > b");
  let over = false;
  const end = (keep) => {
    if (over) return;  // taking it away also takes the focus from it
    over = true;
    field.remove();
    shown.style.visibility = "";
    if (keep && field.value !== name) call("rename", id, field.value);
  };
  field.onblur = () => { if (document.hasFocus()) end(true); };
  field.onkeydown = (event) => {
    event.stopPropagation();  // no shortcuts here
    if (event.isComposing || !["Enter", "Escape"].includes(event.key)) return;
    event.preventDefault();
    end(event.key === "Enter");
    agents.get(active)?.term.focus();
  };
  // As high as the name, which can take two lines and goes on taking them, so that nothing moves in the list.
  field.style.height = `${shown.offsetHeight + 2}px`;
  shown.style.visibility = "hidden";
  row.append(field);
  field.focus();
  field.select();
}

// Each agent has its own activity, and the one on screen is that of the agent in front.
function log({ lines }) {
  const box = $("log");
  const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 30;
  for (const line of lines) {
    const agent = agents.get(line.id);
    if (!agent) continue;  // it is closed
    try { agent.lines.append(logRow(line)); warn(agent, line); } catch (error) { console.error("activity", error); }
    while (agent.lines.children.length > 500) agent.lines.firstChild.remove();
  }
  if (atEnd) box.scrollTop = box.scrollHeight;
}

function showActivity(several) {
  $("activity").hidden = several;
  for (const [id, agent] of agents) {
    const inFront = id === active;
    if (inFront && !several) say(agent, "");  // it is all there
    if (agent.lines.hidden !== inFront) continue;
    agent.lines.hidden = !inFront;
    if (inFront) $("log").scrollTop = $("log").scrollHeight;
  }
}

// A risky command that you may not have seen, or nothing.
function say(agent, why, detail) {
  if (!why && agent.warned.hidden) return;
  Object.assign(agent.warned, { hidden: !why, textContent: why, title: why && `${why}\n${detail}\nClick to see its activity` });
  agent.button.classList.toggle("risky", Boolean(why));
  label(agent);
}

// What has stopped the agent is not here: it had a card of its own.
function warn(agent, { detail, findings, old }) {
  const seen = agent.info.id === active && !$("activity").hidden;
  if (old || seen || !findings.length || findings.some(({ level }) => level === "critical")) return;
  say(agent, findings.map((finding) => finding.why).join(" "), detail);
}

function logRow({ ts, tool, detail, findings }) {
  const row = document.createElement("div");
  row.className = "row";
  const time = document.createElement("time");
  time.textContent = new Date(ts * 1000).toLocaleTimeString("en-GB");
  const what = document.createElement("span");
  what.textContent = tool === "Bash" || !tool ? detail : `${tool} ${detail}`;
  what.title = detail;
  row.append(time, what);
  for (const finding of findings) {
    const why = document.createElement("div");
    why.className = "why";
    why.textContent = finding.why;
    row.append(why);
  }
  return row;
}

let usage = {};
const short = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

// It is always that of the agent in front, and never that of another one.
function renderUsage() {
  const info = agents.get(active)?.info;
  const kind = info ? info.usage : "plan";
  const name = info?.provider ?? "Claude Code";
  $("usage").hidden = Boolean(info?.terminal) || !info && !usage.session && !usage.week;
  $("usage-title").textContent = kind === "conversation" ? `${name}, this conversation` : name;
  const spent = kind === "conversation" && info.spent;
  $("usage-spent").hidden = !spent;
  if (spent) {
    $("usage-cost").textContent = `$${spent.cost.toFixed(spent.cost > 0 && spent.cost < 1 ? 3 : 2)}`;
    $("usage-tokens").textContent = short.format(spent.tokens);
    $("usage-tokens").title = `${spent.cached.toLocaleString("en")} of them read from its cache`;
  }
  $("usage-empty").textContent = kind ? kind === "plan" ? `With a subscription, usage appears after ${name}'s first reply.` : `Usage appears after ${name}'s first reply.` : `${name} doesn't tell Briareo its usage.`;
  const now = Date.now() / 1000;
  for (const name of ["session", "week"]) {
    const box = $(`usage-${name}`);
    const window = usage[name];
    box.hidden = !window || kind !== "plan";
    if (!window) continue;
    // Past its reset time the figure is out of date: that window is over.
    const over = window.resets <= now;
    const used = over ? 0 : window.used;
    const [, percent, bar, note] = box.children;
    percent.textContent = `${Math.round(used)}%`;
    bar.value = used;
    box.classList.toggle("high", used >= 80);
    const date = new Date(window.resets * 1000);
    const time = date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    const today = date.toDateString() === new Date().toDateString();
    const day = date.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
    note.textContent = over ? "Has reset since the last reply" : today ? `Resets at ${time}` : `Resets ${day}, ${time}`;
  }
  $("usage-empty").hidden = Boolean(spent || (kind === "plan" && (usage.session || usage.week)));
}
setInterval(renderUsage, 30000);

// What is closed, now or in earlier runs. Each one is opened by the number Briareo gave it.
// They are folded into one line, until you open it.
let unfolded = false;
const FIRST = [$("empty-title").textContent, $("empty-text").textContent];
function renderOffers(offers) {
  [$("empty-title").textContent, $("empty-text").textContent] = offers.length
    ? ["Welcome back", "What you closed is at the bottom left, under Closed. Go on with it, or start something new."] : FIRST;
  if (!offers.length) unfolded = false;
  const title = $("offers-title");
  $("offers").hidden = !offers.length;
  title.textContent = `Closed (${offers.length})`;
  title.setAttribute("aria-expanded", unfolded);
  title.onclick = () => { unfolded = !unfolded; renderOffers(offers); };
  $("offers-list").hidden = $("dismiss").hidden = !unfolded;
  $("resume-all").hidden = !unfolded || offers.length < 2;
  $("resume-all").onclick = async () => { for (const { id } of offers) await resume(id); };
  // The last one you closed goes first.
  $("offers-list").replaceChildren(...offers.toReversed().map(({ id, name, provider, folder, copy, talk, available }) => {
    const row = document.createElement("li");
    const again = document.createElement("button");
    again.className = "again";
    const [title, what] = [document.createElement("b"), document.createElement("small")];
    title.textContent = name;
    what.textContent = available ? provider : `${copy ? "Copy" : "Folder"} not found`;
    again.title = `${talk ? "Go on with the conversation" : `Open ${provider} again: look for the conversation in it`}\n${copy ? "Isolated copy in " : ""}${folder}`;
    again.append(title, what);
    again.onclick = () => resume(id);
    const forget = document.createElement("button");
    forget.className = "forget";
    forget.textContent = "×";
    forget.title = "Remove from this list. The conversation is kept.";
    forget.setAttribute("aria-label", `Remove ${name} from this list`);
    forget.onclick = () => call("forget", id);
    row.classList.toggle("missing", !available);
    row.append(again, forget);
    return row;
  }));
}

// A folder to open. First you pick the agent and then, if another one is at work there, how.
// They are asked one at a time.
let unpicked = [];  // the folders that still have no agent
let picking = null;  // the one on screen
function renderChoices(choices) {
  const choice = choices.find(({ others }) => others);
  unpicked = choices.filter(({ others, provider }) => !others && !provider);
  picking = unpicked[0] ?? null;
  $("choice").hidden = !choice;
  renderPicker();
  if (!choice) return;
  const { id, folder, others, problem } = choice;
  $("choice-title").textContent = `${others.join(", ")} ${others.length > 1 ? "are" : "is"} already working in this project`;
  $("choice-folder").textContent = $("choice-folder").title = folder;
  $("choice-text").textContent = problem
    ? `There can't be an isolated copy: ${problem}. In the same folder, the agents can overwrite each other's changes.`
    : "An isolated copy has its own files and branch, so the agents don't overwrite each other. It starts from the last commit: uncommitted changes and ignored files, such as .env, are not in it.";
  $("choice-copy").hidden = Boolean(problem);
  for (const how of ["copy", "same", "cancel"]) $(`choice-${how}`).onclick = () => call("choose", id, how);
}

// The list is only made again for another folder, so as not to lose what you are typing.
let settings = { font: 13, warn_usage: true, awake: true, updates: true };  // until Briareo says what you chose
let picked = null;  // the folder that the list is for
function focusQuestion() {
  // Once the danger that was over it has gone, it gets them back.
  const first = { link: () => $("link-cancel"), picker: () => $("picker-list").firstChild, send: () => $("send-note"), options: () => $("options-done"), stopped: () => $("stopped-list").querySelector("[aria-selected=true]") ?? $("stopped-done"), changes: focusChanges };
  for (const [name, find] of Object.entries(first)) if (!$(name).hidden) { find()?.focus(); return; }
}
// What is asked over the terminals gets the keys, unless a dangerous command has hidden it.
function blockWork() {
  $("work").inert = !document.body.classList.contains("danger") && !($("picker").hidden && $("send").hidden && $("options").hidden && $("stopped").hidden && $("changes").hidden && $("link").hidden);
}
// You may come back from installing one.
window.addEventListener("focus", () => { if (picking && !picking.providers.length) call("look_again", picking.id); });
// Whether agents open safe in this project. It is kept as soon as you change it, also if you cancel.
function renderMode({ id, safe, providers }) {
  $("mode").hidden = !providers.some((one) => one.safe);
  $("mode").classList.toggle("off", !safe);
  const [title, note] = $("mode-text").children;
  title.textContent = safe ? "Safe mode" : "Safe mode is off for this folder";
  note.textContent = safe ? "Its commands can only change files in this project."
    : "A command can change any of your files. Briareo still stops the dangerous ones it knows.";
  $("set-safe").setAttribute("aria-checked", safe);
  $("set-safe").onclick = () => call("safe", id, !safe);
}
// Claude Code with a model that you have in this computer. They are looked for when you ask, and again whenever you want.
let searching = "";  // the folder that waits for them
let localAgent = "";  // the one that will use the model
function renderLocal({ id, local, providers }) {
  if (local === null || local === undefined) return;
  if (searching === id) searching = "";
  $("local-text").textContent = local.length
    ? "The model works in this computer and uses its memory. A small one can be slow, or fail often. Give it a context of 64,000 or more in the settings of Ollama or LM Studio, because with little it cannot answer."
    : "No model was found. Get Ollama (ollama.com) or LM Studio (lmstudio.ai), download a model in it that can use tools, leave it running with its server on, and look again.";
  // Only the agents that can, which are those that have come with a model.
  const agents = providers.filter(({ id: provider }) => local.some(({ agent }) => agent === provider));
  if (!agents.some(({ id: provider }) => provider === localAgent)) localAgent = agents[0]?.id ?? "";
  const chosen = $("local-agents").contains(document.activeElement);
  $("local-agents").hidden = agents.length < 2;
  $("local-agents").replaceChildren(...agents.map(({ id: provider, name }) => {
    const button = document.createElement("button");
    button.textContent = name;
    button.setAttribute("aria-pressed", provider === localAgent);
    button.onclick = () => { localAgent = provider; button.focus(); renderLocal({ id, local, providers }); };
    return button;
  }));
  if (chosen) $("local-agents").querySelector("[aria-pressed=true]")?.focus();
  const at = [...$("local-list").children].indexOf(document.activeElement);
  $("local-list").replaceChildren(...local.filter(({ agent }) => agent === localAgent).map(({ id: provider, model, note }) => {
    const button = document.createElement("button");
    const [name, about] = ["b", "small"].map((tag) => document.createElement(tag));
    name.textContent = model;
    about.textContent = note;
    button.append(name, about);
    button.onclick = () => call("pick", id, provider);
    return button;
  }));
  // The list is made again, so whoever was in it would be left without the keys.
  if (at >= 0) ($("local-list").children[at] ?? $("local-again")).focus();
}
async function lookLocal(id) {
  if (searching === id) return;
  searching = id;
  $("picker-form").hidden = true;
  $("local").hidden = false;
  $("local-text").textContent = "Looking for the models of Ollama and LM Studio…";
  await call("look_local", id);
  if (searching === id) searching = "";  // also if it could not
}
function renderPicker() {
  // One question at a time, and a dangerous command goes before them.
  const open = Boolean(picking) && $("choice").hidden;
  const visible = open && !document.body.classList.contains("danger");
  $("picker").hidden = !open;
  blockWork();
  if (!open) { picked = null; return; }
  $("picker-error").textContent = picking.error;
  renderMode(picking);
  renderLocal(picking);
  const { id, folder, providers, missing = [], noticed = true, can_be_local: canBeLocal = false } = picking;
  const list = `${id} ${providers.length}`;  // it is another one once you have installed an agent
  if (picked === list) return;
  picked = list;
  $("picker-title").textContent = missing.length ? "You need an agent first" : "Which agent?";
  $("missing").hidden = !missing.length;
  $("missing-list").replaceChildren(...missing.map(({ id: provider, name, about, install }) => {
    const box = document.createElement("div");
    const [title, note, code, copy, site] = ["b", "small", "code", "button", "button"].map((tag) => document.createElement(tag));
    title.textContent = name;
    note.textContent = `${about} Briareo sees its commands and can stop them.`;
    code.textContent = install;
    copy.textContent = "Copy";
    copy.setAttribute("aria-label", `Copy how to install ${name}`);
    copy.onclick = () => { call("copy_install", provider); copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 2000); };
    site.textContent = "Website";
    site.setAttribute("aria-label", `Website of ${name}`);
    site.onclick = () => call("website", provider);
    box.append(title, note, code, copy, site);
    return box;
  }));
  $("picker-folder").hidden = missing.length > 0;
  $("picker-folder").textContent = `It will work in ${folder}`;
  $("picker-form").hidden = true;
  $("picker-command").value = "";
  $("local").hidden = true;
  $("local-again").onclick = () => lookLocal(id);
  const row = (name, note, watched, onclick) => {
    const button = document.createElement("button");
    const parts = ["b", "small", "span"].map((tag) => document.createElement(tag));
    [name, note, watched ? "Watched" : "Not watched"].forEach((text, at) => { parts[at].textContent = text; });
    button.classList.toggle("watched", watched === true);
    button.append(...(watched === null ? parts.slice(0, 2) : parts));  // nothing to say of your own terminal
    button.onclick = onclick;
    return button;
  };
  $("picker-list").replaceChildren(
    ...providers.map(({ id: provider, name, watched, safe }) => row(name,
      watched ? `Briareo sees its commands and can stop them${safe ? "" : ". No safe mode"}` : "Briareo can't see or stop its commands",
      watched, () => call("pick", id, provider))),
    ...(canBeLocal ? [row("With a local model…", "It runs in this computer, with Ollama or LM Studio", true, () => lookLocal(id))] : []),
    row("Other command…", "Type the program to open", false, () => { $("local").hidden = true; $("picker-form").hidden = false; $("picker-command").focus(); }),
    row("Terminal", noticed ? "Your own shell. Agents that you open by name are noticed" : "Your own shell. Briareo doesn't notice the agents that you open in it", null, () => call("pick", id, "terminal")));
  $("picker-form").onsubmit = (event) => { event.preventDefault(); call("pick", id, "other", $("picker-command").value); };
  $("picker-cancel").onclick = () => call("choose", id, "cancel");
  if (visible && !editing) $("picker-list").firstChild.focus();
}
$("picker").onkeydown = (event) => {
  if (event.key === "Escape" && !event.isComposing) $("picker-cancel").click();
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  const rows = [...$("picker-list").children];
  const at = rows.indexOf(document.activeElement);
  if (step && at >= 0) { event.preventDefault(); rows[at + step]?.focus(); }
};

// Quiet is decided and remembered by Briareo. Here it is only shown and changed.
function renderQuiet(quiet) {
  $("quiet").setAttribute("aria-checked", quiet);
  $("quiet-note").hidden = !quiet;
  $("set-quiet").setAttribute("aria-checked", quiet);
}
const toggleQuiet = () => call("quiet", $("quiet").getAttribute("aria-checked") !== "true");

// The settings too. The size of the text is changed in the terminals that are open.
function renderSettings(chosen) {
  const resized = settings.font !== chosen.font;
  settings = chosen;
  $("font-size").textContent = settings.font;
  $("font-less").disabled = settings.font <= FONT[0];
  $("font-more").disabled = settings.font >= FONT[1];
  renderUpdate();
  for (const name of ["warn_usage", "awake", "updates"]) $(`set-${name}`).setAttribute("aria-checked", settings[name]);
  if (!resized) return;
  for (const { term } of agents.values()) term.options.fontSize = settings.font;
  place();
}
// A newer Briareo. Hiding it lasts until there is something else to say, or until Briareo opens again.
const newer = { said: {}, hidden: "" };
const howFar = ({ version, stage }) => `${version} ${stage}`;
function renderUpdate(said = newer.said) {
  newer.said = said;
  const { version, stage = "", text, percent } = said;
  $("update").hidden = !stage || newer.hidden === howFar(said) || (!settings.updates && (stage === "out" || stage === "by hand"));
  if ($("update").hidden) return;
  const [title, more, go] = {
    out: [`Briareo ${version} is out`, "", "Update"],
    "by hand": [`Briareo ${version} is out`, text, ""],
    loading: [`Getting ${version}…`, "", ""],
    ready: [`${version} is ready`, agents.size ? "Restarting stops all that is open here. Then you can go on with the conversations of your agents." : "Briareo will open again by itself.", "Restart"],
    installing: [`Installing ${version}…`, "Briareo will open again by itself.", ""],
    problem: ["The update did not work", text, "Try again"],
  }[stage];
  // Only what changes, or a screen reader would say it again with each step.
  if ($("update-title").textContent !== title) $("update-title").textContent = title;
  $("update-text").textContent = more;
  $("update-text").hidden = !more;
  $("update").classList.toggle("problem", stage === "problem");
  $("update-progress").hidden = stage !== "loading";
  $("update-progress").value = percent ?? 0;
  $("update-hide").hidden = stage === "installing";
  $("update-hide").setAttribute("aria-label", stage === "loading" ? "Cancel the download" : "Hide it until Briareo opens again");
  $("update-do").hidden = stage === "loading" || stage === "installing";
  $("update-go").hidden = !go;
  $("update-go").textContent = go;
}
$("update-go").onclick = () => call(newer.said.stage === "ready" ? "restart" : "update");
$("update-see").onclick = () => call("last_version");
$("update-hide").onclick = () => {
  if (newer.said.stage === "loading") { call("cancel_update"); return; }
  newer.hidden = howFar(newer.said);
  renderUpdate();
  agents.get(active)?.term.focus();
};
const FONT = [10, 24];
const sizeText = (size) => { if (size >= FONT[0] && size <= FONT[1]) call("set", "font", size); };
// It is asked again before deleting, because there is no way back.
function renderHistory(bytes, sure = false) {
  $("history").classList.toggle("sure", sure);
  $("history-ask").hidden = $("history-see").hidden = sure;
  $("history-sure").hidden = !sure;
  if (sure) { $("history-note").textContent = "Delete the logs of every agent? It can't be undone. Your conversations stay."; return; }
  const size = bytes < 1e6 ? `${Math.ceil(bytes / 1e3)} KB` : `${(bytes / 1e6).toFixed(1)} MB`;
  $("history-note").textContent = `What each agent did, on this {{Mac|PC}}. It goes after 30 days.${bytes ? ` Now ${size}.` : bytes === 0 ? " Now it is empty." : ""}`;
  $("history-ask").disabled = bytes === 0;
}
async function readHistory(name) {
  let bytes;
  try { bytes = await ask(name); } catch (error) { console.error(name, error); }
  renderHistory(bytes ?? undefined);
}
// Your own rules. They only add questions.
function renderYours({ yours }) {
  $("yours-list").replaceChildren(...yours.map((rule) => {
    const item = document.createElement("li");
    const away = Object.assign(document.createElement("button"), { type: "button", textContent: "×", title: "Remove" });
    away.setAttribute("aria-label", `Remove ${rule}`);
    away.onclick = () => { call("remove_rule", rule); $("yours-text").focus(); };
    item.append(Object.assign(document.createElement("code"), { textContent: rule }), away);
    return item;
  }));
}
$("yours-form").onsubmit = async (event) => {
  event.preventDefault();
  const problem = await ask("add_rule", $("yours-text").value);
  $("yours-problem").textContent = problem;
  if (!problem) $("yours-text").value = "";
};
$("yours-text").oninput = () => { $("yours-problem").textContent = ""; };

$("history-ask").onclick = () => { renderHistory(0, true); $("history-cancel").focus(); };
$("history-cancel").onclick = () => readHistory("history").then(() => $("history-ask").focus());
$("history-delete").onclick = () => readHistory("delete_history").then(() => $("options-done").focus());

// What was stopped and what you answered. A list on the left and the whole of one on the right.
let stops = [];
let chosen = null;
const ANSWERED = { allow: ["✓ Allowed", "✓ You allowed it", "yes"], deny: ["✕ Rejected", "✕ You rejected it", "no"],
  none: ["– No answer", "– You did not answer in time", ""], "": ["– Not known", "– What you answered is not known", ""] };
const when = (ts) => new Date(ts * 1000).toLocaleString("en", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
function renderStopped() {
  $("stopped-none").textContent = stops.length ? "" : "Nothing yet. The dangerous commands that wait for you will be here for 30 days.";
  $("stopped-both").hidden = !stops.length;
  if (!stops.some(({ id }) => id === chosen)) chosen = stops[0]?.id ?? null;
  $("stopped-list").replaceChildren(...stops.map(({ id, line, answer, ts, harmless }) => {
    const row = Object.assign(document.createElement("button"), { onclick: () => choose(id) });
    row.setAttribute("role", "option");
    row.setAttribute("aria-selected", id === chosen);
    row.tabIndex = id === chosen ? 0 : -1;
    const [short, , kind] = ANSWERED[answer];
    const about = document.createElement("small");
    about.append(Object.assign(document.createElement("b"), { className: kind, textContent: short }), ` · ${harmless ? "false alarm · " : ""}${when(ts)}`);
    row.append(Object.assign(document.createElement("code"), { textContent: line }), about);
    return row;
  }));
  const one = stops.find(({ id }) => id === chosen);
  if (!one) return;
  const [, long, kind] = ANSWERED[one.answer];
  Object.assign($("stopped-answer"), { textContent: long, className: kind });
  const where = Object.assign(document.createElement("bdi"), { dir: "ltr", textContent: one.folder });
  $("stopped-about").replaceChildren(one.agent, ...(one.folder ? [" · ", where] : []), ` · ${when(one.ts)}`);
  $("stopped-command").replaceChildren(...drawn(one.rows));
  $("stopped-why").textContent = one.why;
  $("stopped-waited").textContent = one.waited === null ? "" : one.waited < 90 ? `You answered in ${Math.max(1, Math.round(one.waited))} s.` : `You answered in ${Math.round(one.waited / 60)} min.`;
  $("stopped-harmless").textContent = one.harmless ? "It was not a false alarm" : "It was a false alarm";
}
function choose(id) {
  chosen = id;
  renderStopped();
  $("stopped-command").scrollTop = 0;
  $("stopped-list").querySelector("[aria-selected=true]")?.focus();
}
async function openStopped() {
  try { stops = await ask("stopped") ?? []; } catch (error) { console.error("stopped", error); return; }
  if ($("options").hidden) return;  // you have left in the meantime
  chosen = null;
  renderStopped();
  $("options").hidden = true;
  $("stopped").hidden = false;
  blockWork();
  ($("stopped-list").firstChild ?? $("stopped-done")).focus();
}
function closeStopped() {
  $("stopped").hidden = true;
  stops = [];
  blockWork();
}
$("history-see").onclick = openStopped;
$("stopped-done").onclick = () => { closeStopped(); openSettings(true); $("history-see").focus(); };
$("stopped").onkeydown = (event) => {
  if (event.key === "Escape") { $("stopped-done").click(); return; }
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (!step || !$("stopped-list").contains(document.activeElement)) return;
  event.preventDefault();
  const next = stops[stops.findIndex(({ id }) => id === chosen) + step];
  if (next) choose(next.id);
};
$("stopped-harmless").onclick = async () => {
  const one = stops.find(({ id }) => id === chosen);
  const harmless = !one.harmless;
  try { if (await ask("mark_harmless", one.id, harmless)) one.harmless = harmless; } catch (error) { console.error("mark_harmless", error); }
  if ($("stopped").hidden) return;
  renderStopped();
  // The list has been made again, so whoever was in it, or pressed with the mouse, would be left without the keys.
  if (document.activeElement !== $("stopped-harmless")) $("stopped-list").querySelector("[aria-selected=true]")?.focus();
};

// What each message has changed. On the left your messages, each with its files, and on the right the lines of one of them.
let changing = null;  // the agent, what is known of it, the message that is open, the file that is read and its lines
const made = (kind, className, textContent) => Object.assign(document.createElement(kind), { className, textContent });
const counted = ({ added, removed }) => [...(added ? [" ", made("span", "plus", `+${added}`)] : []), ...(removed ? [" ", made("span", "minus", `−${removed}`)] : [])];
const messageOf = () => changing.messages.find(({ id }) => id === changing.open);
function focusChanges() {
  const list = $("changes-list");
  return list.querySelector("[aria-current=true]") ?? list.querySelector("[aria-expanded=true]") ?? $("changes-done");
}
function renderChanges() {
  const { messages, problem, name, folder, more } = changing;
  $("changes-title").textContent = `What has changed in ${name}`;
  $("changes-folder").textContent = folder;
  $("changes-none").textContent = problem || (messages.length ? more ? "There are too many new files, so some are not here." : ""
    : "Nothing is known yet. It begins with your next message to this agent.");
  $("changes-both").hidden = !messages.length;
  $("changes-list").replaceChildren(...messages.flatMap((message) => {
    const { id, text, ts, over, count, files } = message;
    const open = id === changing.open;
    const row = Object.assign(document.createElement("button"), { className: "message", onclick: () => openMessage(open ? null : id) });
    row.setAttribute("aria-expanded", open);
    row.dataset.key = id;
    const about = made("small", "", id === "all" ? `since ${when(ts)}` : `${when(ts)}${over ? "" : " · working"}`);
    about.append(count ? ` · ${count} file${count > 1 ? "s" : ""}` : " · nothing changed", ...counted(message));
    row.append(made("b", "", id === "all" ? "Everything" : text || "Message"), about);
    if (!open) return [row];
    return [row, ...files.map((file, number) => {
      const one = Object.assign(document.createElement("button"), { className: "file", title: file.old ? `${file.old} → ${file.path}` : file.path, onclick: () => readFile(number) });
      one.setAttribute("aria-current", number === changing.file);
      one.dataset.key = `${id}/${number}`;
      const path = document.createElement("code");
      path.append(Object.assign(document.createElement("bdi"), { dir: "ltr", textContent: file.path }));
      const [added, removed] = file.lines ?? [0, 0];
      const lines = made("span", "count", "");
      lines.append(...counted({ added, removed }));
      one.append(path, ...(file.kind === "changed" ? [] : [made("small", "", file.kind)]), lines);
      return one;
    }), ...(count > files.length ? [made("p", "", `And ${count - files.length} more.`)] : [])];
  }));
}
function renderLines() {
  const { lines: said, file } = changing;
  const about = (text) => $("changes-one").replaceChildren(made("p", "", text));
  if (file === null) { about(messageOf()?.count === 0 ? "This message changed nothing." : "Choose a file to see what has changed in it."); return; }
  if (said === undefined) { about("Reading…"); return; }
  if (!said) { about("It can't be read any more. Close this and open it again."); return; }
  if (!said.lines.length) { about(said.binary ? "It is not text, or it is too large to show." : messageOf().files[file].old ? "It has only moved." : "It is empty, or only its permissions have changed."); return; }
  $("changes-one").replaceChildren(...said.lines.map(({ kind, text, before, after }) => {
    const row = made("div", kind, "");
    // With words too, because whoever does not see the colours has to know which is which.
    const mark = made("b", "", { added: "+", removed: "−" }[kind] ?? "");
    row.append(made("i", "", kind === "gap" ? "…" : after ?? before), mark, made("code", "", text));
    return row;
  }), ...(said.more ? [made("p", "", "There is more, but it is too long to show here.")] : []));
}
// The list is made again, so whoever was in it would be left without the keys.
function redrawChanges() {
  const inside = $("changes-list").contains(document.activeElement);
  const key = document.activeElement?.dataset.key;
  const at = $("changes-list").scrollTop;
  renderChanges();
  $("changes-list").scrollTop = at;
  if (inside) ([...$("changes-list").children].find((row) => row.dataset.key === key) ?? focusChanges()).focus();
}
async function readFile(number) {
  const { agent, open } = changing;
  const { key } = messageOf();
  changing.file = number;
  changing.lines = undefined;
  redrawChanges();
  renderLines();
  let said = null;
  try { said = await ask("changed_lines", agent, key, number); } catch (error) { console.error("changed_lines", error); }
  // You may have gone to another one in the meantime.
  if (changing?.agent !== agent || changing.open !== open || changing.file !== number || messageOf()?.key !== key) return;
  changing.lines = said;
  renderLines();
  $("changes-one").scrollTop = 0;
}
function openMessage(id) {
  Object.assign(changing, { open: id, file: null, lines: undefined });
  if (messageOf()?.files.length) { readFile(0); return; }
  redrawChanges();
  renderLines();
}
// Also when the agent begins or ends something with this open. What you were reading stays, unless it is another thing now.
async function readChanges() {
  const { agent } = changing;
  const turn = changing.turn = (changing.turn ?? 0) + 1;
  let said = null;
  try { said = await ask("changes", agent); } catch (error) { console.error("changes", error); }
  if (!said || changing?.agent !== agent || changing.turn !== turn) return false;
  const known = changing.messages;
  const old = known && messageOf();
  const path = old?.files[changing.file]?.path;
  Object.assign(changing, said);
  if (!known) return true;
  if (!known.length) { openLast(); return true; }
  if (!old) { redrawChanges(); return true; }
  const now = messageOf();
  if (now?.key === old.key) { redrawChanges(); return true; }
  const number = now ? now.files.findIndex((file) => file.path === path) : -1;
  if (number >= 0) { readFile(number); return true; }
  openMessage(now?.id ?? null);
  return true;
}
// The last message is what you have most probably come to see.
const openLast = () => openMessage((changing.messages[1] ?? changing.messages[0])?.id ?? null);
async function openChanges() {
  if (!active || changing) return;
  changing = { agent: active, messages: null, open: null, file: null, lines: undefined };
  const mine = changing;
  if (!await readChanges()) { if (changing === mine) changing = null; return; }
  $("changes").hidden = false;
  blockWork();
  openLast();
  focusChanges().focus();
}
function closeChanges() {
  if (!changing) return;
  changing = null;
  $("changes").hidden = true;
  $("changes-list").replaceChildren();
  $("changes-one").replaceChildren();
  blockWork();
}
$("changes-see").onclick = openChanges;
$("changes-done").onclick = () => { closeChanges(); $("changes-see").focus(); };
$("changes").onkeydown = (event) => {
  if (event.key === "Escape") { $("changes-done").click(); return; }
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  const rows = [...$("changes-list").querySelectorAll("button")];
  const at = rows.indexOf(document.activeElement);
  if (!step || at < 0) return;
  event.preventDefault();
  rows[at + step]?.focus();
};
function openSettings(open) {
  $("options").hidden = !open;
  if (open) { renderHistory(); readHistory("history"); }
  blockWork();
  if (open) $("options-done").focus(); else agents.get(active)?.term.focus();
}

const handlers = {
  settings: (message) => renderSettings(message.settings),
  quiet: (message) => renderQuiet(message.quiet),
  choices: (message) => renderChoices(message.choices),
  offers: (message) => renderOffers(message.offers),
  usage: (message) => { usage = message.usage; renderUsage(); },
  update: ({ update }) => renderUpdate(update),
  added: ({ agent }) => add(agent),
  agent: ({ agent }) => update(agent),
  removed: ({ id }) => remove(id),
  show: ({ id }) => { if (agents.has(id)) show(id); },
  activity: log,
  yours: renderYours,
};

// Draw everything from a snapshot, then keep it up to date with the messages that follow it.
async function listen() {
  for (;;) {
    try {
      const snapshot = await ask("snapshot");
      // Only this page knows how you had them.
      const before = { active, away: [...agents].filter(([, { minimized }]) => minimized).map(([id]) => id) };
      page = snapshot.page;
      for (const id of [...agents.keys()]) remove(id);
      handlers.settings(snapshot);
      renderYours(snapshot);
      renderUpdate(snapshot.update);
      arrangeAs(snapshot.layout);
      for (const agent of snapshot.agents) add(agent);
      for (const id of before.away) if (agents.has(id)) putAway(id);
      if (agents.has(before.active)) show(before.active);
      connected = true;
      listenForReader();
      looking = undefined;  // Briareo starts each snapshot without knowing
      look();
      render();
      handlers.usage(snapshot);
      handlers.offers(snapshot);
      handlers.choices(snapshot);
      handlers.quiet(snapshot);
      let messages;
      while ((messages = await ask("poll", page))) {
        for (const message of messages) {
          try { handlers[message.kind](message); } catch (error) { console.error(message.kind, error); }
        }
      }
    } catch (error) {
      console.error("listen", error);
    }
    connected = false;
    render();
    await pause(1000);
  }
}

// What you ask for is seen at once: the settings would cover it.
const leaveSettings = () => {
  closeChanges();
  if (!$("stopped").hidden) { closeStopped(); openSettings(false); }
  if (!$("options").hidden) openSettings(false);
};
const goTo = (id) => { leaveSettings(); show(id); };
// The next agent that waits for you: first those that ask, then those that an error stopped and then those that have finished.
// From one of them it goes on to the one after it, so that none is left without its turn.
const WAITS = ["waiting for you", "stopped by an error", "finished"];
function goToWaiting() {
  const listed = [...$("agents").children, ...$("minimized").children].map((row) => [...agents].find(([, one]) => one.row === row)).filter(Boolean);
  const those = WAITS.flatMap((state) => listed.filter(([, { info }]) => info.state === state).map(([id]) => id));
  if (those.length) goTo(those[(those.indexOf(active) + 1) % those.length]);
}
const resume = (id) => { leaveSettings(); return call("resume", id); };
const create = () => { leaveSettings(); return ask("choose_folder"); };
$("new").onclick = create;
$("first").onclick = create;
// The list of agents would cover the terminal too, and the terminal is the last thing you asked for.
const openTerminal = async () => {
  leaveSettings();
  for (const { id } of unpicked) await call("choose", id, "cancel");
  await call("terminal");
};
$("terminal").onclick = openTerminal;
$("first-terminal").onclick = openTerminal;
$("one").onclick = () => seeAll(false);
$("all").onclick = () => seeAll(true);
$("reset").onclick = () => resetPanels();
$("close").onclick = () => active && call("close", active);
$("quiet").onclick = toggleQuiet;
$("set-quiet").onclick = toggleQuiet;
$("settings").onclick = () => { closeStopped(); closeChanges(); openSettings(true); };
$("options-done").onclick = () => openSettings(false);
$("options").onkeydown = (event) => { if (event.key === "Escape") openSettings(false); };
$("font-less").onclick = () => sizeText(settings.font - 1);
$("font-more").onclick = () => sizeText(settings.font + 1);
for (const name of ["warn_usage", "awake", "updates"]) $(`set-${name}`).onclick = () => call("set", name, !settings[name]);
$("dismiss").onclick = () => call("dismiss");
$("reject").onclick = () => decide(false);
$("allow").onclick = () => decide(true);
// The second click of a double one would be for what has just taken the place of the first.
document.addEventListener("click", (event) => {
  if (event.detail > 1 && event.target.closest("#close, #reject, #allow, #minimized, #choice, #picker-list, #picker-cancel, #link-go")) event.stopPropagation();
}, true);
document.addEventListener("keydown", (event) => {
  const which = shortcut(event);
  if (!which) return;
  if (which === "terminal" || which === "new") { event.preventDefault(); if (which === "terminal") openTerminal(); else create(); }
  // Only to its text: from there, Tab goes to the answers, so no key approves anything by itself.
  if (which === "danger" && shown) { event.preventDefault(); $("danger-command").focus(); }
  if (which === "danger" && !shown) { event.preventDefault(); if (!event.repeat) goToWaiting(); }
  // The terminal keeps Tab for the agent, so this is the way out of it.
  if (which === "list") { event.preventDefault(); leaveSettings(); (agents.get(active)?.button ?? $("new")).focus(); }
  if (which === "big") { event.preventDefault(); if (!event.repeat) makeBig(active); }
  if (which === "quiet") { event.preventDefault(); if (!event.repeat) toggleQuiet(); }
  if (which === "settings") { event.preventDefault(); if (!shown) { closeChanges(); if ($("stopped").hidden) openSettings($("options").hidden); else leaveSettings(); } }
  const size = { "+": settings.font + 1, "=": settings.font + 1, "-": settings.font - 1, 0: 13 }[event.key];
  if (size) { event.preventDefault(); sizeText(size); }
  // As they are in the list, and also in the keyboards where the numbers need Shift.
  const number = Number(event.key) || Number(/^Digit(\d)$/.exec(event.code)?.[1]);
  const row = !size && [...$("agents").children, ...$("minimized").children][number - 1];
  const agent = row && [...agents].find(([, one]) => one.row === row)?.[0];
  if (agent) { event.preventDefault(); goTo(agent); }
});
new ResizeObserver(() => place()).observe($("terminals"));
// Files dropped on a terminal write where they are, as in any other. Nothing else that is dropped does
// anything: a file would be opened in place of the page.
let landing = null;
function land(box) {
  if (box === landing) return;
  landing?.classList.remove("over");
  box?.classList.add("over");
  landing = box;
}
for (const kind of ["dragenter", "dragover", "drop"]) window.addEventListener(kind, (event) => {
  event.preventDefault();
  event.stopPropagation();
  const files = event.dataTransfer?.types.includes("Files");
  const box = files && !$("work").inert ? event.target.closest?.(".pane") ?? null : null;
  land(kind === "drop" ? null : box);
  if (event.dataTransfer) event.dataTransfer.dropEffect = box ? "copy" : "none";
  if (kind === "drop" && files) dropOn([...agents.values()].find((agent) => agent.box === box), event.dataTransfer.files);
}, true);
window.addEventListener("dragleave", (event) => { if (!event.relatedTarget) land(null); }, true);
// Also asked for when they are for nobody, so that they do not go with the next ones.
async function dropOn(agent, files) {
  if (WINDOWS) window.chrome?.webview?.postMessageWithAdditionalObjects("FilesDropped", files);
  const text = await ask("dropped");
  if (!agent || !text || agents.get(agent.info.id) !== agent) return;
  show(agent.info.id);
  agent.term.paste(text);
}
window.addEventListener("pywebviewready", listen, { once: true });
