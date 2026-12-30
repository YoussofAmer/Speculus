// Draws the reading panel's background: a creased sheet of paper with torn edges, on top of a second one.
// It is drawn to fit the panel, so the tears never stretch. The light and dark sheets have the same shape.
const reader = document.querySelector(".reader");
const root = document.documentElement;
const SCALE = 2; // creases are soft, so they are worked out at half size, which is four times as fast
const LOOKS = {
  light: { paper: [249, 246, 238], under: "rgb(60 50 35 / .13)", back: "#e9e5da", creases: 17, grain: 9, shadow: .6, fibres: [[10, "rgb(255 255 255 / .3)"], [5, "rgb(255 255 255 / .9)"]] },
  dark: { paper: [33, 30, 28], under: "rgb(0 0 0 / .3)", back: "#2a2725", creases: 7, grain: 6, shadow: .85, fibres: [[9, "rgb(255 245 235 / .05)"], [4, "rgb(255 245 235 / .16)"]] },
};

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

function creasedPaper(random, width, height, small, look) {
  const w = Math.ceil(width / SCALE), h = Math.ceil(height / SCALE);
  const shade = new Float32Array(w * h);
  const count = Math.round(16 + width * height / 22000);
  for (let n = 0; n < count; n++) { // each crease is darker or lighter on one side and fades away from its line
    const place = random(); // mostly near the edges
    const cx = (place < .35 ? random() * .25 : place < .7 ? 1 - random() * .25 : random()) * w;
    const cy = (place < .7 ? random() : random() < .4 ? random() * .15 : 1 - random() * .3) * h;
    const angle = (random() - .5) * 2.2, nx = -Math.sin(angle), ny = Math.cos(angle);
    const length = (60 + random() * 190) * small / SCALE, wide = (18 + random() * 60) / SCALE;
    const strength = (random() < .62 ? -1 : .7) * (.35 + random() * .65);
    const reach = length + wide * 3;
    for (let y = Math.max(0, Math.floor(cy - reach)); y < Math.min(h, cy + reach); y++) {
      for (let x = Math.max(0, Math.floor(cx - reach)); x < Math.min(w, cx + reach); x++) {
        const dx = x - cx, dy = y - cy, along = (dx * ny - dy * nx) / length;
        if (along <= -1 || along >= 1) continue;
        const d = dx * nx + dy * ny + Math.sin(along * 4 + n) * 5 / SCALE;
        if (d > wide * 4 || d < -10) continue; // too faint to see
        shade[y * w + x] += strength * (1 - along * along) * (d > 0 ? Math.exp(-d / wide) : -.45 * Math.exp(d * SCALE / 5));
      }
    }
  }
  const canvas = newCanvas(w, h), c = canvas.getContext("2d"), image = c.createImageData(w, h);
  for (let y = 0, i = 0; y < h; y++) {
    for (let x = 0; x < w; x++, i++) {
      const edge = .3 + .7 * Math.min(1, Math.abs(x / w * 2 - 1) ** 3 + (y / h * 2 - 1) ** 4); // calm where people read
      const v = Math.max(-1.15, Math.min(.6, shade[i])) * edge * look.creases;
      for (let k = 0; k < 3; k++) image.data[i * 4 + k] = look.paper[k] + v;
      image.data[i * 4 + 3] = 255;
    }
  }
  c.putImageData(image, 0, 0);
  return canvas;
}

/** A small tile of black and white specks. */
function grainTile(random, amount) {
  const tile = newCanvas(160, 160), c = tile.getContext("2d"), image = c.createImageData(160, 160);
  for (let i = 0; i < image.data.length; i += 4) {
    image.data.fill(random() < .5 ? 0 : 255, i, i + 3);
    image.data[i + 3] = random() * amount;
  }
  c.putImageData(image, 0, 0);
  return tile;
}

/** A torn outline. Each rip is where a piece is missing: [side, centre from 0 to 1, half its width, depth]. */
function tornOutline(random, width, height, inset, sway, rips = []) {
  const points = [];
  for (const side of ["top", "right", "bottom", "left"]) {
    const large = curve(random), medium = curve(random), fine = curve(random);
    const length = side === "top" || side === "bottom" ? width : height;
    const edge = [];
    for (let t = inset; t <= length - inset; t += 1.5) {
      let depth = inset + sway * (large(t / 95) + .5 * medium(t / 24)) + 1.6 * fine(t / 3.2);
      for (const [where, centre, half, deep] of rips) {
        const from = Math.abs(t - centre * length) / half;
        if (where === side && from < 1) depth += deep * (1 - from * from) + 5 * (1 - from) * medium(t / 9);
      }
      depth = Math.max(1, depth);
      edge.push(side === "top" ? [t, depth] : side === "bottom" ? [t, height - depth] : side === "left" ? [depth, t] : [width - depth, t]);
    }
    points.push(...(side === "bottom" || side === "left" ? edge.reverse() : edge));
  }
  const path = new Path2D();
  for (const [x, y] of points) path.lineTo(x, y);
  path.closePath();
  return path;
}

function drawPaper(canvas, width, height, look) {
  const ratio = Math.min(devicePixelRatio || 1, 2);
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const c = canvas.getContext("2d"), random = randomFrom(11), small = width < 600 ? .6 : 1;
  c.scale(ratio, ratio);
  c.lineJoin = "round";
  const paper = creasedPaper(random, width, height, small, look);
  const grain = c.createPattern(grainTile(random, look.grain), "repeat");
  const sheet = (path, tint) => {
    c.save(); // the shadow on whatever is below
    Object.assign(c, { shadowColor: `rgb(0 0 0 / ${look.shadow})`, shadowBlur: 11 * ratio, shadowOffsetX: ratio, shadowOffsetY: 4 * ratio, fillStyle: look.back });
    c.fill(path);
    c.restore();
    c.save();
    c.clip(path);
    c.drawImage(paper, 0, 0, width, height);
    for (const fill of [grain, tint]) {
      if (!fill) continue;
      c.fillStyle = fill;
      c.fillRect(0, 0, width, height);
    }
    for (const [lineWidth, strokeStyle] of look.fibres) { // the bare fibres along a tear
      Object.assign(c, { lineWidth, strokeStyle });
      c.stroke(path);
    }
    c.restore();
  };
  sheet(tornOutline(random, width, height, 9 * small, 5 * small), look.under);
  sheet(tornOutline(random, width, height, 12 * small, 6 * small, [
    ["top", .9, 120, 20], ["left", .43, 60, 16], ["right", .7, 80, 12], ["bottom", .8, 170, 24], ["bottom", .12, 80, 13],
  ].map(([side, centre, half, deep]) => [side, centre, half * small, deep * small])));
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

let timer;
new ResizeObserver(() => {
  clearTimeout(timer);
  timer = setTimeout(update, reader.classList.contains("on-paper") ? 120 : 0); // wait until resizing stops
}).observe(reader);
new MutationObserver(update).observe(root, { attributeFilter: ["class"] });
update();
