import * as store from "./store.js";
import { blocksOf, foldAll, hasFolds, marksFor, render, selectionOffsets, toggleFold, unfoldHighlight } from "./highlights.js";

const $ = (id) => document.getElementById(id);
const MAX_HIGHLIGHT = 10_000; // characters; also in server.py
const LAST_KEY = "congress-reader:last";
const HOME_TITLE = "Speculus: read, annotate and discuss US bills"; // also in index.html
const TYPE_LABELS = { // also in server.py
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

const state = { bills: [], categories: [], open: new Set(), nextOffset: 0, total: 0, unchecked: 0, loading: false, listError: "", search: null, searching: false, statuses: new Map(), sources: null, experts: true, doc: null, openKey: null, scope: "document", activeId: null };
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
  if (reset) Object.assign(state, { bills: [], nextOffset: 0, total: 0, unchecked: 0 });
  state.loading = true;
  state.listError = "";
  renderBills();
  const params = new URLSearchParams({ congress: $("congress").value, type: $("type").value, status: $("status").value, offset: state.nextOffset });
  try {
    const data = await getJson(`/api/bills?${params}`);
    if (request !== listRequest) return;
    // The list is sorted by update time, so pages can overlap between requests.
    const seen = new Set(state.bills.map(docKey));
    state.bills.push(...data.bills.filter((b) => !seen.has(docKey(b))));
    state.nextOffset = data.nextOffset;
    state.total = data.total;
    state.unchecked = data.unchecked ?? 0;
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
      search = await getJson(`/api/search?${new URLSearchParams({ q, type: $("type").value, status: $("status").value })}`);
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
    : $("status").value ? `${state.bills.length.toLocaleString()} shown of ${state.total.toLocaleString()} with this status. `
      + `Only bills already saved on Speculus are included. Type a name to search every Congress.${state.unchecked ? ` ${state.unchecked} more are still being checked; try again shortly.` : ""}`
    : !state.bills.length ? "No documents found."
    : `${state.bills.length.toLocaleString()} shown of ${state.total.toLocaleString()}. Load more to fill the categories.`;
  $("more").textContent = state.listError ? "Try again" : "Load more";
  $("more").hidden = state.loading || (!state.listError && state.nextOffset >= state.total);
}

function renderSearch() {
  const { search } = state;
  const wanted = $("status").value;
  // Bills without a known status stay until lookUpStatus() has checked them.
  const bills = (search?.bills ?? []).filter((b) => {
    const status = state.statuses.get(docKey(b)) ?? b.status;
    return !wanted || !status || status.name === wanted;
  });
  const checking = wanted && bills.some((b) => !b.status && !state.statuses.has(docKey(b)));
  $("bills").replaceChildren(...(bills.length ? [billList(bills, true)] : []));
  markOpenBill();
  $("list-status").textContent = state.searching ? "Searching every Congress since 1993…"
    : !search ? "Keep typing to search every Congress since 1993."
    : search.error ? search.error
    : !bills.length ? ($("status").value ? "No matches with this status. Try fewer words or any status."
      : "No bills with that name since 1993. Try fewer words.")
    : checking ? "Bills with another status disappear from this list as they are checked. Scroll down to check more."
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
        if ($("status").value && state.search) renderBills(); // it may not belong in this search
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

/** Empties the reader. Requests for the document that was open are ignored from now on. */
function clearReader() {
  docRequest++;
  state.doc = state.sources = state.openKey = state.activeId = null;
  hideExpert();
  $("studies").hidden = $("experts").hidden = $("doc-stage").hidden = true;
  $("toolbar").hidden = $("doc-header").hidden = true;
  $("doc-text").replaceChildren();
  $("doc-text").classList.remove("raw");
  $("doc-status").textContent = "";
}

/** The bill that the address names, such as /bill/119/hr/1, or null on the home page. */
function billInAddress() {
  const [, congress, type, number] = /^\/bill\/(\d+)\/([a-z]+)\/(\d+)\/?$/.exec(location.pathname) ?? [];
  return congress ? { congress, type, number, version: new URLSearchParams(location.search).get("version") } : null;
}

/** The document that the server put in the page, or null if there is none or something changed its text. */
function documentInPage() {
  if (!$("doc-data")) return null;
  const { textLength, ...doc } = JSON.parse($("doc-data").textContent);
  const text = $("doc-text").textContent;
  return text.length === textLength ? { ...doc, text: text || null } : null;
}

function showHome() {
  clearReader();
  $("welcome").hidden = false;
  document.title = HOME_TITLE;
  markOpenBill();
  renderAnnotations();
}

/** Opens what the address names, after Back or Forward or when the page loads. */
function followAddress(ready) {
  const bill = billInAddress();
  if (bill) openDocument(bill, bill.version, null, { ready, fromAddress: true });
  else showHome();
}

async function openDocument(bill, version, focusId, { ready, fromAddress } = {}) {
  clearReader();
  const request = docRequest;
  const query = version ? `?${new URLSearchParams({ version })}` : "";
  const address = `/bill/${docKey(bill)}`;
  if (!fromAddress && location.pathname + location.search !== address + query) history.pushState(null, "", address + query);
  document.title = `${label(bill)} | Speculus`;
  $("welcome").hidden = true;
  state.openKey = docKey(bill);
  state.activeId = focusId ?? null;
  markOpenBill();
  showPane("reader");
  $("doc-status").textContent = `Loading ${label(bill)}…`;
  renderAnnotations();
  try {
    const doc = ready ?? await getJson(`/api/document/${docKey(bill)}${query}`);
    if (request !== docRequest) return;
    state.doc = doc;
    document.title = doc.pageTitle;
    // The newest text needs no version in its address.
    if (version && doc.version === doc.versions[0]?.id) history.replaceState(null, "", address);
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
  $("studies").open = false; // starts minimized on every bill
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
    return [{ ...item, id: `source-${i}`, start, end: block.start + own.trimEnd().length, expert: true, createdAt: "" }];
  });
}

function showDocument() {
  const { doc } = state;
  $("doc-label").textContent = `${label(doc)} · Congress ${doc.congress}`;
  $("doc-title").textContent = doc.heading;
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

function highlightSelection() {
  const found = state.doc?.text ? selectionOffsets($("doc-text")) : null;
  if (!found) return;
  if (!me) return openLogin();
  const { congress, type, number, title, version } = state.doc;
  const { start, end, quote } = found;
  if (end - start > MAX_HIGHLIGHT) return alert(`Highlights can have up to ${MAX_HIGHLIGHT.toLocaleString()} characters. Select a shorter passage.`);
  const annotation = store.add({ doc: { congress, type, number, title }, version, start, end, quote });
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
  const shared = everything || !state.doc?.version ? [] : store.rankedFor(state.doc.version);
  if (shared.length) nodes.push(el("h3", { textContent: "Public notes, most upvoted first" }), ...shared.map(publicCard));
  const focused = document.activeElement;
  $("annotations").replaceChildren(...nodes);
  if (focused !== document.activeElement && $("annotations").contains(focused)) focused.focus({ preventScroll: true });
  $("notes-status").textContent = items.length || shared.length ? ""
    : !me ? "Log in to highlight text and add notes. Public notes for the open document appear here."
    : everything ? "You have no annotations yet."
    : state.doc?.text ? "Select text in the document, then choose Highlight to mark it and add a note."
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

const signed = (n) => (n > 0 ? `+${n}` : String(n).replace("-", "−"));
const when = (time) => new Date(time).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

const GROUPS = { blue: "Left-wing", purple: "Moderate", red: "Right-wing" };

/** Three totals, one per party: votes for minus votes against from that party's users. */
function scoreView(score) {
  const view = el("span", { className: "score", title: "Trust score: votes for minus votes against, by the voters' party" });
  for (const [color, name] of Object.entries(GROUPS)) {
    view.append(el("span", {}, `${name} `, el("b", { textContent: signed(score[color]) })));
  }
  return view;
}

/** Tells readers that a note changed after it became public, and when. Empty if it did not. */
function editedLabel(a) {
  const node = el("p", { className: "detail edited" });
  if (a.editedAt) node.append("Edited ", el("time", { dateTime: a.editedAt, textContent: when(a.editedAt) }));
  return node;
}
/** Why a change to your public note was refused, such as a swear word. */
function problemLabel(a) {
  const node = el("p", { className: "error problem", textContent: store.problemWith(a.id) ?? "" });
  node.setAttribute("role", "alert");
  return node;
}
store.onProblem((a, madePrivate) => {
  if (madePrivate) renderAnnotations();
  else cardFor(a.id)?.querySelector(".problem")?.replaceWith(problemLabel(a));
});
store.onEdited((a) => cardFor(a.id)?.querySelector(".edited")?.replaceWith(editedLabel(a)));

/**
 * Where a note falls between blue and red, from who upvoted it: all left-wing is one end, all
 * right-wing the other, and moderates pull it to the middle. Downvotes do not move it.
 */
function spectrumView({ upvotes }) {
  const total = upvotes.blue + upvotes.purple + upvotes.red;
  const bar = el("div", { className: "bar" });
  if (total) {
    const place = (50 * (upvotes.red - upvotes.blue)) / total + 50; // 0 is blue, 100 is red
    const marker = el("span");
    marker.style.left = `${place}%`;
    bar.append(marker);
  }
  return el("div", { className: total ? "spectrum" : "spectrum empty" }, bar, el("p", { className: "detail",
    textContent: total ? `Upvoted by ${Object.entries(GROUPS).map(([color, name]) => `${upvotes[color]} ${name.toLowerCase()}`).join(", ")}`
      : "No upvotes yet" }));
}

/** Upvotes are also votes on how trustworthy the author is, so they feed the trust score. */
function voteView(a) {
  const total = el("b", { textContent: signed(a.votes) });
  const view = el("div", { className: "votes" });
  for (const [value, arrow, text] of [[1, "▲", "Upvote"], [-1, "▼", "Downvote"]]) {
    const button = el("button", { type: "button", textContent: arrow, title: `${text}: counts toward the author's trust score` });
    button.setAttribute("aria-label", text);
    button.setAttribute("aria-pressed", a.myVote === value);
    button.addEventListener("click", async () => {
      if (!me) return openLogin();
      for (const b of view.querySelectorAll("button")) b.disabled = true;
      try {
        await store.vote(a.id, a.myVote === value ? 0 : value);
      } catch (error) {
        alert(`Your vote was not saved: ${error.message}`);
      }
      renderAnnotations();
      cardFor(a.id)?.querySelector(`.votes [aria-label="${text}"]`)?.focus({ preventScroll: true });
    });
    view.append(button);
  }
  view.children[0].after(total);
  return view;
}

const untilText = (time) => (time.startsWith("9999") ? "until a moderator lifts it" : `until ${when(time)}`);
/** Why you cannot change what others see, or "" if you can. The server checks this too. */
const suspension = () => (me?.suspendedUntil && Date.parse(me.suspendedUntil) > Date.now()
  ? `Your account is suspended ${untilText(me.suspendedUntil)}.` : "");

/** Someone else's note. The server sends only the author's trust score, never who they are. */
function publicCard(a) {
  const card = el("article", {}, quoteButton(a),
    el("p", { className: "note", textContent: a.note }), editedLabel(a), sourceList(a.sources), scoreView(a.score), voteView(a), spectrumView(a),
    el("div", { className: "actions" }, reportButton(a.reported, { annotation: a.id }, () => { store.markReported(a.id); renderAnnotations(); })), threadView(a, false));
  card.dataset.id = a.id;
  return card;
}

function annotationCard(a) {
  const quote = quoteButton(a);
  const published = a.status === "published";
  const uncited = published && !a.sources.length; // made public before sources were required

  const note = el("textarea", { value: a.note, rows: 2, placeholder: "Add a note", readOnly: uncited || (published && !!suspension()) });
  note.setAttribute("aria-label", "Note");
  note.addEventListener("input", () => store.update(a.id, { note: note.value }));
  note.addEventListener("focus", () => { state.activeId = a.id; markActive(); });
  const sources = sourceEditor(a);

  const share = el("button", { type: "button", textContent: published ? "Make private" : "Make public" });
  share.title = published ? "Only you will see this note and its comments"
    : "Everyone will see this note with your trust score, but not your name. It needs at least one source.";
  share.hidden = a.status === "hidden"; // hidden by a moderator
  share.addEventListener("click", () => {
    if (!published && suspension()) return alert(`${suspension()} You can still keep private notes.`);
    if (!published && !a.sources.length) return sources.ask("Add at least one source before making this note public.");
    store.update(a.id, { status: published ? "draft" : "published" });
    renderAnnotations();
  });
  const lock = el("button", { type: "button", textContent: a.locked ? "Unlock comments" : "Lock comments", hidden: !published });
  lock.title = a.locked ? "Let people comment again" : "Stop new comments and edits. Existing comments stay visible.";
  lock.addEventListener("click", () => {
    store.update(a.id, { locked: !a.locked });
    renderAnnotations();
  });
  const remove = el("button", { type: "button", textContent: "Delete" });
  remove.addEventListener("click", () => {
    const current = store.all().find((item) => item.id === a.id);
    const question = current?.comments ? "Delete this highlight, its note and everyone's comments on it?" : "Delete this highlight and its note?";
    if ((current?.note.trim() || current?.comments) && !confirm(question)) return;
    store.remove(a.id);
    renderHighlights();
    renderAnnotations();
  });

  const card = el("article", {}, quote, note, problemLabel(a), editedLabel(a));
  if (uncited) card.append(el("p", { className: "detail", textContent: "Public notes now need a source. Add one to edit this note." }));
  if (a.status === "hidden") card.append(el("p", { className: "detail", textContent: "A moderator hid this note. Only you can see it." }));
  card.append(sources.node, el("div", { className: "actions" }, share, lock, remove));
  if (published) card.append(el("p", { className: "detail", textContent: `Votes: ${signed(a.votes)}` }), spectrumView(a));
  if (published || a.comments) card.append(threadView(a, true));
  card.dataset.id = a.id;
  return card;
}

// ---------- Sources ----------

/** A link to a source. The real site name is always shown, because the title is the author's own words. */
function sourceLink({ url, title }) {
  let site = "";
  try {
    const parsed = new URL(url);
    if (/^https?:$/.test(parsed.protocol)) site = parsed.hostname.replace(/^www\./, "");
  } catch {}
  if (!site) return el("span", { textContent: title || url });
  const link = el("a", { href: url, target: "_blank", rel: "noopener noreferrer nofollow ugc", textContent: title || url });
  return el("span", {}, link, title ? el("span", { className: "detail", textContent: ` ${site}` }) : "");
}

function sourceList(sources) {
  if (!sources.length) return el("p", { className: "detail", textContent: "No source listed. This note is from before sources were required." });
  return el("div", { className: "sources" }, el("p", { className: "detail", textContent: "Sources" }),
    el("ol", {}, ...sources.map((s) => el("li", {}, sourceLink(s)))));
}

/** The full address, or null if it is not an ordinary web link. server.py checks this again. */
function webAddress(text) {
  try {
    const url = new URL(/^https?:/i.test(text) ? text : `https://${text}`);
    return /\.[^.]/.test(url.hostname) && !url.username && !url.password && url.href.length <= 2000 ? url.href : null;
  } catch {
    return null;
  }
}

// These parts of a card hold half-typed text, so they are kept and moved when the cards are drawn again.
const sourceEditors = new Map();
const threads = new Map();

function sourceEditor(a) {
  if (!sourceEditors.has(a.id)) sourceEditors.set(a.id, makeSourceEditor(a.id));
  const editor = sourceEditors.get(a.id);
  editor.update();
  return editor;
}

function makeSourceEditor(id) {
  const summary = el("summary");
  const list = el("ol");
  const url = el("input", { type: "text", inputMode: "url", placeholder: "Link to the source", maxLength: 2000, autocomplete: "off" });
  const title = el("input", { type: "text", placeholder: "Title (optional)", maxLength: 300, autocomplete: "off" });
  url.setAttribute("aria-label", "Link to the source");
  title.setAttribute("aria-label", "Title of the source, optional");
  const error = el("p", { className: "error" });
  error.setAttribute("role", "alert");
  const form = el("form", {}, url, title, error,
    el("div", { className: "actions" }, el("button", { type: "submit", textContent: "Add source" })));
  const node = el("details", { className: "sources" }, summary, list, form);
  const current = () => store.all().find((item) => item.id === id);

  const change = (sources) => {
    if (current().status === "published" && suspension()) {
      error.textContent = `${suspension()} You cannot change a public note.`;
      return;
    }
    error.textContent = "";
    store.update(id, { sources });
    renderAnnotations();
  };
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const address = webAddress(url.value.trim());
    const { sources } = current();
    if (!address) error.textContent = "Enter a web link, such as https://www.congress.gov/…";
    else if (sources.some((s) => s.url === address)) error.textContent = "That source is already listed.";
    else if (sources.length >= 20) error.textContent = "A note can have up to 20 sources.";
    else {
      change([...sources, { url: address, title: title.value.trim() }]);
      form.reset();
    }
    url.focus({ preventScroll: true });
  });

  return {
    node,
    ask(message) {
      node.open = true;
      error.textContent = message;
      url.focus();
    },
    update() {
      const { sources, status } = current();
      summary.textContent = `Sources (${sources.length})${sources.length ? "" : " – needed to make it public"}`;
      list.replaceChildren(...sources.map((source) => {
        const remove = el("button", { type: "button", textContent: "Remove" });
        remove.setAttribute("aria-label", `Remove source ${source.title || source.url}`);
        remove.addEventListener("click", () => {
          if (status === "published" && sources.length === 1) {
            error.textContent = "A public note needs a source. Add another one first, or make the note private.";
          } else change(sources.filter((s) => s !== source));
        });
        return el("li", {}, sourceLink(source), " ", remove);
      }));
    },
  };
}

// ---------- Comments ----------

function threadView(a, own) {
  if (!threads.has(a.id)) threads.set(a.id, makeThread(a.id, own));
  const thread = threads.get(a.id);
  thread.update(a);
  return thread.node;
}

/** The collapsible comments on one note. They are loaded when it is opened. */
function makeThread(id, own) {
  const url = `/api/comments/${encodeURIComponent(id)}`;
  let note; // the annotation as last drawn
  let comments = null;
  let editing = null; // {id, text} of the comment being changed

  const summary = el("summary");
  const list = el("ul");
  const info = el("p", { className: "detail" });
  const error = el("p", { className: "error" });
  error.setAttribute("role", "alert");
  const text = el("textarea", { rows: 2, maxLength: 2000, placeholder: "Add a comment" });
  text.setAttribute("aria-label", "Comment");
  const form = el("form", {}, text, el("div", { className: "actions" }, el("button", { type: "submit", textContent: "Post comment" })));
  const logIn = el("button", { type: "button", textContent: "Log in to comment" });
  logIn.addEventListener("click", openLogin);
  const node = el("details", { className: "thread" }, summary, list, info, error, form, el("div", { className: "actions" }, logIn));

  /** Runs one request and shows the comments it returns. True if it worked. */
  async function run(method, address, data) {
    const buttons = [...node.querySelectorAll("button")];
    for (const b of buttons) b.disabled = true;
    try {
      const found = method === "GET" ? await getJson(address) : await sendJson(method, address, data);
      comments = found.comments;
      if (!own) note = { ...note, locked: found.locked };
      error.textContent = "";
      return true;
    } catch (problem) {
      error.textContent = problem.message;
      return false;
    } finally {
      for (const b of buttons) b.disabled = false;
      draw();
    }
  }

  const load = () => run("GET", url);
  const isOpen = () => note.status === "published" && !note.locked;

  function draw() {
    summary.textContent = `Comments (${comments ? comments.length : note.comments})`;
    list.replaceChildren(...(comments ?? []).map(commentView));
    form.hidden = !me || !isOpen();
    logIn.hidden = !!me || !isOpen();
    info.textContent = note.status !== "published" ? "This note is not public, so only you can see these comments."
      : note.locked ? (own ? "You locked the comments." : "The author locked the comments.")
      : comments && !comments.length ? "No comments yet." : "";
  }

  function commentView(c) {
    const item = el("li", {}, el("p", { className: "detail" },
      el("b", { textContent: (c.speaker ? `Reader ${c.speaker}` : "Note's author") + (c.mine ? " (you)" : "") }),
      ` · ${when(c.createdAt)}${c.editedAt ? ` · edited ${when(c.editedAt)}` : ""}`));
    if (editing?.id === c.id) {
      const box = el("textarea", { value: editing.text, rows: 2, maxLength: 2000 });
      box.setAttribute("aria-label", "Edit your comment");
      box.addEventListener("input", () => { editing.text = box.value; });
      const save = el("button", { type: "button", textContent: "Save" });
      save.addEventListener("click", async () => {
        const before = editing;
        editing = null;
        if (!(await run("PUT", `${url}/${c.id}`, { text: before.text }))) { editing = before; draw(); }
      });
      const cancel = el("button", { type: "button", textContent: "Cancel" });
      cancel.addEventListener("click", () => { editing = null; draw(); });
      item.append(box, el("div", { className: "actions" }, save, cancel));
      return item;
    }
    if (c.hidden) item.append(el("p", { className: "detail", textContent: `A moderator hid this comment.${c.mine ? " Only you can see its text." : ""}` }));
    if (c.text) item.append(el("p", { className: "note", textContent: c.text }));
    const actions = el("div", { className: "actions" });
    if (c.mine && isOpen() && !c.hidden) {
      const edit = el("button", { type: "button", textContent: "Edit" });
      edit.addEventListener("click", () => {
        editing = { id: c.id, text: c.text };
        draw();
        list.querySelector("textarea")?.focus();
      });
      actions.append(edit);
    }
    if (c.mine || own) {
      const remove = el("button", { type: "button", textContent: "Delete" });
      remove.addEventListener("click", () => confirm("Delete this comment?") && run("DELETE", `${url}/${c.id}`));
      actions.append(remove);
    }
    if (!c.mine && !c.hidden && note.status === "published") {
      actions.append(reportButton(c.reported, { annotation: id, comment: c.id }, load));
    }
    if (actions.children.length) item.append(actions);
    return item;
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!text.value.trim()) return;
    if (await run("POST", url, { text: text.value })) text.value = "";
    text.focus({ preventScroll: true });
  });
  node.addEventListener("toggle", () => node.open && load());

  return { node, load, update(a) { note = a; draw(); } };
}

// ---------- Inbox ----------

const INBOX_EVERY = 120_000;
const IDLE_AFTER = 300_000; // stop asking when nobody is there, so the free server and database can sleep
let inbox = { loaded: false, unread: 0, items: [] };
let inboxChecked = 0;
let lastActive = Date.now();

const inboxButton = el("button", { type: "button", id: "inbox-button" });
inboxButton.addEventListener("click", () => {
  showView($("inbox").hidden ? "inbox" : "annotations");
  if (!$("inbox").hidden) loadInbox(true);
});

/** Shows one of the three views of the right panel: annotations, inbox or moderation. */
function showView(name) {
  $("inbox").hidden = name !== "inbox";
  $("moderation").hidden = name !== "moderation";
  $("annotations").hidden = $("notes-status").hidden = $("scope").hidden = name !== "annotations";
  $("notes-title").textContent = { annotations: "Annotations", inbox: "Inbox", moderation: "Moderation" }[name];
  drawInbox();
}

async function loadInbox(asked = false) {
  if (!me) return;
  inboxChecked = Date.now();
  const newest = inbox.items[0]?.id ?? 0;
  const first = !inbox.loaded;
  try {
    inbox = { ...await getJson("/api/notifications"), loaded: true };
  } catch (error) {
    if (asked) $("inbox-status").textContent = error.message;
    return;
  }
  drawInbox();
  const fresh = first ? [] : inbox.items.filter((n) => n.id > newest);
  for (const n of fresh) if (threads.get(n.annotation)?.node.open) threads.get(n.annotation).load();
  // Bring the counts on your own notes up to date, unless you are typing in one.
  if (fresh.length && !$("annotations").contains(document.activeElement)) store.refresh().then(renderAnnotations, () => {});
}

async function markRead(data) {
  try {
    inbox = { ...await sendJson("PUT", "/api/notifications", data), loaded: true };
    drawInbox();
  } catch (error) {
    $("inbox-status").textContent = error.message;
  }
}

function drawInbox() {
  const open = !$("inbox").hidden;
  const unread = inbox.unread ? ` (${inbox.unread})` : "";
  inboxButton.textContent = open ? "Back to annotations" : `Inbox${unread}`;
  inboxButton.classList.toggle("unread", !open && inbox.unread > 0);
  const reports = inbox.reports ? ` (${inbox.reports})` : "";
  const moderating = !$("moderation").hidden;
  moderateButton.hidden = !me.moderator;
  moderateButton.textContent = moderating ? "Back to annotations" : `Reports${reports}`;
  moderateButton.classList.toggle("unread", !moderating && inbox.reports > 0);
  document.querySelector('[data-show="notes"]').textContent = `Annotations${unread}`;
  $("inbox-read").hidden = !inbox.unread;
  $("inbox-status").textContent = inbox.items.length ? ""
    : inbox.loaded ? "Nothing yet. Comments and upvotes on your public notes appear here." : "Loading…";
  $("inbox-list").replaceChildren(...inbox.items.map((n) => {
    const what = n.kind === "reply" ? `Reader ${n.speaker} commented: ${n.text}`
      : n.kind === "hidden" ? `A moderator hid your ${n.about} after a report. Only you can see it now.`
      : n.kind === "restored" ? `A moderator made your ${n.about} visible again.`
      : `${n.upvotes} ${n.upvotes === 1 ? "person has" : "people have"} upvoted your note`;
    const button = el("button", { type: "button", className: n.read ? "" : "unread" },
      el("span", { className: "what", textContent: what }),
      el("span", { className: "detail", textContent: `${label(n.doc)} · “${n.quote.replace(/\s+/g, " ").trim()}”` }),
      el("span", { className: "detail", textContent: when(n.createdAt) + (n.read ? "" : " · new") }));
    button.addEventListener("click", () => openNotification(n));
    return el("li", {}, button);
  }));
}
$("inbox-read").addEventListener("click", () => markRead({ upTo: inbox.items[0].id }));

async function openNotification(n) {
  if (!n.read) markRead({ id: n.id });
  await openNote(n);
}

/** Opens a bill at one note, and its comments if n is about one. */
async function openNote(n) {
  showView("annotations");
  if (state.doc?.version === n.version) revealHighlight(n.annotation);
  else await openDocument(n.doc, n.version, n.annotation);
  if (state.doc?.version !== n.version) return; // it failed to open, or another document was chosen
  showPane("notes");
  const thread = threads.get(n.annotation);
  if ((n.about === "comment" || n.comment) && thread) {
    if (thread.node.open) thread.load();
    thread.node.open = true; // this loads the comments
  }
  cardFor(n.annotation)?.scrollIntoView({ block: "nearest" });
}

// ---------- Reports and moderation ----------

// The names in server.py's REPORT_REASONS.
const REASONS = {
  abuse: "Insults, hate or harassment",
  threat: "Threats or calls for violence",
  private: "Shares someone's private information",
  false: "False claim, or a source that doesn't support it",
  spam: "Spam or advertising",
  other: "Something else",
};
let reporting = null; // {target, done} while the report window is open

function reportButton(reported, target, done) {
  const button = el("button", { type: "button", textContent: reported ? "Reported" : "Report", disabled: !!reported });
  button.addEventListener("click", () => {
    if (!me) return openLogin();
    reporting = { target, done };
    $("report").querySelector("form").reset();
    $("report-title").textContent = target.comment ? "Report this comment" : "Report this note";
    $("report-error").textContent = "";
    $("report").showModal();
  });
  return button;
}

$("report-reasons").append(...Object.entries(REASONS).map(([value, text]) =>
  el("label", {}, el("input", { type: "radio", name: "reason", value, required: true }), ` ${text}`)));
$("report-cancel").addEventListener("click", () => $("report").close());
$("report").querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const { target, done } = reporting;
  const submit = e.target.querySelector(".primary");
  submit.disabled = true;
  try {
    await postJson("/api/reports", { ...target, ...Object.fromEntries(new FormData(e.target)) });
    $("report").close();
    done();
  } catch (error) {
    $("report-error").textContent = error.message;
  }
  submit.disabled = false;
});

const moderateButton = el("button", { type: "button", hidden: true });
moderateButton.addEventListener("click", () => {
  showView($("moderation").hidden ? "moderation" : "annotations");
  if (!$("moderation").hidden) moderation("GET");
});

/** Loads the reports, or carries out a decision, and shows what is left. */
async function moderation(method, data) {
  for (const b of $("moderation").querySelectorAll("button")) b.disabled = true;
  try {
    const found = method === "GET" ? await getJson("/api/moderation") : await sendJson(method, "/api/moderation", data);
    drawModeration(found);
    inbox.reports = found.waiting.length;
    drawInbox();
    $("moderation-status").textContent = found.waiting.length ? "" : "No reports are waiting.";
  } catch (error) {
    for (const b of $("moderation").querySelectorAll("button")) b.disabled = false;
    $("moderation-status").textContent = error.message;
    return;
  }
  if (method === "GET") return;
  // Notes and comments that are already on the page may have changed too.
  for (const thread of threads.values()) if (thread.node.open) thread.load();
  if (state.doc?.version) loadPublicNotes(docRequest);
}

/** The writer's record. Moderators never learn who it is. */
const recordText = ({ strikes, suspendedUntil }) =>
  `By this writer, moderators have hidden ${strikes} ${strikes === 1 ? "thing" : "things"}.`
  + (suspendedUntil ? ` Suspended ${untilText(suspendedUntil)}.` : "");

let suspending = null; // the note or comment whose writer the open window is about
$("suspend-cancel").addEventListener("click", () => $("suspend").close());
$("suspend").querySelector("form").addEventListener("submit", (e) => {
  e.preventDefault();
  const days = Number(new FormData(e.target).get("days"));
  $("suspend").close();
  moderation("PUT", { ...suspending, action: "suspend", days: days || null });
});

function drawModeration({ waiting, hidden, suspended }) {
  const card = (item, ...actions) => {
    const target = { annotation: item.annotation, comment: item.comment };
    const open = el("button", { type: "button", className: "quote", title: "Show in document",
      textContent: `${label(item.doc)} · ${item.quote.replace(/\s+/g, " ").trim()}` });
    open.addEventListener("click", () => openNote(item));
    const node = el("article", {}, el("p", { className: "detail", textContent: item.comment ? "Comment" : "Note" }),
      el("p", { className: "note", textContent: (item.comment ? item.text : item.note) || "(no text)" }));
    if (!item.comment && item.sources.length) node.append(sourceList(item.sources));
    node.append(open);
    if (item.reports.length) {
      node.append(el("ul", {}, ...item.reports.map((r) =>
        el("li", {}, el("b", { textContent: REASONS[r.reason] ?? r.reason }), r.details ? `: ${r.details}` : "",
          el("span", { className: "detail", textContent: ` ${when(r.createdAt)}` })))));
    }
    const buttons = actions.map(([action, text]) => {
      const button = el("button", { type: "button", textContent: text });
      button.addEventListener("click", () => moderation("PUT", { ...target, action }));
      return button;
    });
    const suspend = el("button", { type: "button", textContent: item.suspendedUntil ? "Change suspension" : "Suspend writer" });
    suspend.addEventListener("click", () => {
      suspending = target;
      $("suspend").querySelector("form").reset();
      $("suspend").showModal();
    });
    node.append(el("p", { className: `detail${item.strikes > 1 ? " repeat" : ""}`, textContent: recordText(item) }),
      el("div", { className: "actions" }, ...buttons, suspend));
    return node;
  };
  const nodes = waiting.map((item) => card(item, ["hide", "Hide it"], ["keep", "Keep it"]));
  if (hidden.length) nodes.push(el("h3", { textContent: "Hidden" }), ...hidden.map((item) => card(item, ["restore", "Make visible again"])));
  if (suspended.length) nodes.push(el("h3", { textContent: "Suspended accounts" }));
  for (const s of suspended) {
    const lift = el("button", { type: "button", textContent: "Lift suspension" });
    lift.addEventListener("click", () => moderation("PUT", { action: "lift", suspension: s.id }));
    nodes.push(el("article", {}, el("p", { className: "note", textContent: s.text == null ? "(what led to it was deleted)" : s.text || "(no text)" }),
      el("p", { className: "detail", textContent: `${recordText(s)} Since ${when(s.createdAt)}.` }),
      el("div", { className: "actions" }, lift)));
  }
  $("moderation-list").replaceChildren(...nodes);
}

for (const event of ["pointerdown", "keydown", "wheel"]) {
  addEventListener(event, () => { lastActive = Date.now(); }, { passive: true });
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && Date.now() - inboxChecked > 60_000) loadInbox();
});
setInterval(() => { if (!document.hidden && Date.now() - lastActive < IDLE_AFTER) loadInbox(); }, INBOX_EVERY);

// ---------- Account ----------

const accountTabs = new BroadcastChannel("congress-reader:account");
accountTabs.onmessage = async () => { if (await store.settle()) location.reload(); };
const sendJson = (method, url, data) =>
  getJson(url, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data ?? {}) });
const postJson = (url, data) => sendJson("POST", url, data);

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
  const code = el("button", { type: "button", textContent: me.hasRecoveryCode ? "New recovery code" : "Get a recovery code" });
  code.addEventListener("click", () => { $("new-code-error").textContent = ""; $("new-code").showModal(); });
  $("account").replaceChildren(el("strong", { textContent: me.username }), inboxButton, moderateButton, button, code, remove, scoreView(me.score));
  if (suspension()) $("account").append(el("p", { className: "suspended", textContent: `${suspension()} You can still read, keep private notes and delete what you wrote.` }));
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

/** Shows a recovery code, which the server cannot show again, until the person says that they saved it. */
function showRecoveryCode(code) {
  $("recovery-code").textContent = code;
  $("recovery-copy").textContent = "Copy";
  $("recovery").showModal();
  return new Promise((resolve) => $("recovery").addEventListener("close", () => {
    $("recovery-code").textContent = "";
    resolve();
  }, { once: true }));
}
$("recovery").addEventListener("cancel", (e) => e.preventDefault()); // Escape is easy to press by accident
$("recovery-done").addEventListener("click", () => $("recovery").close());
$("recovery-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("recovery-code").textContent);
    $("recovery-copy").textContent = "Copied";
  } catch {
    getSelection().selectAllChildren($("recovery-code")); // ready for copying by hand
  }
});

$("new-code-cancel").addEventListener("click", () => $("new-code").close());
$("new-code").querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target, submit = form.querySelector(".primary");
  submit.disabled = true;
  $("new-code-error").textContent = "";
  try {
    const { recoveryCode } = await postJson("/api/recovery-code", Object.fromEntries(new FormData(form)));
    form.reset();
    $("new-code").close();
    me.hasRecoveryCode = true;
    renderAccount();
    await showRecoveryCode(recoveryCode);
  } catch (error) {
    $("new-code-error").textContent = error.message;
  } finally {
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

let loginMode = "login"; // or "signup" or "reset"
function setLoginMode(mode) {
  loginMode = mode;
  const signup = mode === "signup", reset = mode === "reset";
  const text = { login: "Log in", signup: "Create an account", reset: "Reset your password" }[mode];
  $("login-title").textContent = text;
  $("login").querySelector(".primary").textContent = text;
  $("login-switch").textContent = signup ? "I have an account" : reset ? "Back to log in" : "Create an account";
  $("login-forgot").hidden = mode !== "login";
  $("login-code").hidden = $("login-code").querySelector("input").disabled = $("login-hint").hidden = !reset;
  $("login-password").textContent = reset ? "New password" : "Password";
  $("party").hidden = $("party").disabled = !signup;
  const password = $("login").querySelector("[name=password]");
  password.autocomplete = signup || reset ? "new-password" : "current-password";
  password.minLength = signup || reset ? 8 : 0;
  $("login-error").textContent = "";
}
function openLogin() {
  setLoginMode("login");
  $("login").showModal();
}
$("login-switch").addEventListener("click", () => setLoginMode(loginMode === "login" ? "signup" : "login"));
$("login-forgot").addEventListener("click", () => setLoginMode("reset"));
$("login-cancel").addEventListener("click", () => $("login").close());
$("login").querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const submit = $("login").querySelector(".primary");
  submit.disabled = true;
  $("login-error").textContent = "";
  try {
    const url = { login: "/api/login", signup: "/api/signup", reset: "/api/reset-password" }[loginMode];
    const { recoveryCode } = await postJson(url, Object.fromEntries(new FormData(e.target)));
    if (recoveryCode) {
      $("login").close();
      await showRecoveryCode(recoveryCode);
    }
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
for (const id of ["type", "status"]) {
  $(id).addEventListener("change", () => {
    loadBills({ reset: true });
    searchBills();
  });
}
$("search").addEventListener("input", () => searchBills(400)); // wait for a pause in the typing
$("more").addEventListener("click", () => searchText() ? searchBills() : loadBills());
$("version").addEventListener("change", (e) => openDocument(state.doc, e.target.value));

document.addEventListener("selectionchange", placeToolbar);
$("doc-scroll").addEventListener("scroll", placeToolbar);
addEventListener("resize", placeToolbar);
new ResizeObserver(placeToolbar).observe($("doc-scroll")); // the panels can be resized too
$("toolbar").addEventListener("pointerdown", (e) => e.preventDefault()); // keep the selection
$("toolbar").addEventListener("mousedown", (e) => e.preventDefault());
$("toolbar").addEventListener("click", (e) => {
  if (e.target.closest("button")) highlightSelection();
});
document.addEventListener("keydown", (e) => {
  if ($("toolbar").hidden || e.ctrlKey || e.metaKey || e.altKey || e.target.matches("input, textarea, select")) return;
  if (e.key.toLowerCase() === "h") {
    e.preventDefault();
    highlightSelection();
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

for (const [name, [text]] of Object.entries(STATUSES)) $("status").add(new Option(text, name));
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
if (me) {
  drawInbox();
  loadInbox();
}
loadBills({ reset: true });
let last = null;
try { last = JSON.parse(localStorage.getItem(LAST_KEY)); } catch {}
$("continue").textContent = last ? `Continue reading ${label(last)}` : "";
$("continue").hidden = !last;
$("continue").addEventListener("click", () => openDocument(last, last.version));
$("join").hidden = !!me;
$("join").addEventListener("click", () => {
  openLogin();
  setLoginMode("signup");
});
// Notable bills are links that server.py puts in the page. A plain click opens the bill without loading the page again.
$("notable").addEventListener("click", (e) => {
  const link = e.target.closest("a");
  if (!link || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  const [, , congress, type, number] = link.pathname.split("/");
  openDocument({ congress, type, number });
});
$("browse").addEventListener("click", () => {
  showPane("list");
  $("search").focus();
});
showPane("reader");
addEventListener("popstate", () => followAddress());
if (billInAddress()) followAddress(documentInPage());
