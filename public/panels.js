// The handles between the panels, for changing how wide the side panels are. This browser remembers the widths.
// It is loaded in the <head>, before the page is drawn, so that the panels do not jump to their saved widths.
{
  const KEY = "speculus:panel-widths";
  const DEFAULTS = { list: 300, notes: 340 }; // in pixels; also in style.css
  const MIN = { list: 220, notes: 240 };
  const MIN_READER = 320;
  const STEP = 20; // for the arrow keys
  const SIDES = Object.keys(DEFAULTS);
  const root = document.documentElement;
  const wanted = { ...DEFAULTS }; // what the visitor chose
  let shown = { ...DEFAULTS }; // the same, unless the window is too narrow for it

  try {
    const saved = JSON.parse(localStorage.getItem(KEY));
    for (const side of SIDES) if (Number.isFinite(saved?.[side])) wanted[side] = Math.max(MIN[side], saved[side]);
  } catch {} // storage can be blocked

  const other = (side) => side === "list" ? "notes" : "list";
  const widest = (side) => Math.max(MIN[side], innerWidth - MIN_READER - shown[other(side)]);

  /** Shows the chosen widths. If the reader would get too narrow, both side panels give up some of their spare width. */
  const draw = () => {
    const spare = wanted.list - MIN.list + wanted.notes - MIN.notes;
    const room = Math.max(0, innerWidth - MIN_READER - MIN.list - MIN.notes);
    const share = spare > room ? room / spare : 1;
    for (const side of SIDES) {
      shown[side] = Math.floor(MIN[side] + (wanted[side] - MIN[side]) * share);
      root.style.setProperty(`--${side}-width`, `${shown[side]}px`);
    }
    for (const handle of document.querySelectorAll(".resizer")) {
      const side = handle.dataset.resize;
      handle.setAttribute("aria-valuemin", MIN[side]);
      handle.setAttribute("aria-valuemax", widest(side));
      handle.setAttribute("aria-valuenow", shown[side]);
      handle.setAttribute("aria-valuetext", `${shown[side]} pixels`);
    }
  };
  const resize = (side, width) => {
    Object.assign(wanted, shown); // so that the other panel stays as it is
    wanted[side] = Math.round(Math.min(widest(side), Math.max(MIN[side], width)));
    draw();
  };
  const save = () => {
    try { localStorage.setItem(KEY, JSON.stringify(wanted)); } catch {}
  };

  draw();
  addEventListener("resize", draw);

  addEventListener("DOMContentLoaded", () => {
    for (const handle of document.querySelectorAll(".resizer")) {
      const side = handle.dataset.resize;
      const direction = side === "list" ? 1 : -1; // moving right widens the list and narrows the annotations
      let drag = null; // { from: where the pointer went down, start: the panel's width then }
      handle.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        drag = { from: e.clientX, start: shown[side] };
        handle.setPointerCapture(e.pointerId); // the pointer may leave the handle while dragging
        handle.classList.add("dragging");
      });
      handle.addEventListener("pointermove", (e) => {
        if (drag) resize(side, drag.start + direction * (e.clientX - drag.from));
      });
      handle.addEventListener("lostpointercapture", () => { // released or cancelled
        drag = null;
        handle.classList.remove("dragging");
        save();
      });
      handle.addEventListener("dblclick", () => {
        resize(side, DEFAULTS[side]);
        save();
      });
      handle.addEventListener("keydown", (e) => {
        const width = {
          ArrowLeft: shown[side] - direction * STEP,
          ArrowRight: shown[side] + direction * STEP,
          Home: MIN[side],
          End: widest(side),
        }[e.key];
        if (width === undefined || e.ctrlKey || e.metaKey || e.altKey) return;
        e.preventDefault();
        resize(side, width);
        save();
      });
    }
    draw();
  });
}
