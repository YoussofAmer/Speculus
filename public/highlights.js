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
    page = { text, blocks: blocks(text), marked: new Set() };
    page.nodes = page.blocks.map((block) => {
      const node = document.createElement("div");
      node.className = [block.kind, block.hang && `hang-${block.hang}`, block.rank, block.head && "headed",
        block.contents && "contents", block.quoted && "quoted"].filter(Boolean).join(" ");
      if (block.label) node.dataset.label = block.label; // drawn by the style sheet, so it is not part of the text
      if ((block.rank || block.kind === "section") && !block.contents && !block.quoted) {
        node.setAttribute("role", "heading");
        node.setAttribute("aria-level", block.rank === "major" ? 2 : block.rank ? 3 : 4);
      }
      if (block.level) node.style.setProperty("--level", block.level);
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
  for (let i = 0; i < edges.length - 1; i++) {
    const [from, to] = [edges[i], edges[i + 1]];
    const slice = text.slice(from, to);
    const inHead = block.head && from >= block.head[0] && to <= block.head[1];
    if (inHead && !all.includes(head)) all.push(head);
    const parts = inHead ? { push: (part) => head.append(part) } : all;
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
    mark.className = covering[0].color;
    mark.dataset.ids = covering.map((a) => a.id).join(" ");
    parts.push(mark);
  }
  node.replaceChildren(...all);
}

export const marksFor = (root, id) => root.querySelectorAll(`mark[data-ids~="${id}"]`);
