// Send what you select in a terminal to another agent. You see all of it before it goes.
const sending = { from: null, text: "", to: null };

// Your own terminals are never on the list: there, a text could run by itself.
const targets = (from) => [...agents].filter(([id, { info }]) => id !== from && !info.terminal && info.state !== "exited");

function offerSelection(agent) {
  const { term, box, screen, info: { id } } = agent;
  const button = document.createElement("button");
  button.className = "send";
  button.textContent = "Send to…";
  button.hidden = true;
  button.onmousedown = (event) => event.preventDefault();  // the selection stays
  button.onclick = () => openSend(id);
  box.append(button);
  const draw = () => {
    const at = term.hasSelection() && targets(id).length ? term.getSelectionPosition() : null;
    const cells = term.element?.querySelector(".xterm-screen")?.getBoundingClientRect();
    button.hidden = !at || !cells?.width;
    if (button.hidden) return;
    const around = box.getBoundingClientRect();
    const [width, height] = [cells.width / term.cols, cells.height / term.rows];
    const left = cells.left - around.left + at.end.x * width + 8;
    const top = cells.top - around.top + (at.end.y - term.buffer.active.viewportY + 1) * height + 4;
    button.style.left = `${Math.max(8, Math.min(left, around.width - button.offsetWidth - 14))}px`;
    button.style.top = `${Math.max(8, Math.min(top, around.height - button.offsetHeight - 8))}px`;
  };
  term.onSelectionChange(draw);
  term.onScroll(draw);
  term.onResize(draw);
}

async function openSend(from) {
  const selected = agents.get(from)?.term.getSelection();
  if (!selected) return;
  let quoted;
  try { quoted = await ask("quote", from, selected); } catch (error) { console.error("quote", error); return; }
  if (!agents.has(from)) return;
  const list = targets(from);
  Object.assign(sending, { from, text: selected, to: list[0]?.[0] ?? null });
  $("send-text").textContent = quoted;
  $("send-note").value = "";
  renderSend();
  $("send-note").focus();
}

function closeSend() {
  const { from } = sending;
  sending.from = null;
  renderSend();
  agents.get(from)?.term.focus();
}

// Whether it can go now, and what is still up to you. Briareo checks it again when it goes.
function sendState(agent) {
  const { name, provider, watched, state } = agent.info;
  if (["dangerous command", "waiting for you"].includes(state)) return { problem: `${name} is waiting for your answer. Answer it first.` };
  if (!agent.term.modes.bracketedPasteMode) return { problem: `${name} is not ready to receive text.` };
  if (watched && agent.info.unsaid && state !== "working") return { verb: "Paste", note: `${provider} doesn't say everything that it asks you, so the text is left there for you to press Enter.` };
  if (watched && ["idle", "finished", "working", "stopped by an error"].includes(state)) return { verb: "Send" };
  return { verb: "Paste", note: `Briareo can't see what ${provider} is doing, so the text is left there for you to press Enter.` };
}

function renderSend() {
  const open = agents.has(sending.from);
  $("send").hidden = !open;
  blockWork();
  if (!open) { sending.from = null; return; }
  const list = targets(sending.from);
  if (!list.some(([id]) => id === sending.to)) sending.to = list[0]?.[0] ?? null;
  const labels = list.map(([id, { info }]) => `${id} ${info.name} ${info.provider}`).join("\n");
  if ($("send-to").dataset.labels !== labels) {  // so as not to take the focus from one of them
    $("send-to").dataset.labels = labels;
    $("send-to").replaceChildren(...list.map(([id, { info }]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.id = id;
      button.textContent = `${info.name} · ${info.provider}`;
      button.onclick = () => { sending.to = id; renderSend(); };
      return button;
    }));
  }
  for (const button of $("send-to").children) button.setAttribute("aria-pressed", button.dataset.id === sending.to);
  const { problem, verb, note } = sending.to ? sendState(agents.get(sending.to)) : { problem: "There is no agent to send it to." };
  $("send-problem").textContent = problem ?? note ?? "";
  $("send-go").textContent = verb ?? "Send";
  $("send-go").disabled = Boolean(problem);
}

$("send-form").onsubmit = async (event) => {
  event.preventDefault();
  const { from, text, to } = sending;
  if (!from || $("send-go").disabled) return;
  $("send-go").disabled = true;  // so that it does not go twice
  let problem = "Briareo could not send it.";
  try { problem = await ask("hand_over", from, to, text, $("send-note").value); } catch (error) { console.error("hand_over", error); }
  if (sending.from !== from) return;
  renderSend();
  if (problem) { $("send-problem").textContent = problem; return; }
  sending.from = null;
  renderSend();
  agents.get(from)?.term.clearSelection();
  if (inSight().includes(to)) agents.get(to).term.focus(); else show(to);
};
$("send-cancel").onclick = closeSend;
$("send").onkeydown = (event) => {
  event.stopPropagation();
  if (event.key === "Escape" && !event.isComposing) closeSend();
};
