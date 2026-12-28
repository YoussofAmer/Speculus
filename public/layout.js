// Works out how to display a bill's plain text: which lines form a paragraph, a heading
// or a table. It only describes ranges of the text and never changes a character,
// because highlights are stored as positions in that text.

const WIDTH = 72; // Congress.gov wraps and centres its text to this many columns
const RULE = /^\s*[-_=]{20,}\s*$/;
const COLUMNS = /\S {3,}\S|\.{4,}/;
const SECTION = /^\s*[`']*SEC(TION|\.) +\w+\./;
const HEADING = /^\s*[`']*(TITLE|Subtitle|SUBTITLE|PART|Part|SUBPART|Subpart|CHAPTER|Chapter|SUBCHAPTER|Subchapter|DIVISION|Division) +\w+/;

const CLAUSE = /^\s*[`']*\(/; // (a), (1), ...

const indent = (s) => s.length - s.trimStart().length;

function isCentred(lines) {
  const first = lines[0];
  if (CLAUSE.test(first) || /^\s*[`']*Sec\. /.test(first)) return false; // the second is a contents list
  for (const line of lines) {
    const left = indent(line);
    if (Math.abs(left - (WIDTH - line.trimEnd().length)) > 4) return false;
  }
  if (HEADING.test(first)) return true;
  // Paragraphs start 4, 8, 12... columns in, so a short one can look centred by accident.
  const last = lines.at(-1);
  const left = indent(last);
  if (left < 5) return lines.length === 1 && left > 0 && left < 4;
  return lines.length > 1 || left % 4 !== 0 || !/([.;:,]|--|\band|\bor)$/.test(last.trimEnd());
}

/** Marks the lines that belong to a table and so need a monospaced font. */
function findTables(lines) {
  const hasColumns = (s) => COLUMNS.test(s.trim().replace(/^''\.\s+/, "")); // '' closes a quoted passage
  // Text far to the right is a column heading or signature, unless it is a deeply nested clause.
  const farRight = (s, i) => indent(s) >= 40 && s.trim() !== "" && !CLAUSE.test(s) && !s.endsWith(" ")
    && !lines[i - 1]?.endsWith(" ") && !isCentred([s]);
  const table = lines.map((s, i) => !RULE.test(s) && (hasColumns(s) || farRight(s, i)));
  let previous = -1;
  lines.forEach((s, i) => {
    if (!/^\s*-{20,}\s*$/.test(s)) return;
    table[i] = true;
    if (previous >= 0) {
      const between = lines.slice(previous + 1, i).filter((l) => l.trim());
      const withColumns = between.filter(hasColumns).length;
      if (withColumns >= between.length * 0.15 || (between.length <= 8 && !between.some((l) => l.endsWith(" ")))) {
        table.fill(true, previous, i);
      }
    }
    previous = i;
  });
  return table;
}

/**
 * Splits text into blocks that cover it completely and in order:
 * { start, end, kind: "para" | "centre" | "section" | "table" | "right" | "rule" | "gap",
 *   level, hang: "first" | "rest" | "", joins: [[start, end], ...] }
 * joins are line breaks after a hyphen, which must disappear instead of becoming a space.
 */
export function blocks(text) {
  const lines = text.split("\n");
  const starts = [];
  let position = 0;
  for (const line of lines) {
    starts.push(position);
    position += line.length + 1;
  }
  starts.push(text.length);
  const table = findTables(lines);
  const blank = (i) => !lines[i].trim();
  const wraps = (i) => / $/.test(lines[i]) || /[^-\s]-$/.test(lines[i]);

  const result = [];
  const add = (from, to, block) => result.push({ start: starts[from], end: starts[to], level: 0, hang: "", joins: [], ...block });
  for (let i = 0; i < lines.length;) {
    let j = i + 1;
    if (table[i]) {
      while (j < lines.length && table[j]) j++;
      // Lines pushed to the right without any columns are signatures, not tables.
      const columns = lines.slice(i, j).some((s) => COLUMNS.test(s.trim()) || RULE.test(s));
      add(i, j, { kind: columns ? "table" : "right" });
    } else if (blank(i)) {
      while (j < lines.length && blank(j) && !table[j]) j++;
      const before = result.at(-1);
      if (before && before.kind !== "table" && before.kind !== "right") before.end = starts[j]; // the page collapses it
      else add(i, j, { kind: "gap" });
    } else if (RULE.test(lines[i])) {
      add(i, j, { kind: "rule" });
    } else {
      while (j < lines.length && wraps(j - 1) && !blank(j) && !table[j] && !RULE.test(lines[j])) j++;
      const own = lines.slice(i, j);
      const block = { kind: isCentred(own) ? "centre" : SECTION.test(own[0]) ? "section" : "para", joins: [] };
      if (block.kind === "para") {
        const first = indent(own[0]);
        const rest = own.length > 1 ? indent(own[1]) : Math.max(0, first - 4);
        block.level = Math.min(8, Math.round(Math.min(first, rest) / 4));
        block.hang = first > rest ? "first" : first < rest ? "rest" : "";
      }
      for (let k = i; k < j - 1; k++) {
        if (/-$/.test(lines[k])) block.joins.push([starts[k + 1] - 1, starts[k + 1] + indent(lines[k + 1])]);
      }
      add(i, j, block);
    }
    i = j;
  }
  return result;
}
