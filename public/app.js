import * as store from "./store.js";
import { blocksOf, foldAll, hasFolds, marksFor, render, selectionOffsets, toggleFold, unfoldHighlight } from "./highlights.js";

const $ = (id) => document.getElementById(id);
const LAST_KEY = "congress-reader:last";
const TYPE_LABELS = {
  hr: "H.R.", s: "S.", hjres: "H.J.Res.", sjres: "S.J.Res.",
  hconres: "H.Con.Res.", sconres: "S.Con.Res.", hres: "H.Res.", sres: "S.Res.",
};

// How far a bill got: [tag, colour, what that means]. bill_status.py decides which one applies.
const STATUSES = {
  introduced: ["Introduced", "Grey", "Proposed, and usually sent to a committee. No chamber has passed it."],
  waiting: ["Awaiting a vote", "Tan", "Approved by a committee or placed on a calendar, but no chamber has passed it."],
  house: ["Passed House", "Light teal", "The House passed it. The Senate has not."],
  senate: ["Passed Senate", "Light teal", "The Senate passed it. The House has not."],
  both: ["Passed both chambers", "Dark teal", "The House and Senate both passed it. It is not a law yet; they may still have to agree on one text, or the President has to act."],
  law: ["Became law", "Dark green", "Signed by the President, or enacted without a signature or over a veto."],
  adopted: ["Adopted", "Light green", "A resolution that was agreed to. This kind does not go to the President or become law."],
  vetoed: ["Vetoed", "Orange", "The President rejected it, and Congress has not overridden the veto."],
  failed: ["Failed", "Black", "It was voted down."],
  expired: ["Expired", "Dashed outline", "Its Congress ended before it was finished. It would have to be introduced again."],
};

const state = { bills: [], categories: [], open: new Set(), nextOffset: 0, total: 0, loading: false, listError: "", search: null, searching: false, statuses: new Map(), sources: null, experts: true, doc: null, openKey: null, scope: "document", activeId: null };
let me = null; // the logged-in user; the page reloads when this changes
let listRequest = 0;
let searchRequest = 0;
let searchTimer;
let suggestTimer;
let docRequest = 0;

const label = (d) => `${TYPE_LABELS[d.type] ?? d.type} ${d.number}`;
const congressName = (c) => `Congress ${c} (${1787 + 2 * c}–${String(1788 + 2 * c).slice(2)})`;
const docKey = (d) => `${d.congress}/${d.type}/${d.number}`;
const showPane = (name) => {
  document.body.dataset.pane = name;
  for (const b of document.querySelectorAll("[data-show]")) b.setAttribute("aria-pressed", b.dataset.show === name);
};

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

async function getJson(url, options) {
  let response, data;
  try {
    response = await fetch(url, options);
    data = await response.json();
  } catch {
    throw new Error("The local server did not respond. Check that server.py is running.");
  }
  if (!response.ok) throw new Error(data.error ?? "Something went wrong.");
  return data;
}

// ---------- Left: document list ----------

async function loadBills({ reset = false } = {}) {
  const request = ++listRequest;
  if (reset) Object.assign(state, { bills: [], nextOffset: 0, total: 0 });
  state.loading = true;
  state.listError = "";
  renderBills();
  const params = new URLSearchParams({ congress: $("congress").value, type: $("type").value, offset: state.nextOffset });
  try {
    const data = await getJson(`/api/bills?${params}`);
    if (request !== listRequest) return;
    // The list is sorted by update time, so pages can overlap between requests.
    const seen = new Set(state.bills.map(docKey));
    state.bills.push(...data.bills.filter((b) => !seen.has(docKey(b))));
    state.nextOffset = data.nextOffset;
    state.total = data.total;
    state.categories = data.categories;
  } catch (error) {
    if (request !== listRequest) return;
    state.listError = error.message;
  }
  state.loading = false;
  renderBills();
}

const searchText = () => $("search").value.trim();

/** Searches every Congress, not only the chosen one. An empty box brings the categories back. */
function searchBills(delay = 0) {
  const request = ++searchRequest;
  clearTimeout(searchTimer);
  clearTimeout(suggestTimer);
  state.searching = searchText().length > 1;
  if (!state.searching) state.search = null; // otherwise the last matches stay until the new ones arrive
  renderBills();
  if (!state.searching) return showSuggestions([]);
  const q = $("search").value; // a space at the end means the last word is finished
  suggestTimer = setTimeout(async () => {
    let suggestions = [];
    try { ({ suggestions } = await getJson(`/api/suggest?${new URLSearchParams({ q })}`)); } catch {} // only a convenience
    if (request === searchRequest) showSuggestions(suggestions);
  }, Math.min(delay, 100));
  searchTimer = setTimeout(async () => {
    let search;
    try {
      search = await getJson(`/api/search?${new URLSearchParams({ q, type: $("type").value })}`);
    } catch (error) {
      search = { bills: [], error: error.message };
    }
    if (request !== searchRequest) return;
    state.search = search;
    state.searching = false;
    renderBills();
  }, delay);
}

function showSuggestions(suggestions) {
  $("suggestions").replaceChildren(...suggestions.map((text) => el("button", { type: "button", textContent: text, onclick: () => {
    $("search").value = `${text} `; // the space asks for likely next words
    $("search").focus();
    searchBills();
  } })));
  $("suggestions").hidden = !suggestions.length;
}

function renderBills() {
  if (searchText()) return renderSearch();
  const groups = new Map(); // main category -> subcategory -> bills
  for (const [main, sub] of state.categories) {
    const bills = state.bills.filter((b) => b.category[0] === main && b.category[1] === sub);
    if (!bills.length) continue;
    if (!groups.has(main)) groups.set(main, new Map());
    groups.get(main).set(sub, bills);
  }
  $("bills").replaceChildren(...[...groups].map(([main, subs]) =>
    section("main", main, [...subs.values()].flat().length,
      ...[...subs].map(([sub, bills]) => section("sub", sub, bills.length, billList(bills))))));
  markOpenBill();
  $("list-status").textContent = state.loading ? "Loading documents…"
    : state.listError ? state.listError
    : !state.bills.length ? "No documents found."
    : `${state.bills.length.toLocaleString()} shown of ${state.total.toLocaleString()}. Load more to fill the categories.`;
  $("more").textContent = state.listError ? "Try again" : "Load more";
  $("more").hidden = state.loading || (!state.listError && state.nextOffset >= state.total);
}

function renderSearch() {
  const { search } = state;
  const bills = search?.bills ?? [];
  $("bills").replaceChildren(...(bills.length ? [billList(bills, true)] : []));
  markOpenBill();
  $("list-status").textContent = state.searching ? "Searching every Congress since 1993…"
    : !search ? "Keep typing to search every Congress since 1993."
    : search.error ? search.error
    : !bills.length ? "No bills with that name since 1993. Try fewer words."
    : search.more ? `The ${bills.length} closest matches. Add words to narrow the search.`
    : `${bills.length} ${bills.length === 1 ? "match" : "matches"} from every Congress since 1993.`;
  $("more").textContent = "Try again";
  $("more").hidden = state.searching || !search?.error;
}

/** A collapsible heading. It starts closed and stays as you left it between renders. */
function section(level, name, count, ...children) {
  const heading = el(level === "main" ? "h3" : "h4", { textContent: name });
  const summary = el("summary", {}, heading, el("span", { className: "count", textContent: count }));
  const details = el("details", { className: level, open: state.open.has(name) }, summary, ...children);
  summary.addEventListener("click", () => { // runs before the section opens or closes
    state.open[details.open ? "delete" : "add"](name);
  });
  return details;
}

function billList(bills, showCongress = false) {
  const list = el("ul", {}, ...bills.map((bill) => {
    const button = el("button", { type: "button" },
      el("span", { className: "bill-label", textContent: label(bill) + (showCongress ? ` · ${congressName(bill.congress)}` : "") }),
      statusTag(bill),
      el("span", { className: "bill-title", textContent: bill.title }),
      el("span", { className: "bill-action", textContent: [bill.action.actionDate, bill.action.text].filter(Boolean).join(" · ") }));
    button.dataset.key = docKey(bill);
    button.addEventListener("click", () => openDocument(bill));
    return el("li", {}, button);
  }));
  for (const tag of list.querySelectorAll(".pending")) tagObserver.observe(tag);
  return list;
}

/** The list knows most statuses from the wording of the latest action. The rest are looked up once they are in view. */
function statusTag(bill) {
  const tag = el("span");
  tag.dataset.status = docKey(bill);
  drawTag(tag, state.statuses.get(docKey(bill)) ?? bill.status);
  return tag;
}

function drawTag(tag, status) {
  const [name, , meaning] = STATUSES[status?.name] ?? ["Checking status…", "", ""];
  tag.className = `tag ${status?.name ?? "pending"}`;
  tag.textContent = name;
  tag.title = meaning;
}

const lookups = new Map(); // key -> promise, so that a bill is only looked up once
let lookupsRunning = 0;
const lookupsWaiting = [];

function lookUpStatus(key) {
  if (!lookups.has(key)) {
    lookups.set(key, (async () => {
      if (lookupsRunning >= 6) await new Promise((next) => lookupsWaiting.push(next));
      lookupsRunning++;
      try {
        const status = await getJson(`/api/status/${key}`);
        state.statuses.set(key, status);
        for (const tag of document.querySelectorAll(`[data-status="${key}"]`)) drawTag(tag, status);
        return status;
      } catch {
        lookups.delete(key); // try again when it is next shown
        for (const tag of document.querySelectorAll(`.pending[data-status="${key}"]`)) tag.textContent = "Status unavailable";
        return null;
      } finally {
        lookupsRunning--;
        lookupsWaiting.shift()?.();
      }
    })());
  }
  return lookups.get(key);
}

const tagObserver = new IntersectionObserver((entries) => {
  for (const { isIntersecting, target } of entries) {
    if (!isIntersecting) continue;
    tagObserver.unobserve(target);
    lookUpStatus(target.dataset.status);
  }
});

/** The open document's status, its colour and the action that decided it. */
async function showStage(request) {
  const status = await lookUpStatus(docKey(state.doc));
  if (request !== docRequest || !status) return;
  const [, color, meaning] = STATUSES[status.name];
  const tag = el("span");
  drawTag(tag, status);
  const reached = status.reached && status.reached !== "introduced" ? ` It got as far as “${STATUSES[status.reached][0]}”.` : "";
  const because = [status.date, status.text].filter(Boolean).join(": ");
  $("doc-stage").replaceChildren(tag, `${color}: ${meaning}${reached} `,
    el("span", { className: "detail", textContent: because && `(${because.length > 180 ? because.slice(0, 180) + "…" : because})` }));
  $("doc-stage").hidden = false;
}

function markOpenBill() {
  for (const b of $("bills").querySelectorAll("button")) b.setAttribute("aria-current", b.dataset.key === state.openKey);
}

// ---------- Middle: reader ----------

async function openDocument(bill, version, focusId) {
  const request = ++docRequest;
  state.doc = null;
  state.sources = null;
  hideExpert();
  $("studies").hidden = $("experts").hidden = $("doc-stage").hidden = true;
  state.openKey = docKey(bill);
  state.activeId = focusId ?? null;
  markOpenBill();
  showPane("reader");
  $("toolbar").hidden = true;
  $("doc-header").hidden = true;
  $("doc-text").replaceChildren();
  $("doc-status").textContent = `Loading ${label(bill)}…`;
  renderAnnotations();
  try {
    const query = version ? `?${new URLSearchParams({ version })}` : "";
    const doc = await getJson(`/api/document/${docKey(bill)}${query}`);
    if (request !== docRequest) return;
    state.doc = doc;
    try { localStorage.setItem(LAST_KEY, JSON.stringify({ congress: doc.congress, type: doc.type, number: doc.number, version: doc.version })); } catch {}
    showDocument();
    if (focusId) revealHighlight(focusId);
    showStage(request);
    loadPublicNotes(request);
    loadSources(request);
  } catch (error) {
    if (request !== docRequest) return;
    $("doc-status").replaceChildren(error.message + " ",
      el("button", { type: "button", textContent: "Try again", onclick: () => openDocument(bill, version, focusId) }));
  }
}

async function loadPublicNotes(request) {
  try {
    const apply = await store.loadPublic(state.doc.version);
    if (request !== docRequest) return;
    apply();
    renderHighlights();
    renderAnnotations();
  } catch {
    if (request === docRequest) $("notes-status").textContent = "Public notes could not be loaded. Open the document again to retry.";
  }
}

/** Fetches what official sources say. The document stays readable without it. */
async function loadSources(request) {
  let found;
  try {
    found = await getJson(`/api/sources/${docKey(state.doc)}`);
  } catch {
    found = { cited: [], about: [], explained: [], failed: true };
  }
  if (request !== docRequest) return;
  showStudies(found);
  state.sources = placeExplanations(found.explained);
  $("experts").hidden = !state.sources.length;
  renderHighlights();
}

function showStudies({ cited, about, failed }) {
  const group = (title, items) => el("section", {}, el("h3", { textContent: title }), el("ul", {}, ...items.map((item) =>
    el("li", {}, el("a", { href: item.url, target: "_blank", rel: "noopener noreferrer", textContent: item.title }),
      ...(item.detail ? [el("p", { className: "detail", textContent: item.detail })] : []),
      ...(item.why ? [el("p", { textContent: item.why })] : [])))));
  const count = cited.length + about.length;
  $("studies-count").textContent = failed ? "" : count;
  $("studies-list").replaceChildren(
    el("p", { textContent: failed ? "The official sources could not be loaded. Open the document again to retry."
      : !count ? "No committee report, cost estimate or official summary has been published for this bill yet."
      : cited.length ? "Sources cited in the committee's report supported a point it made. That does not prove they shaped the bill."
      : "No linked studies were found in a committee report. These official sources are about the bill." }),
    ...(cited.length ? [group("Cited in the committee's report", cited)] : []),
    ...(about.length ? [group("Written about this bill", about)] : []));
  $("studies").open = count > 0 && innerWidth > 960;
  $("studies").hidden = false;
}

/** Finds the text each explanation is about. A section must match by number and by most words of its heading. */
function placeExplanations(explained) {
  const { text } = state.doc;
  const words = (s) => new Set(s.toLowerCase().match(/[a-z0-9]{3,}/g));
  const blocks = blocksOf($("doc-text"));
  return explained.flatMap((item, i) => {
    const block = blocks.find((b) => {
      if (item.number === null) return b.label === "Purpose in brief";
      if (b.kind !== "section" || b.quoted || /^short title/i.test(item.heading)) return false;
      const [, number, heading] = /^\s*SEC(?:TION|\.) +(\w+)\.([^]*)/.exec(text.slice(b.start, b.end)) ?? [];
      if (number?.toUpperCase() !== item.number) return false;
      const [here, there] = [words(heading), words(item.heading)];
      return [...here].filter((w) => there.has(w)).length >= 0.6 * Math.max(here.size, there.size, 1);
    });
    if (!block) return [];
    const own = text.slice(block.start, block.end);
    const start = block.start + own.search(/\S/);
    return [{ ...item, id: `source-${i}`, start, end: block.start + own.trimEnd().length, color: "expert", createdAt: "" }];
  });
}

function showDocument() {
  const { doc } = state;
  $("doc-label").textContent = `${label(doc)} · Congress ${doc.congress}`;
  $("doc-title").textContent = doc.title;
  $("version").replaceChildren(...doc.versions.map((v) =>
    new Option(v.date ? `${v.name} (${v.date.slice(0, 10)})` : v.name, v.id, false, v.id === doc.version)));
  $("version").hidden = !doc.version;
  $("doc-source").hidden = !doc.version;
  $("doc-source").href = doc.sourceUrl ?? "";
  $("doc-header").hidden = false;
  $("doc-status").textContent = doc.text ? "" : "Congress.gov has not published the text of this document yet.";
  $("doc-scroll").scrollTop = 0;
  renderHighlights();
  $("folds").hidden = !hasFolds($("doc-text"));
  renderAnnotations();
}

function renderHighlights() {
  if (!state.doc?.text) return;
  render($("doc-text"), state.doc.text,
    [...store.forVersion(state.doc.version), ...store.publicFor(state.doc.version),
    ...(state.experts ? state.sources ?? [] : [])]);
  markActive();
}

function markActive() {
  for (const m of $("doc-text").querySelectorAll("mark.active")) m.classList.remove("active");
  if (state.activeId) for (const m of marksFor($("doc-text"), state.activeId)) m.classList.add("active");
  for (const c of $("annotations").querySelectorAll("article")) c.classList.toggle("active", c.dataset.id === state.activeId);
}

function revealHighlight(id) {
  state.activeId = id;
  markActive();
  showPane("reader");
  unfoldHighlight($("doc-text"), id);
  marksFor($("doc-text"), id)[0]?.scrollIntoView({ block: "center" });
}

function placeToolbar() {
  const found = state.doc?.text ? selectionOffsets($("doc-text")) : null;
  const toolbar = $("toolbar");
  const area = $("doc-scroll").getBoundingClientRect();
  toolbar.hidden = !found || found.rect.bottom < area.top || found.rect.top > area.bottom;
  if (toolbar.hidden) return;
  const { offsetWidth: width, offsetHeight: height } = toolbar;
  const left = found.rect.left + found.rect.width / 2 - width / 2;
  const top = found.rect.top - height - 8 >= area.top ? found.rect.top - height - 8 : found.rect.bottom + 8;
  toolbar.style.left = `${Math.max(area.left + 8, Math.min(left, area.right - width - 8))}px`;
  toolbar.style.top = `${Math.max(area.top + 8, Math.min(top, area.bottom - height - 8))}px`;
}

function highlightSelection(color) {
  const found = state.doc?.text ? selectionOffsets($("doc-text")) : null;
  if (!found) return;
  if (!me) return openLogin();
  const { congress, type, number, title, version } = state.doc;
  const { start, end, quote } = found;
  const annotation = store.add({ doc: { congress, type, number, title }, version, start, end, quote, color });
  getSelection().removeAllRanges();
  $("toolbar").hidden = true;
  state.activeId = annotation.id;
  renderHighlights();
  renderAnnotations();
  focusNote(annotation.id);
}

// ---------- The window over text that official sources explain ----------

let expertTimer;

function hideExpert() {
  clearTimeout(expertTimer);
  $("expert").hidden = true;
}

function showExpert(mark) {
  clearTimeout(expertTimer);
  const ids = mark.dataset.ids.split(" ");
  const found = (state.sources ?? []).filter((s) => ids.includes(s.id));
  if (!found.length) return;
  $("expert-notes").replaceChildren(...found.map((s) => el("article", {},
    el("p", { className: "who", textContent: s.who }),
    el("p", { className: "said", textContent: s.said }),
    el("p", { className: "detail" }, el("a", { href: s.url, target: "_blank", rel: "noopener noreferrer", textContent: s.source }),
      " · An explanation, not a court ruling."))));
  const box = $("expert");
  box.hidden = false;
  box.scrollTop = 0;
  const at = mark.getBoundingClientRect();
  const below = at.bottom + 6 + box.offsetHeight <= innerHeight - 8;
  box.style.left = `${Math.max(12, Math.min(at.left, innerWidth - box.offsetWidth - 12))}px`;
  box.style.top = `${below ? at.bottom + 6 : Math.max(8, at.top - box.offsetHeight - 6)}px`;
}

const expertMark = (target) => target.closest?.("mark[data-ids*='source-']");
for (const type of ["mouseover", "focusin"]) {
  $("doc-text").addEventListener(type, (e) => {
    const mark = expertMark(e.target);
    if (mark && getSelection().isCollapsed) showExpert(mark);
  });
}
for (const [node, type] of [["doc-text", "mouseout"], ["doc-text", "focusout"], ["expert", "mouseleave"], ["expert", "focusout"]]) {
  $(node).addEventListener(type, () => { // the delay leaves time to move into the window
    clearTimeout(expertTimer);
    expertTimer = setTimeout(hideExpert, 300);
  });
}
for (const type of ["mouseenter", "focusin"]) $("expert").addEventListener(type, () => clearTimeout(expertTimer));
$("doc-scroll").addEventListener("scroll", () => {
  const mark = expertMark(document.activeElement);
  if (mark?.matches(":focus-visible")) showExpert(mark); // reached by keyboard, which scrolls to it
  else hideExpert();
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideExpert(); });
document.addEventListener("pointerdown", (e) => { if (!$("expert").contains(e.target)) hideExpert(); });
$("experts").addEventListener("click", () => {
  state.experts = !state.experts;
  $("experts").setAttribute("aria-pressed", state.experts);
  hideExpert();
  renderHighlights();
});

// ---------- Right: annotations ----------

const cardFor = (id) => $("annotations").querySelector(`article[data-id="${id}"]`);

function focusNote(id) {
  showPane("notes");
  const card = cardFor(id);
  card?.scrollIntoView({ block: "nearest" });
  card?.querySelector("textarea")?.focus({ preventScroll: true });
}

function renderAnnotations() {
  const everything = state.scope === "all";
  const items = everything
    ? [...store.all()].sort((a, b) => docKey(a.doc).localeCompare(docKey(b.doc), undefined, { numeric: true })
        || a.version.localeCompare(b.version) || a.start - b.start)
    : state.doc?.version ? store.forVersion(state.doc.version) : [];
  const nodes = [];
  let group;
  for (const a of items) {
    if (everything && a.version !== group) {
      group = a.version;
      nodes.push(el("h3", { textContent: `${label(a.doc)} · ${a.doc.title}` }));
    }
    nodes.push(annotationCard(a));
  }
  const shared = everything || !state.doc?.version ? [] : store.publicFor(state.doc.version);
  if (shared.length) nodes.push(el("h3", { textContent: "Public notes" }), ...shared.map(publicCard));
  $("annotations").replaceChildren(...nodes);
  $("notes-status").textContent = items.length || shared.length ? ""
    : !me ? "Log in to highlight text and add notes. Public notes for the open document appear here."
    : everything ? "You have no annotations yet."
    : state.doc?.text ? "Select text in the document, then choose red or blue to highlight it and add a note."
    : "Annotations for the open document appear here.";
  markActive();
}

function quoteButton(a) {
  const quote = el("button", { type: "button", className: "quote", title: "Show in document",
    textContent: a.quote.replace(/\s+/g, " ") });
  quote.addEventListener("click", () =>
    state.doc?.version === a.version ? revealHighlight(a.id) : openDocument(a.doc, a.version, a.id));
  return quote;
}

/** Three totals, one per party: votes for minus votes against from that party's users. */
function scoreView(score) {
  const names = { blue: "Left", purple: "Moderate", red: "Conservative" };
  const view = el("span", { className: "score", title: "Trust score: votes for minus votes against, by the voters' party" });
  for (const [color, name] of Object.entries(names)) {
    const n = score[color];
    view.append(el("span", { className: color }, `${name} `, el("b", { textContent: n > 0 ? `+${n}` : String(n).replace("-", "−") })));
  }
  return view;
}

/** Someone else's note. The server sends only the author's trust score, never who they are. */
function publicCard(a) {
  const actions = el("div", { className: "actions" });
  for (const [value, text] of [[1, "Trustworthy"], [-1, "Not trustworthy"]]) {
    const button = el("button", { type: "button", textContent: text });
    button.setAttribute("aria-pressed", a.myVote === value);
    button.addEventListener("click", async () => {
      if (!me) return openLogin();
      for (const b of actions.children) b.disabled = true;
      try {
        await store.vote(a.id, a.myVote === value ? 0 : value);
      } catch (error) {
        alert(`Your vote was not saved: ${error.message}`);
      }
      renderAnnotations();
    });
    actions.append(button);
  }
  const card = el("article", { className: a.color }, quoteButton(a),
    el("p", { className: "note", textContent: a.note }), scoreView(a.score), actions);
  card.dataset.id = a.id;
  return card;
}

function annotationCard(a) {
  const quote = quoteButton(a);

  const note = el("textarea", { value: a.note, rows: 2, placeholder: "Add a note" });
  note.setAttribute("aria-label", "Note");
  note.addEventListener("input", () => store.update(a.id, { note: note.value }));
  note.addEventListener("focus", () => { state.activeId = a.id; markActive(); });

  const other = a.color === "red" ? "blue" : "red";
  const recolor = el("button", { type: "button", textContent: `Change to ${other}` });
  recolor.addEventListener("click", () => {
    store.update(a.id, { color: other });
    renderHighlights();
    renderAnnotations();
  });
  const share = el("button", { type: "button", textContent: a.status === "published" ? "Make private" : "Make public" });
  share.title = a.status === "published" ? "Only you will see this note" : "Everyone will see this note with your trust score, but not your name";
  share.hidden = a.status === "hidden"; // hidden by a moderator
  share.addEventListener("click", () => {
    store.update(a.id, { status: a.status === "published" ? "draft" : "published" });
    renderAnnotations();
  });
  const remove = el("button", { type: "button", textContent: "Delete" });
  remove.addEventListener("click", () => {
    const current = store.all().find((item) => item.id === a.id);
    if (current?.note.trim() && !confirm("Delete this highlight and its note?")) return;
    store.remove(a.id);
    renderHighlights();
    renderAnnotations();
  });

  const card = el("article", { className: a.color }, quote, note, el("div", { className: "actions" }, share, recolor, remove));
  card.dataset.id = a.id;
  return card;
}

// ---------- Account ----------

const accountTabs = new BroadcastChannel("congress-reader:account");
accountTabs.onmessage = async () => { if (await store.settle()) location.reload(); };
const postJson = (url, data) =>
  getJson(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

function accountChanged() {
  accountTabs.postMessage("changed");
  location.reload();
}

function renderAccount() {
  const button = el("button", { type: "button", textContent: me ? "Log out" : "Log in or sign up" });
  button.addEventListener("click", me ? logOut : openLogin);
  if (!me) return $("account").replaceChildren(button);
  const remove = el("button", { type: "button", textContent: "Delete account" });
  remove.addEventListener("click", () => { $("delete-error").textContent = ""; $("delete-account").showModal(); });
  $("account").replaceChildren(el("strong", { textContent: me.username }), button, remove, scoreView(me.score));
}

$("delete-cancel").addEventListener("click", () => $("delete-account").close());
$("delete-account").querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submit = $("delete-account").querySelector(".danger");
  submit.disabled = true;
  try {
    await postJson("/api/delete-account", Object.fromEntries(new FormData(e.target)));
    accountChanged();
  } catch (error) {
    $("delete-error").textContent = error.message;
    submit.disabled = false;
  }
});

async function logOut() {
  if (!(await store.settle()) && !confirm("Some changes are not saved and will be lost. Log out anyway?")) return;
  try {
    await postJson("/api/logout", {});
    accountChanged();
  } catch (error) {
    alert(`You are still logged in: ${error.message}`);
  }
}

let signingUp = false;
function setLoginMode(signup) {
  signingUp = signup;
  const text = signup ? "Create an account" : "Log in";
  $("login-title").textContent = text;
  $("login").querySelector(".primary").textContent = text;
  $("login-switch").textContent = signup ? "I have an account" : "Create an account";
  $("party").hidden = $("party").disabled = !signup;
  const password = $("login").querySelector("[name=password]");
  password.autocomplete = signup ? "new-password" : "current-password";
  password.minLength = signup ? 8 : 0;
  $("login-error").textContent = "";
}
function openLogin() {
  setLoginMode(false);
  $("login").showModal();
}
$("login-switch").addEventListener("click", () => setLoginMode(!signingUp));
$("login-cancel").addEventListener("click", () => $("login").close());
$("login").querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submit = $("login").querySelector(".primary");
  submit.disabled = true;
  $("login-error").textContent = "";
  try {
    await postJson(signingUp ? "/api/signup" : "/api/login", Object.fromEntries(new FormData(e.target)));
    accountChanged();
  } catch (error) {
    $("login-error").textContent = error.message;
    submit.disabled = false;
  }
});

// ---------- Events ----------

$("congress").addEventListener("change", () => {
  $("search").value = ""; // choosing a Congress means browsing it
  searchBills();
  loadBills({ reset: true });
});
$("type").addEventListener("change", () => {
  loadBills({ reset: true });
  searchBills();
});
$("search").addEventListener("input", () => searchBills(400)); // wait for a pause in the typing
$("more").addEventListener("click", () => searchText() ? searchBills() : loadBills());
$("version").addEventListener("change", (e) => openDocument(state.doc, e.target.value));

document.addEventListener("selectionchange", placeToolbar);
$("doc-scroll").addEventListener("scroll", placeToolbar);
addEventListener("resize", placeToolbar);
$("toolbar").addEventListener("pointerdown", (e) => e.preventDefault()); // keep the selection
$("toolbar").addEventListener("mousedown", (e) => e.preventDefault());
$("toolbar").addEventListener("click", (e) => {
  const color = e.target.closest("button")?.dataset.color;
  if (color) highlightSelection(color);
});
document.addEventListener("keydown", (e) => {
  if ($("toolbar").hidden || e.ctrlKey || e.metaKey || e.altKey || e.target.matches("input, textarea, select")) return;
  const color = { r: "red", b: "blue" }[e.key.toLowerCase()];
  if (color) {
    e.preventDefault();
    highlightSelection(color);
  }
});
$("doc-text").addEventListener("click", (e) => {
  if (e.target.closest(".fold")) return toggleFold($("doc-text"), e.target);
  if (!getSelection().isCollapsed) return; // selecting text to highlight, not clicking
  const mark = e.target.closest("mark");
  if (mark?.classList.contains("expert") && e.pointerType === "touch") return showExpert(mark); // there is no hovering
  if (!mark || mark.classList.contains("expert")) return toggleFold($("doc-text"), e.target);
  state.activeId = mark.dataset.ids.split(" ")[0];
  markActive();
  focusNote(state.activeId);
});
$("close-all").addEventListener("click", () => foldAll($("doc-text"), true, $("doc-scroll")));
$("open-all").addEventListener("click", () => foldAll($("doc-text"), false, $("doc-scroll")));
for (const button of document.querySelectorAll("[data-show]")) {
  button.addEventListener("click", () => showPane(button.dataset.show));
}
for (const button of document.querySelectorAll("[data-scope]")) {
  button.addEventListener("click", () => {
    state.scope = button.dataset.scope;
    for (const b of document.querySelectorAll("[data-scope]")) b.setAttribute("aria-pressed", b === button);
    renderAnnotations();
  });
}
store.onExternalChange(() => { renderHighlights(); renderAnnotations(); });

// ---------- Start ----------

$("legend-list").append(...Object.entries(STATUSES).map(([name, [text, color, meaning]]) =>
  el("li", {}, el("span", { className: `tag ${name}`, textContent: text }), `${color}. ${meaning}`)));

// Before January 3 of an odd year, the previous Congress is still sitting.
const today = new Date();
const beforeJan3 = today.getMonth() === 0 && today.getDate() < 3;
const currentCongress = Math.floor((today.getFullYear() - (beforeJan3 ? 1 : 0) - 1789) / 2) + 1;
for (let c = currentCongress; c >= 103; c--) {
  const year = 1789 + (c - 1) * 2;
  $("congress").add(new Option(`${c} (${year}–${String(year + 1).slice(2)})`, c));
}
try {
  me = (await getJson("/api/me")).user;
  if (me) await store.init();
} catch {
  alert("Your saved annotations could not be loaded. Check that server.py is running, then reload the page.");
}
renderAccount();
renderAnnotations();
loadBills({ reset: true });
let last = null;
try { last = JSON.parse(localStorage.getItem(LAST_KEY)); } catch {}
if (last) openDocument(last, last.version);
else showPane("list");
