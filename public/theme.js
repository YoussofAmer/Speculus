// The switch that makes the reading panel light (left) or dark (right). This browser remembers the choice.
// It is loaded in the <head>, before the page is drawn, so that a dark panel does not flash white first.
{
  const KEY = "speculus:dark-reader";
  const TRAVEL = 24; // how far the knob moves, in pixels; also in style.css
  const root = document.documentElement;
  const isDark = () => root.classList.contains("dark-reader");
  try { root.classList.toggle("dark-reader", localStorage.getItem(KEY) === "1"); } catch {} // storage can be blocked

  addEventListener("DOMContentLoaded", () => {
    const switches = document.querySelectorAll(".reader-theme");
    const draw = () => {
      for (const s of switches) s.setAttribute("aria-checked", isDark());
    };
    const setDark = (dark, used) => {
      if (dark === isDark()) return;
      root.classList.toggle("dark-reader", dark);
      try { localStorage.setItem(KEY, dark ? "1" : "0"); } catch {}
      draw();
      used.classList.remove("changed");
      void used.offsetWidth; // lets the ring play again
      used.classList.add("changed");
    };

    for (const s of switches) {
      let drag = null; // { from: where the pointer went down, start and at: the knob's position, moved }
      const position = (e) => Math.min(TRAVEL, Math.max(0, drag.start + e.clientX - drag.from));
      const stop = () => {
        s.classList.remove("dragging");
        s.style.removeProperty("--x");
      };
      s.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        const start = isDark() ? TRAVEL : 0;
        drag = { from: e.clientX, start, at: start, moved: false, active: true };
        s.setPointerCapture(e.pointerId); // the pointer may leave the switch while dragging
      });
      s.addEventListener("pointermove", (e) => {
        if (!drag?.active || (!drag.moved && Math.abs(e.clientX - drag.from) < 4)) return; // a shaky click is still a click
        drag.moved = true;
        drag.at = position(e);
        s.classList.add("dragging");
        s.style.setProperty("--x", `${drag.at}px`);
      });
      s.addEventListener("pointerup", () => {
        if (!drag?.active) return;
        drag.active = false;
        stop();
        if (drag.moved) setDark(drag.at > TRAVEL / 2, s);
      });
      s.addEventListener("pointercancel", () => {
        drag = null;
        stop();
      });
      s.addEventListener("click", (e) => {
        if (e.detail && drag?.moved) return; // the click that ends a drag; the keyboard's have no detail
        setDark(!isDark(), s);
      });
      s.addEventListener("animationend", () => s.classList.remove("changed"));
    }
    draw();
  });
}
