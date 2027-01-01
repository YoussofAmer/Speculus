// Draws the reading panel's background: a creased sheet of paper with torn edges, on top of a second one.
// It is made of square pixels in a few flat colours, mixed by dithering. It is drawn to fit the panel, so the
// tears never stretch. The light and dark sheets have the same shape.
const reader = document.querySelector(".reader");
const root = document.documentElement;
const CELL = 3; // the size of one square, in CSS pixels
const LOOKS = { // dark to light: frame, second sheet in shadow, second sheet, crease, paper, bare fibres
  light: { frame: [10, 10, 10], shadow: [92, 85, 72], under: [201, 193, 174], crease: [234, 228, 213], paper: [249, 246, 238], fibre: [255, 255, 255] },
  dark: { frame: [10, 10, 10], shadow: [20, 18, 17], under: [58, 53, 49], crease: [41, 37, 34], paper: [33, 30, 28], fibre: [104, 96, 88] },
};

/** The 8 by 8 ordered dithering pattern, as thresholds between 0 and 1. */
const BAYER = (() => {
  let m = [[0]];
  while (m.length < 8) {
    const n = m.length;
    m = Array.from({ length: n * 2 }, (_, y) => Array.from({ length: n * 2 }, (_, x) => 4 * m[y % n][x % n] + [[0, 2], [3, 1]][y < n ? 0 : 1][x < n ? 0 : 1]));
  }
  return m.map((row) => row.map((v) => (v + .5) / 64));
})();

/** Random numbers from 0 to 1 that are the same every time. */
function randomFrom(seed) {
  return () => {
    let t = seed += 0x6d2b79f5;
    t = Math.imul(t ^ t >>> 15, t | 1);
    t ^= t + Math.imul(t ^ t >>> 7, t | 61);
    return ((t ^ t >>> 14) >>> 0) / 4294967296;
  };
}

/** A smooth random curve between -1 and 1. */
function curve(random) {
  const points = Array.from({ length: 512 }, () => random() * 2 - 1);
  return (x) => {
    const i = Math.floor(x), f = x - i, u = f * f * (3 - 2 * f);
    return points[i & 511] * (1 - u) + points[i + 1 & 511] * u;
  };
}

function newCanvas(width, height) {
  return Object.assign(document.createElement("canvas"), { width, height });
}

/** How far each cell is inside a torn outline, in pixels; negative is outside. */
function tornField(random, w, h, cell, inset, sway, rips = []) {
  const depths = {};
  for (const side of ["top", "right", "bottom", "left"]) {
    const large = curve(random), medium = curve(random), fine = curve(random);
    const n = side === "top" || side === "bottom" ? w : h;
    depths[side] = Float32Array.from({ length: n }, (_, i) => {
      const t = i * cell;
      let depth = inset + sway * (large(t / 95) + .5 * medium(t / 24)) + 2.4 * fine(t / 5);
      for (const [where, centre, half, deep] of rips) {
        const from = Math.abs(t - centre * n * cell) / half;
        if (where === side && from < 1) depth += deep * (1 - from * from) + 5 * (1 - from) * medium(t / 9);
      }
      return Math.max(1, depth);
    });
  }
  const field = new Float32Array(w * h);
  for (let y = 0, i = 0; y < h; y++) for (let x = 0; x < w; x++, i++) {
    field[i] = Math.min((y + .5) * cell - depths.top[x], (h - y - .5) * cell - depths.bottom[x], (x + .5) * cell - depths.left[y], (w - x - .5) * cell - depths.right[y]);
  }
  return field;
}

/** How much creases lighten or darken each cell. Each is shaded on one side and fades away from its line. */
function creases(random, w, h, cell, small) {
  const shade = new Float32Array(w * h), count = Math.round(16 + w * h * cell * cell / 22000);
  for (let n = 0; n < count; n++) {
    const place = random(); // mostly near the edges
    const cx = (place < .35 ? random() * .25 : place < .7 ? 1 - random() * .25 : random()) * w;
    const cy = (place < .7 ? random() : random() < .4 ? random() * .15 : 1 - random() * .3) * h;
    const angle = (random() - .5) * 2.2, nx = -Math.sin(angle), ny = Math.cos(angle);
    const length = (60 + random() * 190) * small / cell, wide = (18 + random() * 60) / cell;
    const strength = (random() < .62 ? -1 : .7) * (.35 + random() * .65), reach = length + wide * 3;
    for (let y = Math.max(0, Math.floor(cy - reach)); y < Math.min(h, cy + reach); y++) for (let x = Math.max(0, Math.floor(cx - reach)); x < Math.min(w, cx + reach); x++) {
      const dx = x - cx, dy = y - cy, along = (dx * ny - dy * nx) / length;
      if (along <= -1 || along >= 1) continue;
      const d = dx * nx + dy * ny;
      if (d > wide * 4 || d < 0) continue;
      shade[y * w + x] += strength * (1 - along * along) * Math.exp(-d / wide);
    }
  }
  return shade;
}

function drawPaper(canvas, width, height, look) {
  const ratio = Math.min(devicePixelRatio || 1, 2);
  const size = Math.max(1, Math.round(CELL * ratio)), cell = size / ratio; // whole screen pixels keep the squares even
  const w = Math.ceil(width / cell), h = Math.ceil(height / cell);
  const small = Math.min(1, Math.max(.6, .6 + (width - 600) / 500)); // gradual, so that nothing jumps while resizing
  // Each part has its own random numbers: a larger panel has more creases, and those must not change the tears.
  const shade = creases(randomFrom(11), w, h, cell, small);
  const back = tornField(randomFrom(12), w, h, cell, 9 * small, 5 * small);
  // Each rip is where a piece is missing: [side, centre from 0 to 1, half its width, depth].
  const front = tornField(randomFrom(13), w, h, cell, 13 * small, 6 * small, [
    ["top", .9, 120, 20], ["left", .43, 60, 16], ["right", .7, 80, 12], ["bottom", .8, 170, 24], ["bottom", .12, 80, 13],
  ].map(([side, centre, half, deep]) => [side, centre, half * small, deep * small]));

  const squares = newCanvas(w, h), sc = squares.getContext("2d"), image = sc.createImageData(w, h);
  const pixels = new Uint32Array(image.data.buffer); // a whole pixel at a time is faster; the bytes are in reverse order
  const { frame, shadow, under, crease, paper, fibre } = Object.fromEntries(Object.entries(look).map(([name, [r, g, b]]) => [name, (255 << 24 | b << 16 | g << 8 | r) >>> 0]));
  for (let y = 0, i = 0; y < h; y++) {
    for (let x = 0; x < w; x++, i++) {
      const threshold = BAYER[y & 7][x & 7], inside = front[i];
      let colour = frame;
      if (inside > 0) {
        const calm = .25 + .75 * Math.min(1, Math.abs(x / w * 2 - 1) ** 3 + (y / h * 2 - 1) ** 4); // fewer dots where people read
        if ((1 - inside / (13 * small)) * .95 > threshold) colour = fibre;
        else colour = -shade[i] * calm * .62 - .05 > threshold ? crease : paper;
      } else if (back[i] > 0) {
        colour = (1 + inside / (15 * small)) * .9 > threshold ? shadow : under; // the top sheet's shadow
      }
      pixels[i] = colour;
    }
  }
  sc.putImageData(image, 0, 0);

  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const c = canvas.getContext("2d");
  c.imageSmoothingEnabled = false;
  c.drawImage(squares, 0, 0, w * size, h * size);
}

// One canvas for each look, so that style.css can fade between them. Each is drawn when it is first needed.
const sheets = Object.fromEntries(Object.keys(LOOKS).map((name) => {
  const canvas = Object.assign(newCanvas(0, 0), { className: `paper ${name}` });
  canvas.setAttribute("aria-hidden", "true");
  return [name, { canvas, size: "" }];
}));
reader.prepend(...Object.values(sheets).map((s) => s.canvas));

function update() {
  const name = root.classList.contains("dark-reader") ? "dark" : "light";
  const width = reader.clientWidth, height = reader.clientHeight, size = `${width}x${height}x${devicePixelRatio}`;
  if (!width || !height || sheets[name].size === size) return; // hidden on narrow screens, or already drawn
  drawPaper(sheets[name].canvas, width, height, LOOKS[name]);
  sheets[name].size = size;
  reader.classList.add("on-paper");
}

new ResizeObserver(update).observe(reader); // at most once per frame, before it is shown, so the paper follows a resize live
new MutationObserver(update).observe(root, { attributeFilter: ["class"] });
update();
