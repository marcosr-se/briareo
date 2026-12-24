// Several agents in sight at once: a big one on the left and the rest stacked on its right.
// Briareo places them until you move one or change a size, and then it leaves them where they are.
const MOST = 4;
const BIG = 0.56;
const panels = { ids: [], all: true, yours: false, big: BIG, rows: [], heights: {} };  // the rows you chose, for each number of them

// Briareo keeps how you left them. It is only told when you change something, because an agent that
// opens or closes does not change what you chose.
function arranged() {
  const { all, yours, big, heights, ids } = panels;
  const order = yours ? ids : [];
  for (const [id, { info }] of agents) info.place = order.indexOf(id);
  call("arrange", { all, yours, big, rows: Object.values(heights) }, order);
}
function arrangeAs({ all, yours, big, rows }) {
  Object.assign(panels, { all, yours, big, rows: [], heights: Object.fromEntries(rows.map((those) => [those.length, those])) });
}

// The agents in sight, the big one first. A narrow window only has room for one.
function inSight() {
  if (!agents.has(active)) return [];
  const { clientWidth: width, clientHeight: height } = $("terminals");
  if (!panels.all || width < 640) return [active];
  const room = panels.ids.slice(0, Math.min(MOST, 1 + Math.max(1, Math.floor(height / 130))));
  if (!room.includes(active)) room[room.length - 1] = active;
  return room;
}

// You have chosen this agent, or it has just been opened.
function bring(id) {
  const { ids } = panels;
  const at = ids.indexOf(id);
  if (panels.yours) {
    const place = agents.get(id)?.info.place ?? -1;
    const next = place < 0 ? -1 : ids.findIndex((other) => { const its = agents.get(other)?.info.place ?? -1; return its < 0 || its > place; });
    if (at < 0) ids.splice(ids.length < MOST ? (next < 0 ? ids.length : next) : MOST - 1, ids.length < MOST ? 0 : 1, id);
  } else if (at > 0) {
    [ids[0], ids[at]] = [ids[at], ids[0]];
  } else if (at < 0) {
    ids.unshift(id);
    ids.length = Math.min(ids.length, MOST);
  }
}

// One less in sight. Another that was waiting for room takes its turn.
function takeAway(id) {
  for (const { box } of agents.values()) box.classList.remove("over");  // it could be the one being dragged
  panels.ids = panels.ids.filter((other) => other !== id);
  for (const [other, { minimized }] of agents) {
    if (panels.ids.length < MOST && other !== id && !minimized && !panels.ids.includes(other)) panels.ids.push(other);
  }
}

function place(fit = true) {
  const ids = inSight();
  const several = ids.length > 1;
  const stacked = ids.length - 1;
  if (panels.rows.length !== stacked) panels.rows = [...panels.heights[stacked] ?? Array(Math.max(0, stacked)).fill(1 / stacked)];
  $("terminals").classList.toggle("several", several);
  $("activity").hidden = several;
  if (!several) for (const { warned } of agents.values()) warned.hidden = true;  // it is all there
  const percent = (part) => `${part * 100}%`;
  for (const [id, { box }] of agents) {
    const at = ids.indexOf(id);
    box.classList.toggle("active", at >= 0);
    box.classList.toggle("front", several && id === active);
    if (at < 0) continue;
    const above = panels.rows.slice(0, at - 1).reduce((sum, row) => sum + row, 0);
    Object.assign(box.style, !several ? { left: "", top: "", width: "", height: "" }
      : at === 0 ? { left: "0", top: "0", width: `calc(${percent(panels.big)} - 4px)`, height: "100%" }
      : { left: `calc(${percent(panels.big)} + 4px)`, top: `calc(${percent(above)} + ${at > 1 ? 4 : 0}px)`,
          width: `calc(${percent(1 - panels.big)} - 4px)`,
          height: `calc(${percent(panels.rows[at - 1])} - ${(at > 1 ? 4 : 0) + (at < stacked ? 4 : 0)}px)` });
  }
  const dividers = [...document.querySelectorAll(".divider")];
  dividers.forEach((divider, at) => {
    divider.hidden = !several || at >= stacked;
    if (!divider.hidden) divider.setAttribute("aria-valuenow", Math.round(100 * (at ? panels.rows[at - 1] : panels.big)));
    if (at === 0) divider.style.left = `calc(${percent(panels.big)} - 4px)`;
    else {
      divider.style.left = `calc(${percent(panels.big)} + 4px)`;
      divider.style.top = `calc(${percent(panels.rows.slice(0, at).reduce((sum, row) => sum + row, 0))} - 4px)`;
    }
  });
  const choice = [...agents.values()].filter(({ minimized }) => !minimized).length > 1;
  $("view").hidden = !choice;
  $("one").setAttribute("aria-pressed", !panels.all);
  $("all").setAttribute("aria-pressed", panels.all);
  $("reset").hidden = !panels.yours || !several;
  if (fit) for (const id of ids) if (agents.get(id).term.element) agents.get(id).fit.fit();
  look();
}

function seeAll(all) {
  panels.all = all;
  place();
  arranged();
  agents.get(active)?.term.focus();
}

function resetPanels() {
  Object.assign(panels, { yours: false, big: BIG, rows: [], heights: {} });
  if (active) bring(active);
  place();
  arranged();
  agents.get(active)?.term.focus();
}

// Follow the pointer from where it goes down until it goes up, wherever it goes.
function follow(handle, down, move, up) {
  handle.onpointerdown = (event) => {
    if (event.button || event.target.closest("button")) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    down?.(event);
    handle.onpointermove = move;
    handle.onpointerup = handle.onpointercancel = (end) => {
      handle.onpointermove = handle.onpointerup = handle.onpointercancel = null;
      up(end);
    };
  };
}

// The sizes, as a fraction of the whole: that of the big one, or that of one of the others, taken from the next.
function resizePanel(at, size) {
  panels.yours = true;
  if (at === 0) { panels.big = Math.min(0.75, Math.max(0.25, size)); return; }
  const both = panels.rows[at - 1] + panels.rows[at];
  const least = Math.min(0.15, both / 2);
  panels.rows[at - 1] = Math.min(both - least, Math.max(least, size));
  panels.rows[at] = both - panels.rows[at - 1];
  panels.heights[panels.rows.length] = [...panels.rows];
}

// The terminals are only told at the end, so that the agents repaint once.
for (let at = 0; at < MOST - 1; at++) {
  const divider = document.createElement("div");
  divider.className = at ? "divider row" : "divider";
  divider.hidden = true;
  divider.tabIndex = 0;
  divider.setAttribute("role", "separator");
  divider.setAttribute("aria-orientation", at ? "horizontal" : "vertical");
  divider.setAttribute("aria-label", at ? "Height of the agent above" : "Width of the big agent");
  divider.onkeydown = ({ key }) => {
    const step = (at ? { ArrowUp: -0.05, ArrowDown: 0.05 } : { ArrowLeft: -0.05, ArrowRight: 0.05 })[key];
    if (!step) return;
    resizePanel(at, (at ? panels.rows[at - 1] : panels.big) + step);
    place();
    arranged();
  };
  $("terminals").append(divider);
  follow(divider, null, ({ clientX, clientY }) => {
    const { left, top, width, height } = $("terminals").getBoundingClientRect();
    if (at === 0) resizePanel(0, (clientX - left) / width);
    else resizePanel(at, (clientY - top) / height - panels.rows.slice(0, at - 1).reduce((sum, row) => sum + row, 0));
    place(false);
  }, () => { place(); arranged(); });
}

// The places. Dropping a panel on another one makes them change places.
// Two agents change their places, and then these are yours.
function exchange(id, other) {
  const { ids } = panels;
  if (id === other || !ids.includes(id) || !ids.includes(other)) return;
  const [here, there] = [ids.indexOf(id), ids.indexOf(other)];
  [ids[here], ids[there]] = [other, id];
  panels.yours = true;
  place();
  arranged();
}

function makeBig(id) { if (inSight().length > 1) exchange(id, inSight()[0]); }

function draggable(agent) {
  const { head, box, info: { id } } = agent;
  let from = null, over = null;
  const under = ({ clientX, clientY }) => inSight().find((other) => {
    const { left, top, right, bottom } = agents.get(other).box.getBoundingClientRect();
    return other !== id && clientX >= left && clientX <= right && clientY >= top && clientY <= bottom;
  }) ?? null;
  const mark = (other) => {
    if (other === over) return;
    agents.get(over)?.box.classList.remove("over");
    agents.get(other)?.box.classList.add("over");
    over = other;
  };
  follow(head, (event) => { from = [event.clientX, event.clientY]; }, (event) => {
    if (from && Math.hypot(event.clientX - from[0], event.clientY - from[1]) < 6) return;
    from = null;
    box.classList.add("moving");
    mark(under(event));
  }, ({ type }) => {
    const target = type === "pointerup" ? over : null;
    mark(null);
    box.classList.remove("moving");
    exchange(id, target);
    agent.term.focus();
  });
}
