// Works out how to display a bill's plain text: which lines form a paragraph, a heading
// or a table. It only describes ranges of the text and never changes a character,
// because highlights are stored as positions in that text.

const WIDTH = 72; // Congress.gov wraps and centres its text to this many columns
const RULE = /^\s*[-_=]{20,}\s*$/;
const COLUMNS = /\S {3,}\S|\.{4,}/;
const SECTION = /^\s*[`']*SEC(TION|\.) +\w+\./;
const HEADING = /^\s*[`']*(TITLE|Subtitle|SUBTITLE|PART|Part|SUBPART|Subpart|CHAPTER|Chapter|SUBCHAPTER|Subchapter|DIVISION|Division) +\w+/;

const CLAUSE = /^\s*[`']*\(/; // (a), (1), ...

// "(b) Findings.--Congress finds": a short heading that runs into its paragraph.
const RUN_IN = /^\s*[`']*(?:\(\w+\)\s*)+[A-Z](?:(?!\.--)[^;:]){1,200}?\.(?=--)/;
const CONTENTS_LINE = /^\s*Sec\. \w+\./;
const DEPTHS = ["division", "title", "subtitle", "chapter", "subchapter", "part", "subpart", "section"]; // outermost first
const RANKS = { division: "major", title: "major", subtitle: "minor", chapter: "minor", subchapter: "minor", part: "minor", subpart: "minor" };

// What a section is for, judged by the words in its official heading.
const PURPOSES = [
  [/\bSHORT TITLES?\b/, "What it is called"],
  [/\bTABLE OF CONTENTS\b/, "Contents"],
  [/\bFINDINGS?\b/, "Why Congress says it is needed"],
  [/\bPURPOSES?\b|\bSENSE OF (THE )?(CONGRESS|SENATE|HOUSE)\b|\bSTATEMENT OF POLICY\b/, "Goals and opinions"],
  [/\bDEFINITIONS?\b|\bDEFINED\b/, "What key terms mean"],
  [/\bAPPROPRIATIONS?\b|\bFUNDING\b/, "Funding"],
  [/\bPENALT(Y|IES)\b|\bENFORCEMENT\b/, "Enforcement"],
  [/\bREPORTS?\b|\bREPORTING\b|\bSTUDY\b|\bSTUDIES\b/, "Reports and studies"],
  [/\bRULES? OF CONSTRUCTION\b|\bPREEMPTION\b|\bSAVINGS (CLAUSE|PROVISION)\b|\b(RELATIONSHIP TO|EFFECT ON) OTHER LAWS?\b/, "How it fits with other laws"],
  [/\bSEVERABILITY\b/, "If a court strikes part of it down"],
  [/\bEFFECTIVE DATES?\b/, "When it takes effect"],
  [/\bSUNSET\b/, "When it ends"],
];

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
 * joins are characters to hide: line breaks after a hyphen, which must not become a space, and the
 * dashes after a run-in heading. Some blocks also have:
 *   head: [start, end] of a run-in heading; label: what the part is for, in plain words;
 *   rank: "major" | "minor" for titles and subtitles; contents: in the table of contents;
 *   quoted: a heading that the bill inserts into another law;
 *   foldEnd: closing this heading hides the blocks after it, up to but not including this index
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
      const block = { kind: SECTION.test(own[0]) ? "section" : isCentred(own) ? "centre" : "para", joins: [] };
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
  describe(text, result);
  addFolds(text, result);
  return result;
}

/** Adds head, label, rank, contents and quoted to the blocks. */
function describe(text, result) {
  const read = (block) => text.slice(block.start, block.end);
  const sections = [];
  let contents = []; // lines of the table of contents since the last section
  const endContents = () => {
    if (contents.length > 1) {
      let first = contents[0];
      while (result[first - 1]?.rank) first--; // "TITLE I" above the first line
      for (let i = first; i <= contents.at(-1); i++) result[i].contents = true;
    }
    contents = [];
  };
  result.forEach((block, i) => {
    const own = read(block);
    block.quoted = /^\s*[`']/.test(own);
    if (block.kind === "section" && !block.quoted) {
      endContents();
      sections.push(i);
    } else if (block.kind === "centre") {
      const word = HEADING.exec(own)?.[1].toLowerCase();
      if (word) Object.assign(block, { rank: RANKS[word], depth: DEPTHS.indexOf(word) });
    } else if (block.kind === "para") {
      if (CONTENTS_LINE.test(own)) contents.push(i);
      const head = RUN_IN.exec(own)?.[0];
      if (head) {
        const end = block.start + head.length;
        block.head = [block.start + head.search(/\S/), end];
        block.joins.push([end, end + 2]);
      }
    }
  });
  endContents();

  sections.forEach((i, n) => {
    const heading = read(result[i]).toUpperCase().replace(/\s+/g, " ");
    const labels = PURPOSES.filter(([pattern]) => pattern.test(heading)).map(([, label]) => label);
    const body = text.slice(result[i].end, Math.min(result[i].end + 600, result[sections[n + 1]]?.start ?? text.length));
    if (!labels.length && /\b(is|are)\s+(further\s+)?(amended|repealed)\b/.test(body)) labels.push("Changes to existing law");
    result[i].label = labels.join(" · ");
  });

  // Everything before the first section: who, when, why.
  const opening = result.slice(0, sections[0] ?? result.length).filter((b) => b.kind !== "gap" && b.kind !== "rule");
  const mark = (block, label) => { if (block) block.label ??= label; };
  mark(opening[0], "About this document");
  const name = opening.findIndex((b) => /^\s*(A BILL|AN ACT|((JOINT|CONCURRENT) )?RESOLUTION)\s*$/i.test(read(b)));
  if (name >= 0) mark(opening[name + 1], "Purpose in brief");
  mark(opening.find((b) => /^\s*Whereas\b/.test(read(b))), "Reasons given");
  mark(opening.find((b) => /^\s*Be it enacted\b/.test(read(b))), "The legal text starts here");
  mark(opening.find((b) => /^\s*(Be it )?Resolved\b/i.test(read(b))), "What it declares");
}

/** Works out what each heading contains, so that it can be closed. */
function addFolds(text, result) {
  const SECTION_DEPTH = DEPTHS.indexOf("section");
  const PARA_DEPTH = SECTION_DEPTH + 1; // paragraphs go deeper with their indent
  const open = [];
  const ends = (heading, block) => {
    if (block.contents) return false;
    if (block.fold) {
      if (block.depth < PARA_DEPTH) return block.depth <= heading.depth;
    } else if (block.rank || block.kind === "section") { // inserted into another law
      return heading.quoted && heading.depth >= PARA_DEPTH;
    }
    if (block.kind !== "para" || heading.depth < PARA_DEPTH) return false;
    if (heading.quoted !== block.quoted) return heading.quoted; // a quoted passage belongs to what introduces it
    return PARA_DEPTH + block.level <= heading.depth;
  };
  result.forEach((block, i) => {
    if (block.head) block.depth = PARA_DEPTH + block.level;
    else if (!block.rank && (block.kind === "section" || block.label)) block.depth = SECTION_DEPTH;
    block.fold = !block.contents && (block.head || (!block.quoted && block.depth !== undefined));
    while (open.length && ends(open.at(-1), block)) open.pop().foldEnd = i;
    if (block.fold) open.push(block);
  });
  for (const block of open) block.foldEnd = result.length;
  result.forEach((block, i) => { // a heading with nothing under it has nothing to close
    const own = block.head ? text.slice(block.head[1] + 2, block.end).trim() : block.kind !== "section" && !block.rank;
    if (block.fold && block.foldEnd === i + 1 && !own) delete block.foldEnd;
    delete block.fold;
  });
}
