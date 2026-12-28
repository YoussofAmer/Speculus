// Converts between text selections, character offsets and <mark> elements.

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

/** Draws `text` into `root`. Where highlights overlap, the newest is on top. */
export function render(root, text, annotations) {
  const edges = [...new Set([0, text.length, ...annotations.flatMap((a) => [a.start, a.end])])]
    .sort((a, b) => a - b);
  const newestFirst = [...annotations].sort((a, b) => b.createdAt.localeCompare(a.createdAt));
  const parts = [];
  for (let i = 0; i < edges.length - 1; i++) {
    const [from, to] = [edges[i], edges[i + 1]];
    const covering = newestFirst.filter((a) => a.start <= from && a.end >= to);
    const slice = text.slice(from, to);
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
  root.replaceChildren(...parts);
}

export const marksFor = (root, id) => root.querySelectorAll(`mark[data-ids~="${id}"]`);
