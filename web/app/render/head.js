// A title bar is ONE line (the owner, 2026-12-08: "compact and on one line"): a note too long for the room beside the
// title gives way a whole " · " part at a time from the right — never a cut word; its whole text on hover (title).

// Pure: a note's " · " parts, split outside brackets only — a part never loses its ")" (TUI note_parts).
export function noteParts(text) {
  const out = [];
  let depth = 0, start = 0;
  for (let i = 0; i < (text ?? "").length; i += 1) {
    const c = text[i];
    if (c === "(" || c === "[") depth += 1;
    else if ((c === ")" || c === "]") && depth) depth -= 1;
    else if (!depth && text.startsWith(" · ", i)) { out.push(text.slice(start, i)); start = i + 3; i += 2; }
  }
  if (text) out.push(text.slice(start));
  return out;
}

// Pure: how many parts (their widths, the separator's) fit in `room`, from the left.
export function notePartsKept(widths, sep, room) {
  let used = 0, n = 0;
  for (const w of widths) {
    const add = (n ? sep : 0) + w;
    if (used + add > room + 0.5) break;
    used += add;
    n += 1;
  }
  return n;
}

// Pure: the view chips' indices in the order they give way — farthest from the chosen one (`on`) first, the right one
// of two as far; the chosen never.
export function chipsGiveWay(n, on) {
  return [...Array(n).keys()].filter((i) => i !== on)
    .sort((a, b) => Math.abs(b - on) - Math.abs(a - on) || b - a);
}

const over = (h) => h.scrollWidth > h.clientWidth + 0.5;

// Title bar `h` on its one line, re-run whenever it changes (laid out, resized, maximized: render/index.js; a table's
// page chips or "+N COLS": render/table.js). What gives way, in order: the note's " · " parts from the right (TUI
// note_fit), the title's parts after its first (hover: the whole), the view chips farthest from the chosen one —
// a "+N" chip stands for them, a click on it opens the next hidden view.
export function fitHead(h) {
  const ctx = h?.querySelector(":scope > .ctx");
  if (!ctx) return;
  const name = h.firstElementChild;
  name.dataset.full ??= name.textContent;
  name.textContent = name.dataset.full;
  name.title = name.dataset.full;
  const chips = [...h.querySelectorAll(":scope > .picks:not(.pages) > span[data-pick]")];
  chips.forEach((c) => { c.hidden = false; });
  h.querySelector(":scope > .more-picks")?.remove();
  const parts = noteParts(ctx.title);
  ctx.textContent = parts.join(" · ");
  if (!over(h)) return;
  const probe = (t) => { ctx.textContent = t; return ctx.getBoundingClientRect().width; };
  const widths = parts.map(probe), sep = probe("A · B") - probe("AB");
  ctx.textContent = "";
  const r = h.getBoundingClientRect(), cs = getComputedStyle(h);
  const prev = ctx.previousElementSibling?.getBoundingClientRect().right ?? r.left;
  const room = r.right - (parseFloat(cs.paddingRight) || 0) - prev - (parseFloat(cs.columnGap) || 0);
  ctx.textContent = parts.slice(0, notePartsKept(widths, sep, room)).join(" · ");
  const tparts = noteParts(name.dataset.full);
  for (let n = tparts.length - 1; n >= 1 && over(h); n -= 1) name.textContent = tparts.slice(0, n).join(" · ");
  if (!over(h) || chips.length < 2) return;
  const more = document.createElement("span");
  more.className = "hid more-picks";
  more.title = "MORE VIEWS — CLICK: THE NEXT ONE";
  more.addEventListener("click", (e) => { e.stopPropagation(); chips.find((c) => c.hidden)?.click(); });
  chips.at(-1).parentElement.after(more);
  let gone = 0;
  for (const i of chipsGiveWay(chips.length, Math.max(0, chips.findIndex((c) => c.classList.contains("on"))))) {
    chips[i].hidden = true;
    more.textContent = `+${(gone += 1)}`;
    if (!over(h)) break;
  }
}
