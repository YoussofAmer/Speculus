// Converts between text selections, character offsets and <mark> elements.
import { blocks } from "./layout.js";

/** Selected offsets inside `root`, without surrounding whitespace, or null. */
export function selectionOffsets(root) {
  const selection = getSelection();
  if (!selection.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!root.contains(range.commonAncestorContainer)) return null;

  const before = document.createRange();
  before.setStart(root, 0);
  before.setEnd(range.startContainer, range.startOffset);
  const text = range.toString();
  const quote = text.trim();
  if (!quote) return null;
  const start = before.toString().length + text.indexOf(quote);
  return { start, end: start + quote.length, quote, rect: range.getBoundingClientRect() };
}

const drawn = new WeakMap(); // root -> what render() last put there

/**
 * Draws `text` into `root`. Where highlights overlap, the newest is on top.
 * Every character of the text stays in the page, in order, so offsets keep matching.
 */
export function render(root, text, annotations) {
  let page = drawn.get(root);
  if (page?.text !== text || root.firstChild !== page.nodes[0]) {
    page = { text, blocks: blocks(text), marked: new Set(), closed: new Set() };
    page.nodes = page.blocks.map((block, i) => {
      const node = document.createElement("div");
      node.className = [block.kind, block.hang && `hang-${block.hang}`, block.rank, block.head && "headed",
        block.contents && "contents", block.quoted && "quoted"].filter(Boolean).join(" ");
      if (block.label) node.dataset.label = block.label; // drawn by the style sheet, so it is not part of the text
      if ((block.rank || block.kind === "section") && !block.contents && !block.quoted) {
        node.setAttribute("role", "heading");
        node.setAttribute("aria-level", block.rank === "major" ? 2 : block.rank ? 3 : 4);
      }
      if (block.level) node.style.setProperty("--level", block.level);
      if (block.foldEnd) {
        const [from, to] = block.head ?? [block.start, block.end];
        const button = document.createElement("button"); // holds no text, so offsets keep matching
        button.type = "button";
        button.className = "fold";
        button.setAttribute("aria-expanded", "true");
        button.setAttribute("aria-label", block.kind === "section" || block.rank || block.head
          ? text.slice(from, to).trim().replace(/\s+/g, " ") : block.label);
        node.dataset.fold = i;
        node.append(button);
      }
      fill(node, text, block, []);
      return node;
    });
    root.replaceChildren(...page.nodes);
    drawn.set(root, page);
  }
  // Redraw only the blocks that have highlights now or had them before.
  const newestFirst = [...annotations].sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  const marked = new Set();
  if (newestFirst.length) {
    page.blocks.forEach((block, i) => {
      if (newestFirst.some((a) => a.start < block.end && a.end > block.start)) marked.add(i);
    });
  }
  for (const i of new Set([...page.marked, ...marked])) {
    const block = page.blocks[i];
    fill(page.nodes[i], text, block, newestFirst.filter((a) => a.start < block.end && a.end > block.start));
  }
  page.marked = marked;
}

function fill(node, text, block, newestFirst) {
  const inside = (n) => Math.max(block.start, Math.min(n, block.end));
  const edges = [...new Set([block.start, block.end, ...block.joins.flat(), ...(block.head ?? []),
    ...newestFirst.flatMap((a) => [inside(a.start), inside(a.end)])])].sort((a, b) => a - b);
  const all = [];
  const head = document.createElement("span");
  head.className = "head";
  const body = document.createElement("span"); // the part that closing the block hides
  body.className = "body";
  const hides = block.foldEnd && (block.head || (block.kind !== "section" && !block.rank));
  for (let i = 0; i < edges.length - 1; i++) {
    const [from, to] = [edges[i], edges[i + 1]];
    const slice = text.slice(from, to);
    const inHead = block.head && from >= block.head[0] && to <= block.head[1];
    const parent = inHead ? head : hides && from >= (block.head?.[1] ?? 0) ? body : null;
    if (parent && !all.includes(parent)) all.push(parent);
    const parts = parent ? { push: (part) => parent.append(part) } : all;
    if (block.joins.some(([start, end]) => from >= start && to <= end)) {
      const join = document.createElement("span");
      join.className = "join";
      join.textContent = slice;
      parts.push(join);
      continue;
    }
    const covering = newestFirst.filter((a) => a.start <= from && a.end >= to);
    if (!covering.length) {
      parts.push(document.createTextNode(slice));
      continue;
    }
    const mark = document.createElement("mark");
    mark.textContent = slice;
    if (covering[0].expert) mark.className = "expert";
    if (covering.some((a) => a.expert)) mark.tabIndex = 0; // the keyboard can open its window
    mark.dataset.ids = covering.map((a) => a.id).join(" ");
    parts.push(mark);
  }
  const button = node.querySelector(":scope > .fold");
  node.replaceChildren(...(button ? [button] : []), ...all);
}

/** Shows or hides blocks to match the closed headings. Hidden text stays in the page. */
function applyFolds(page) {
  let hiddenUntil = 0;
  page.nodes.forEach((node, i) => {
    const hidden = i < hiddenUntil;
    if (node.hidden !== hidden) node.hidden = hidden;
    const end = page.blocks[i].foldEnd;
    if (!end) return;
    const closed = page.closed.has(i);
    if (node.classList.contains("closed") !== closed) {
      node.classList.toggle("closed", closed);
      node.querySelector(":scope > .fold").setAttribute("aria-expanded", !closed);
    }
    if (closed) hiddenUntil = Math.max(hiddenUntil, end);
  });
}

/** Opens or closes the heading that contains `target`. Returns false if it is not in a heading. */
export function toggleFold(root, target) {
  const node = target.closest("[data-fold]");
  if (!node || target.closest(".body")) return false;
  const page = drawn.get(root);
  const i = Number(node.dataset.fold);
  if (!page.closed.delete(i)) page.closed.add(i);
  applyFolds(page);
  return true;
}

/** Closes or opens every heading, keeping the reader's place inside the scrolling `area`. */
export function foldAll(root, close, area) {
  const page = drawn.get(root);
  const top = area.getBoundingClientRect().top;
  let place = page.nodes.findIndex((n) => !n.hidden && n.getBoundingClientRect().bottom > top);
  page.closed = new Set(close ? page.blocks.flatMap((b, i) => b.foldEnd ? [i] : []) : []);
  applyFolds(page);
  while (place > 0 && page.nodes[place].hidden) place--;
  if (area.scrollTop > 0) page.nodes[place]?.scrollIntoView({ block: "start" });
}

/** The blocks on the page, as layout.js describes them. */
export const blocksOf = (root) => drawn.get(root)?.blocks ?? [];

export const hasFolds = (root) => !!drawn.get(root)?.blocks.some((b) => b.foldEnd);

/** Opens every closed heading that hides part of the highlight `id`. */
export function unfoldHighlight(root, id) {
  const page = drawn.get(root);
  if (!page) return;
  const wanted = [...marksFor(root, id)].map((m) => page.nodes.indexOf(m.closest("#" + root.id + " > div")));
  for (const i of page.closed) {
    if (wanted.some((n) => n >= i && n < page.blocks[i].foldEnd)) page.closed.delete(i);
  }
  applyFolds(page);
}

export const marksFor = (root, id) => root.querySelectorAll(`mark[data-ids~="${id}"]`);
