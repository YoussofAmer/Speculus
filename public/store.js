// Annotation storage. Annotations live in the server's database; this module keeps
// a copy in memory so the page can read them instantly, and saves changes behind it.
//
// Annotation: { id, doc: {congress, type, number, title}, version,
//               start, end, quote, note,
//               status: "draft" | "published" | "hidden", createdAt,
//               sources: [{url, title}], locked }
// The server adds votes (up minus down), upvotes (how many from each party: {blue, purple, red}), comments (how many) and editedAt (null if unchanged since it was public), and ignores changes to them.
// Other people's public annotations also have score: {blue, purple, red} and myVote,
// and never say who wrote them.
// start/end are character offsets into that version's text.
const URL_BASE = "/api/annotations";
const OLD_KEY = "congress-reader:annotations"; // where notes lived before the database
const IMPORTED_KEY = "congress-reader:imported";
const SAVE_DELAY = 400;
const RETRY_DELAY = 5000;

let items = []; // the logged-in user's own
let others = []; // public ones for the open document
let revision = 0; // changes whenever items or their saved state may have changed
const unsaved = new Set(); // ids to send; an id missing from items means "delete it"
let sending = null;
let timer;
let failing = false;
let editListener = () => {};
let problemListener = () => {};
const savedStatus = new Map(); // id -> status on the server
const problems = new Map(); // id -> why the words of a public note were not saved
const tabs = new BroadcastChannel("congress-reader:annotations");

async function request(url, options) {
  const response = await fetch(url, options);
  if (response.ok) return response.json();
  const data = await response.json().catch(() => ({}));
  const error = new Error(data.error ?? "Something went wrong.");
  error.wording = data.code === "wording"; // the words must change before this can be public
  error.loggedOut = response.status === 401;
  error.rejected = response.status >= 400 && response.status < 500 && !error.loggedOut; // retrying will not help
  throw error;
}

function send(id) {
  const url = `${URL_BASE}/${encodeURIComponent(id)}`;
  const item = items.find((a) => a.id === id);
  if (!item) return request(url, { method: "DELETE", keepalive: true });
  const body = JSON.stringify(item);
  // keepalive lets a save finish after the page closes, but browsers cap its size at 64 KB.
  return request(url, { method: "PUT", headers: { "Content-Type": "application/json" }, body, keepalive: body.length < 20000 });
}

function changed(id) {
  revision++;
  unsaved.add(id);
  schedule(SAVE_DELAY);
}

function schedule(delay) {
  clearTimeout(timer);
  timer = setTimeout(flush, delay);
}

async function flush() {
  if (sending) return schedule(SAVE_DELAY);
  try {
    for (const id of [...unsaved]) {
      unsaved.delete(id);
      sending = id;
      try {
        const status = items.find((a) => a.id === id)?.status;
        const { editedAt } = await send(id);
        savedStatus.set(id, status);
        const item = items.find((a) => a.id === id);
        // The private save after a refused publication keeps its message, until the note changes.
        if (status === "published" && problems.delete(id) && item) problemListener(item, false);
        if (item && editedAt) {
          item.editedAt = editedAt;
          editListener(item);
        }
      } catch (error) {
        if (error.wording) {
          refuseWords(id, error.message);
          continue;
        }
        if (!error.rejected) unsaved.add(id);
        throw error;
      } finally {
        sending = null;
        revision++;
      }
    }
    failing = false;
    tabs.postMessage("changed");
  } catch (error) {
    if (unsaved.size) schedule(RETRY_DELAY);
    if (error.rejected) {
      alert(`An annotation could not be saved: ${error.message}`);
    } else if (!failing) {
      failing = true;
      alert(error.loggedOut
        ? "You have been logged out, so your changes are not being saved. Keep this page open and log in again in another tab."
        : "Your annotations are not being saved. Check that server.py is running and keep this page open; it will keep trying.");
    }
  }
}

/** The server did not accept the words of a public note. If it was only now being published, it stays private. */
function refuseWords(id, message) {
  const item = items.find((a) => a.id === id);
  if (!item) return;
  const publishing = item.status === "published" && savedStatus.get(id) !== "published";
  problems.set(id, publishing ? `Still private. ${message}`
    : `Not saved. ${message}${savedStatus.get(id) === "published" ? " Readers still see the last version." : ""}`);
  if (publishing) {
    item.status = "draft";
    unsaved.add(id); // the private note itself is fine
    schedule(SAVE_DELAY);
  }
  problemListener(item, publishing);
}

/** Reads everything from the server, keeping local changes that are not saved yet. */
export async function refresh() {
  let saved, before;
  do {
    before = revision;
    saved = await request(URL_BASE);
  } while (before !== revision);
  for (const a of saved) savedStatus.set(a.id, a.status);
  const isLocal = (a) => unsaved.has(a.id) || a.id === sending;
  items = [...saved.filter((a) => !isLocal(a)), ...items.filter(isLocal)];
}

/** Copies notes from this browser's old storage once. The old copy is left in place. */
async function importOld() {
  let old;
  try {
    if (localStorage.getItem(IMPORTED_KEY)) return;
    old = JSON.parse(localStorage.getItem(OLD_KEY)) ?? [];
  } catch {
    return;
  }
  const known = new Set(items.map((a) => a.id));
  let rejected = 0;
  for (const a of old) {
    if (known.has(a.id)) continue;
    items.push({ sources: [], locked: false, votes: 0, upvotes: { blue: 0, purple: 0, red: 0 }, comments: 0, ...a });
    try {
      await send(a.id);
    } catch (error) {
      items.pop();
      if (!error.rejected) throw error; // try the import again on the next visit
      rejected++;
    }
  }
  try { localStorage.setItem(IMPORTED_KEY, new Date().toISOString()); } catch {}
  if (rejected) alert(`${rejected} older annotation(s) could not be imported. They are still in this browser's storage.`);
}

/** Call once after login, before anything else. */
export async function init() {
  await refresh();
  await importOld();
}

/** Sends anything waiting. Returns false if some changes could not be saved. */
export async function settle() {
  for (let i = 0; i < 50 && (unsaved.size || sending) && !failing; i++) {
    if (sending) await new Promise((resolve) => setTimeout(resolve, 100));
    else await flush();
  }
  return !unsaved.size && !sending;
}

export async function loadPublic(version) {
  const loaded = version ? await request(`${URL_BASE}?${new URLSearchParams({ version })}`) : [];
  loaded.sort((a, b) => b.votes - a.votes || a.start - b.start);
  return () => { others = loaded; }; // the caller applies it if the document is still open
}

export async function vote(id, value) {
  const target = others.find((a) => a.id === id);
  await request(`/api/votes/${encodeURIComponent(id)}`,
    { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ value }) });
  // The same author can have several notes here, so read all the scores again.
  if (!target) return;
  const order = new Map(others.map((a, i) => [a.id, i]));
  (await loadPublic(target.version))();
  // Keep the order until the document is opened again, so notes do not jump away from the pointer.
  others.sort((a, b) => (order.get(a.id) ?? order.size) - (order.get(b.id) ?? order.size));
}

const byPosition = (list, version) => list.filter((a) => a.version === version).sort((a, b) => a.start - b.start);
export const all = () => items;
export const forVersion = (version) => byPosition(items, version);
/** Notes in this page that you reported, until it is loaded again. */
export function markReported(id) {
  others = others.map((a) => (a.id === id ? { ...a, reported: true } : a));
}
export const publicFor = (version) => byPosition(others, version);
export const rankedFor = (version) => others.filter((a) => a.version === version); // most votes first

export function add(data) {
  const annotation = { id: Date.now().toString(36) + Math.random().toString(36).slice(2), note: "", status: "draft", sources: [], locked: false, votes: 0, upvotes: { blue: 0, purple: 0, red: 0 }, comments: 0, createdAt: new Date().toISOString(), ...data };
  items.push(annotation);
  changed(annotation.id);
  return annotation;
}

export function update(id, changes) {
  const item = items.find((a) => a.id === id);
  if (item?.status !== "published" && problems.delete(id)) problemListener(item, false);
  items = items.map((a) => (a.id === id ? { ...a, ...changes } : a));
  changed(id);
}

export function remove(id) {
  items = items.filter((a) => a.id !== id);
  changed(id);
}

/** Calls back with one of your notes after the server has marked it as edited. */
export function onEdited(callback) {
  editListener = callback;
}

/** Why the last change to a note was not saved, or undefined. */
export const problemWith = (id) => problems.get(id);

/** Calls back with one of your notes when that changes, and whether its status went back to private. */
export function onProblem(callback) {
  problemListener = callback;
}

// Keep other open tabs in step.
export function onExternalChange(callback) {
  tabs.addEventListener("message", (event) => event.data === "changed" && refresh().then(callback, () => {}));
}

// Send whatever is waiting when the page closes, and warn first if saving is failing.
addEventListener("pagehide", () => { for (const id of unsaved) send(id).catch(() => {}); });
addEventListener("beforeunload", (event) => { if (failing && unsaved.size) event.preventDefault(); });
