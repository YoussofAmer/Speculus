// Annotation storage. Uses localStorage; to sync with a backend, replace the
// bodies of load() and save() and keep the exported functions the same.
//
// Annotation: { id, doc: {congress, type, number, title}, version,
//               start, end, quote, color: "red" | "blue", note, createdAt }
// start/end are character offsets into that version's text.
const KEY = "congress-reader:annotations";
let items = load();

function load() {
  try {
    return JSON.parse(localStorage.getItem(KEY)) ?? [];
  } catch {
    return [];
  }
}

function save() {
  try {
    localStorage.setItem(KEY, JSON.stringify(items));
  } catch {
    alert("This annotation could not be saved: browser storage is full or blocked.");
  }
}

export const all = () => items;
export const forVersion = (version) =>
  items.filter((a) => a.version === version).sort((a, b) => a.start - b.start);

export function add(data) {
  const annotation = { id: Date.now().toString(36) + Math.random().toString(36).slice(2), note: "", createdAt: new Date().toISOString(), ...data };
  items.push(annotation);
  save();
  return annotation;
}

export function update(id, changes) {
  items = items.map((a) => (a.id === id ? { ...a, ...changes } : a));
  save();
}

export function remove(id) {
  items = items.filter((a) => a.id !== id);
  save();
}

// Keep other open tabs in step.
export function onExternalChange(callback) {
  addEventListener("storage", (event) => {
    if (event.key === KEY || event.key === null) {
      items = load();
      callback();
    }
  });
}
