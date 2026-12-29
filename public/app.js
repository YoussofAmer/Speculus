import * as store from "./store.js";
import { marksFor, render, selectionOffsets } from "./highlights.js";

const $ = (id) => document.getElementById(id);
const LAST_KEY = "congress-reader:last";
const TYPE_LABELS = {
  hr: "H.R.", s: "S.", hjres: "H.J.Res.", sjres: "S.J.Res.",
  hconres: "H.Con.Res.", sconres: "S.Con.Res.", hres: "H.Res.", sres: "S.Res.",
};

const state = { bills: [], categories: [], open: new Set(), nextOffset: 0, total: 0, doc: null, openKey: null, scope: "document", activeId: null };
let me = null; // the logged-in user; the page reloads when this changes
let listRequest = 0;
let docRequest = 0;

const label = (d) => `${TYPE_LABELS[d.type] ?? d.type} ${d.number}`;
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
  if (reset) {
    Object.assign(state, { bills: [], nextOffset: 0, total: 0 });
    renderBills();
  }
  $("more").hidden = true;
  $("list-status").textContent = "Loading documents…";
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
    $("more").textContent = "Load more";
    renderBills();
  } catch (error) {
    if (request !== listRequest) return;
    $("list-status").textContent = error.message;
    $("more").textContent = "Try again";
    $("more").hidden = false;
  }
}

function renderBills() {
  const query = $("filter").value.trim().toLowerCase();
  const squash = (s) => s.toLowerCase().replace(/[\s.]/g, "");
  const shown = state.bills.filter((b) =>
    !query || b.title.toLowerCase().includes(query) || squash(label(b)).includes(squash(query))
      || b.category.some((name) => name.toLowerCase().includes(query)));
  const groups = new Map(); // main category -> subcategory -> bills
  for (const [main, sub] of state.categories) {
    const bills = shown.filter((b) => b.category[0] === main && b.category[1] === sub);
    if (!bills.length) continue;
    if (!groups.has(main)) groups.set(main, new Map());
    groups.get(main).set(sub, bills);
  }
  $("bills").replaceChildren(...[...groups].map(([main, subs]) =>
    section("main", main, [...subs.values()].flat().length, !!query,
      ...[...subs].map(([sub, bills]) => section("sub", sub, bills.length, !!query, billList(bills))))));
  markOpenBill();
  $("list-status").textContent = !state.bills.length ? "No documents found."
    : !shown.length ? "No loaded documents match. Load more or change the filter."
    : `${shown.length.toLocaleString()} shown of ${state.total.toLocaleString()}. Load more to fill the categories.`;
  $("more").hidden = state.nextOffset >= state.total;
}

/** A collapsible heading. It starts closed, stays as you left it between renders, and opens while filtering. */
function section(level, name, count, filtering, ...children) {
  const heading = el(level === "main" ? "h3" : "h4", { textContent: name });
  const summary = el("summary", {}, heading, el("span", { className: "count", textContent: count }));
  const details = el("details", { className: level, open: filtering || state.open.has(name) }, summary, ...children);
  summary.addEventListener("click", () => { // runs before the section opens or closes
    if (!filtering) state.open[details.open ? "delete" : "add"](name);
  });
  return details;
}

function billList(bills) {
  return el("ul", {}, ...bills.map((bill) => {
    const button = el("button", { type: "button" },
      el("span", { className: "bill-label", textContent: label(bill) }),
      el("span", { className: "bill-title", textContent: bill.title }),
      el("span", { className: "bill-action", textContent: [bill.action.actionDate, bill.action.text].filter(Boolean).join(" · ") }));
    button.dataset.key = docKey(bill);
    button.addEventListener("click", () => openDocument(bill));
    return el("li", {}, button);
  }));
}

function markOpenBill() {
  for (const b of $("bills").querySelectorAll("button")) b.setAttribute("aria-current", b.dataset.key === state.openKey);
}

// ---------- Middle: reader ----------

async function openDocument(bill, version, focusId) {
  const request = ++docRequest;
  state.doc = null;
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
    loadPublicNotes(request);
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
  renderAnnotations();
}

function renderHighlights() {
  if (!state.doc?.text) return;
  render($("doc-text"), state.doc.text,
    [...store.forVersion(state.doc.version), ...store.publicFor(state.doc.version)]);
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

$("congress").addEventListener("change", () => loadBills({ reset: true }));
$("type").addEventListener("change", () => loadBills({ reset: true }));
$("filter").addEventListener("input", () => { if (state.bills.length) renderBills(); });
$("more").addEventListener("click", () => loadBills());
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
  const mark = e.target.closest("mark");
  if (!mark || !getSelection().isCollapsed) return;
  state.activeId = mark.dataset.ids.split(" ")[0];
  markActive();
  focusNote(state.activeId);
});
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
