// The addresses that are written in a terminal. An agent can write any, and one text over another address, so nothing
// opens until you have seen where it really goes and have said yes.
const ADDRESS = /https?:\/\/[^\s<>"'`{}|\\^]+/gi;
const MOST_ROWS = 30;  // that a single address can take
const LONGEST_ADDRESS = 4000;

// The addresses in a text and where each one starts, without the punctuation of the phrase they are in.
function addressesIn(text) {
  return [...text.matchAll(ADDRESS)].map((found) => {
    const all = found[0];
    const many = { "(": 0, ")": 0, "[": 0, "]": 0 };  // counted once, because a text can be made to have thousands
    for (const letter of all) if (letter in many) many[letter] += 1;
    let end = all.length;
    for (; ; end -= 1) {
      const last = all[end - 1];
      const opening = { ")": "(", "]": "[" }[last];
      if (!/[.,;:!?)\]*…]/.test(last) || (opening && many[opening] >= many[last])) break;  // or it has its pair inside
      if (last in many) many[last] -= 1;
    }
    return { address: all.slice(0, end), at: found.index };
  });
}

// Those that go through a row, which can start above it and end below.
function linksOf(term, row) {
  const buffer = term.buffer.active;
  let first = row - 1;
  while (row - 1 - first < MOST_ROWS && buffer.getLine(first)?.isWrapped) first -= 1;
  let text = "";
  const places = [];  // the cell of each letter
  for (let y = first; y <= first + 2 * MOST_ROWS; y += 1) {
    const line = buffer.getLine(y);
    if (!line || (y > first && !line.isWrapped)) break;
    for (let x = 0; x < line.length; x += 1) {
      const cell = line.getCell(x);
      if (!cell.getWidth()) continue;  // the other half of a wide one
      const letters = cell.getChars() || " ";
      text += letters;
      for (let at = 0; at < letters.length; at += 1) places.push({ x: x + 1, y: y + 1 });
    }
  }
  return addressesIn(text).map(({ address, at }) => ({ text: address, range: { start: places[at], end: places[at + address.length - 1] } }))
    .filter(({ range }) => range.start.y <= row && range.end.y >= row);
}

// Where it goes in fact, as the browser reads it: letters that pass for others are no longer hidden.
function realAddress(address) {
  let url;
  try { url = new URL(address); } catch { return null; }
  // What goes before an @ is only good to pass for another site.
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.href.length > LONGEST_ADDRESS) return null;
  return url;
}

let linkTo = null;
function askToOpen(term, event, address) {
  if (event.button || term.hasSelection()) return;  // you were selecting it
  const url = realAddress(address);
  linkTo = url?.href ?? null;
  $("link-title").textContent = url ? "Open this link?" : "This link can't be opened";
  if (url) {
    const start = `${url.protocol}//`;
    $("link-address").replaceChildren(start, Object.assign(document.createElement("b"), { textContent: url.host }), url.href.slice(start.length + url.host.length));
  } else $("link-address").textContent = address.slice(0, LONGEST_ADDRESS);
  $("link-note").textContent = url ? "It was written in a terminal, maybe by an agent. It opens in your browser."
    : "It is not an address of the web, it is too long or it hides where it goes.";
  $("link-go").hidden = !url;
  $("link").hidden = false;
  blockWork();
  $("link-address").scrollTop = 0;
  $("link-cancel").focus();  // so that no key that was for the agent opens it
}
function closeLink() {
  linkTo = null;
  $("link").hidden = true;
  blockWork();
  agents.get(active)?.term.focus();
}
function noticeLinks(term) {
  const activate = (event, address) => askToOpen(term, event, address);
  term.options.linkHandler = { activate };  // those whose text is not the address
  term.registerLinkProvider({ provideLinks: (row, give) => give(linksOf(term, row).map((link) => ({ ...link, activate }))) });
}
$("link-cancel").onclick = closeLink;
$("link-go").onclick = async () => {
  const address = linkTo;
  linkTo = null;  // so that it does not open twice
  let opened = false;
  try { opened = address && await ask("open_link", address); } catch (error) { console.error("open_link", error); }
  if (opened) { closeLink(); return; }
  $("link-note").textContent = "Briareo could not open it.";
  $("link-go").hidden = true;
};
$("link").onkeydown = (event) => {
  event.stopPropagation();
  if (event.key === "Escape") closeLink();
};
