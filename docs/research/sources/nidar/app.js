"use strict";
/* NIDAR AirMouse GCS UI: arena map, camera, mission status, survivors, events and flights. */

const $ = (id) => document.getElementById(id);
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const TOK = {};

const MISSION_LIMIT = 1800; // 30:00 in seconds
const ARENA_COLS = 15;
const ARENA_ROWS = 15;

const S = {
  mode: "live",                 // live | replay
  live: freshLive(),
  replay: null,                 // { flight, idx, playing, speed, playT, wall, events, survOrder }
  status: null,
  arena: { origin_x: 0, origin_y: 0, exit_x: 0.5, exit_y: 0, exit_cell: "A1", size_m: 15 },
  mav: null,
  mavMsgs: [],
  mavParams: {},
  mavParamsTotal: 0,
  mavParamsFetching: false,
  mapView: { zoom: 1, panX: 0, panY: 0 },
  cursor: null,
  dirty: true,
  showLidar: true,
  deploy: null,
  deployBusy: false,
  deployLogs: [],
};

function freshLive() {
  return {
    telem: null,
    source: null,
    sender: null,
    track: [],
    survOrder: new Map(),
    map: null,
    explored: 0,
    camAt: 0,
    camUrl: null,
    camTimestamps: [],
    camFps: 0,
    scan: null,
    scanAt: 0,
    events: [],
    lastState: null,
    exitSeen: false,
    maxStep: -1,
    linkUp: false,
    linkLost: false,
  };
}

/* ---------- helpers ---------- */
const fmtT = (t) => {
  if (t == null || !Number.isFinite(t)) return "--";
  const v = Math.max(0, t);
  const m = Math.floor(v / 60), s = Math.floor(v % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
};
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const wrap360 = (deg) => ((deg % 360) + 360) % 360;
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
));
const b64bytes = (b64) => {
  const s = atob(b64);
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
};
function parseHex(v) {
  let h = String(v || "").trim();
  if (h.startsWith("#")) {
    h = h.slice(1);
    if (h.length === 3) h = h.split("").map((x) => x + x).join("");
    const n = parseInt(h, 16);
    if (Number.isFinite(n)) return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  const m = h.match(/(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/);
  return m ? [+m[1], +m[2], +m[3]] : [0, 0, 0];
}

const TOKEN_KEYS = [
  "--font", "--mono", "--bg", "--panel", "--panel-2", "--text", "--muted", "--faint",
  "--accent", "--drone", "--track", "--goal", "--fence", "--grid", "--grid-2",
  "--map-unknown", "--map-free", "--map-wall", "--marker-ink", "--lidar",
];
function loadTokens() {
  TOKEN_KEYS.forEach((k) => (TOK[k] = css(k)));
  TOK.rgbUnknown = parseHex(TOK["--map-unknown"]);
  TOK.rgbFree = parseHex(TOK["--map-free"]);
  TOK.rgbWall = parseHex(TOK["--map-wall"]);
  mapSig = null;
}

// Panels redraw on every incoming message (15-20 per second). Rewriting innerHTML each time
// resets hover, text selection and scroll and swallows clicks, so these panels assign to
// htmlIfChanged, which only touches the DOM when the markup actually changed.
Object.defineProperty(HTMLElement.prototype, "htmlIfChanged", {
  set(html) { if (this._html !== html) { this.innerHTML = html; this._html = html; } },
});

function toast(msg, action, onAction) {
  const el = $("toast");
  el.innerHTML = "";
  el.append(msg);
  if (action) {
    const b = document.createElement("button");
    b.className = "ghost sm";
    b.style.marginLeft = "12px";
    b.textContent = action;
    b.onclick = () => { el.hidden = true; onAction(); };
    el.append(b);
  }
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (el.hidden = true), action ? 8000 : 3500);
}

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}),
  });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}

function fitCanvas(c) {
  const dpr = window.devicePixelRatio || 1;
  const r = c.getBoundingClientRect();
  const w = Math.max(1, Math.round(r.width * dpr)), h = Math.max(1, Math.round(r.height * dpr));
  if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  const ctx = c.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, w: r.width, h: r.height };
}

/* ---------- arena / frames ---------- */
function arenaBox() {
  const size = Number(S.arena.size_m) || 15;
  return {
    x0: Number(S.arena.origin_x) || 0,
    y0: Number(S.arena.origin_y) || 0,
    size,
  };
}
function cellOf(x, y) {
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  const a = arenaBox();
  const col = Math.floor((x - a.x0) / 1);
  const row = Math.floor((y - a.y0) / 1);
  if (col < 0 || col >= ARENA_COLS || row < 0 || row >= ARENA_ROWS) return null;
  return String.fromCharCode(65 + col) + (row + 1);
}
function survivorCell(s) {
  if (!s) return "";
  return s.cell || cellOf(s.x, s.y) || "";
}
function currentFrame() {
  if (S.mode === "replay" && S.replay) {
    const fr = S.replay.flight.frames;
    return fr[S.replay.idx] || null;
  }
  return S.live.telem;
}
function lastT() {
  const f = S.live.telem;
  return f && Number.isFinite(f.t) ? f.t : 0;
}

/* ---------- map view transform ---------- */
const MARGIN_M = 1.0;

function mapGeom(w, h) {
  const box = arenaBox();
  const span = box.size + 2 * MARGIN_M;
  const fit = Math.min(w / span, h / span);
  const v = S.mapView;
  const s = fit * v.zoom;
  const cx = w / 2, cy = h / 2;
  const acx = box.x0 + box.size / 2, acy = box.y0 + box.size / 2;
  return {
    box, fit, s, cx, cy, acx, acy,
    X: (x) => cx + (x - acx) * s + v.panX,
    Y: (y) => cy - (y - acy) * s + v.panY,
  };
}

function resetMapFit() {
  S.mapView.zoom = 1;
  S.mapView.panX = 0;
  S.mapView.panY = 0;
  S.dirty = true;
}

function zoomAt(mx, my, factor) {
  const c = $("map");
  const r = c.getBoundingClientRect();
  const g = mapGeom(r.width, r.height);
  const v = S.mapView;
  const wx = g.acx + (mx - g.cx - v.panX) / g.s;
  const wy = g.acy - (my - g.cy - v.panY) / g.s;
  v.zoom = clamp(v.zoom * factor, 0.55, 10);
  const s = g.fit * v.zoom;
  v.panX = mx - g.cx - (wx - g.acx) * s;
  v.panY = my - g.cy + (wy - g.acy) * s;
  S.dirty = true;
}

/* ---------- occupancy map ---------- */
let mapCanvas = document.createElement("canvas");
let mapSig = null;
let mapPending = null;
let mapBusy = false;
let mapGen = 0;

function mapImage(m) {
  if (mapSig === m) return mapCanvas;
  mapCanvas.width = m.width;
  mapCanvas.height = m.height;
  const ctx = mapCanvas.getContext("2d");
  const img = ctx.createImageData(m.width, m.height);
  const unk = TOK.rgbUnknown, free = TOK.rgbFree, wall = TOK.rgbWall;
  for (let i = 0; i < m.cells.length; i++) {
    const c = m.cells[i];
    const rgb = c === 1 ? free : c === 2 ? wall : unk;
    const j = Math.floor(i / m.width);
    const col = i - j * m.width;
    const o = ((m.height - 1 - j) * m.width + col) * 4;
    img.data[o] = rgb[0];
    img.data[o + 1] = rgb[1];
    img.data[o + 2] = rgb[2];
    img.data[o + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  mapSig = m;
  return mapCanvas;
}

function exploredCells(m, arena) {
  const known = new Int32Array(ARENA_COLS * ARENA_ROWS);
  const total = new Int32Array(ARENA_COLS * ARENA_ROWS);
  const res = m.resolution, ox = m.origin_x, oy = m.origin_y;
  for (let j = 0; j < m.height; j++) {
    const cy = oy + (j + 0.5) * res;
    const row = Math.floor((cy - arena.origin_y) / 1);
    if (row < 0 || row >= ARENA_ROWS) continue;
    const base = row * ARENA_COLS;
    for (let i = 0; i < m.width; i++) {
      const cx = ox + (i + 0.5) * res;
      const col = Math.floor((cx - arena.origin_x) / 1);
      if (col < 0 || col >= ARENA_COLS) continue;
      const k = base + col;
      total[k] += 1;
      if (m.cells[j * m.width + i] !== 0) known[k] += 1;
    }
  }
  let n = 0;
  for (let k = 0; k < known.length; k++) {
    if (total[k] && known[k] / total[k] >= 0.30) n++;
  }
  return n;
}

async function inflate(bytes) {
  const ds = new DecompressionStream("deflate");
  const stream = new Blob([bytes]).stream().pipeThrough(ds);
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

function onMap(d) {
  mapPending = d;
  if (!mapBusy) pumpMap();
}
async function pumpMap() {
  mapBusy = true;
  while (mapPending) {
    const d = mapPending;
    mapPending = null;
    const gen = mapGen;
    const into = d.into || S.live;
    try {
      const cells = await inflate(b64bytes(d.zlib));
      if (gen !== mapGen) continue;
      if (cells.length !== d.width * d.height) continue;
      into.map = {
        width: d.width, height: d.height, resolution: d.resolution,
        origin_x: d.origin_x, origin_y: d.origin_y, cells,
      };
      into.explored = exploredCells(into.map, S.arena);
      mapSig = null;
      S.dirty = true;
    } catch (e) { /* keep the previous map */ }
  }
  mapBusy = false;
}

/* ---------- map drawing ---------- */
function drawExitMarker(ctx, g, ex, ey) {
  ctx.save();
  ctx.strokeStyle = TOK["--text"];
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(ex, ey - 6); ctx.lineTo(ex + 6, ey); ctx.lineTo(ex, ey + 6); ctx.lineTo(ex - 6, ey);
  ctx.closePath();
  ctx.stroke();
  ctx.fillStyle = TOK["--text"];
  ctx.font = "10px " + TOK["--mono"];
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  const lx = Number.isFinite(S.arena.exit_x) ? S.arena.exit_x - 0.61 / 2 : 0.195;
  // Left of the arena, level with the launch square: clear of the row numbers (above)
  // and the column letters (to the right), at every zoom.
  ctx.textAlign = "right";
  ctx.fillText("LAUNCH · ENTRY / EXIT", g.X(lx) - 6, g.Y(-0.305));
  ctx.restore();
}

function drawLaunchArea(ctx, g) {
  const lx = Number.isFinite(S.arena.exit_x) ? S.arena.exit_x - 0.61 / 2 : 0.195;
  const px = g.X(lx);
  const py = g.Y(0.0);
  const pw = 0.61 * g.s;
  const ph = 0.61 * g.s;
  ctx.save();
  ctx.strokeStyle = TOK["--fence"];
  ctx.lineWidth = 1.5;
  ctx.strokeRect(px, py, pw, ph);
  ctx.fillStyle = TOK["--muted"];
  ctx.font = "700 9px " + TOK["--mono"];
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  // labelled together with the entry/exit marker (drawExitMarker)
  ctx.restore();
}

function drawMap() {
  const c = $("map");
  const { ctx, w, h } = fitCanvas(c);
  ctx.clearRect(0, 0, w, h);
  const g = mapGeom(w, h);
  const live = S.mode === "live";
  const m = live ? S.live.map : (S.replayView && S.replayView.map);

  if (m) {
    const mw = m.width * m.resolution;
    const mh = m.height * m.resolution;
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(mapImage(m), g.X(m.origin_x), g.Y(m.origin_y + mh), mw * g.s, mh * g.s);
  } else {
    ctx.fillStyle = TOK["--map-unknown"];
    ctx.fillRect(g.X(g.box.x0), g.Y(g.box.y0 + g.box.size), g.box.size * g.s, g.box.size * g.s);
  }

  // 1 m reference grid, stronger every 5 m
  ctx.lineWidth = 1;
  for (let i = 0; i <= g.box.size; i++) {
    ctx.strokeStyle = i % 5 === 0 ? TOK["--grid-2"] : TOK["--grid"];
    const x = g.X(g.box.x0 + i);
    ctx.beginPath(); ctx.moveTo(x, g.Y(g.box.y0)); ctx.lineTo(x, g.Y(g.box.y0 + g.box.size)); ctx.stroke();
    const y = g.Y(g.box.y0 + i);
    ctx.beginPath(); ctx.moveTo(g.X(g.box.x0), y); ctx.lineTo(g.X(g.box.x0 + g.box.size), y); ctx.stroke();
  }

  // column letters A..O and row numbers 1..15
  ctx.font = "10px " + TOK["--mono"];
  ctx.fillStyle = TOK["--muted"];
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (let i = 0; i < ARENA_COLS; i++) {
    ctx.fillText(String.fromCharCode(65 + i), g.X(g.box.x0 + i + 0.5), g.Y(-0.75));
  }
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let j = 0; j < ARENA_ROWS; j++) {
    ctx.fillText(String(j + 1), g.X(g.box.x0) - 6, g.Y(g.box.y0 + j + 0.5));
  }

  // geofence boundary
  ctx.strokeStyle = TOK["--fence"];
  ctx.lineWidth = 2;
  ctx.strokeRect(g.X(g.box.x0), g.Y(g.box.y0 + g.box.size), g.box.size * g.s, g.box.size * g.s);

  // launch area (0.61 m x 0.61 m just outside arena below cell A1)
  drawLaunchArea(ctx, g);

  // entry / exit point
  if (Number.isFinite(S.arena.exit_x) && Number.isFinite(S.arena.exit_y)) {
    drawExitMarker(ctx, g, g.X(S.arena.exit_x), g.Y(S.arena.exit_y));
  }

  // flown track
  const track = live ? S.live.track : replayTrack();
  if (track.length > 1) {
    ctx.strokeStyle = TOK["--track"];
    ctx.lineWidth = 2;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.beginPath();
    track.forEach(([x, y], i) => {
      const px = g.X(x), py = g.Y(y);
      if (i) ctx.lineTo(px, py); else ctx.moveTo(px, py);
    });
    ctx.stroke();
  }

  const frame = currentFrame();

  // active goal
  const goal = frame && Array.isArray(frame.goal) ? frame.goal : null;
  if (goal && Number.isFinite(goal[0]) && Number.isFinite(goal[1])) {
    const gx = g.X(goal[0]), gy = g.Y(goal[1]);
    const rad = Math.max(6, 0.35 * g.s);
    ctx.strokeStyle = TOK["--goal"];
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(gx, gy, rad, 0, Math.PI * 2); ctx.stroke();
    ctx.fillStyle = TOK["--goal"];
    ctx.beginPath(); ctx.arc(gx, gy, 2, 0, Math.PI * 2); ctx.fill();
  }

  // survivors
  const surv = frame && Array.isArray(frame.survivors) ? frame.survivors : [];
  const order = live ? S.live.survOrder : (S.replay ? S.replay.survOrder : new Map());
  surv.forEach((s) => {
    if (!Number.isFinite(s.x) || !Number.isFinite(s.y)) return;
    const sx = g.X(s.x), sy = g.Y(s.y);
    const n = order.get(s.id) || 0;
    ctx.fillStyle = TOK["--accent"];
    ctx.strokeStyle = TOK["--marker-ink"];
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(sx, sy, 8, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.fillStyle = TOK["--marker-ink"];
    ctx.font = "700 10px " + TOK["--mono"];
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(String(n || "?"), sx, sy + 0.5);
    const label = survivorCell(s);
    ctx.font = "600 10px " + TOK["--mono"];
    ctx.textAlign = "left";
    ctx.lineWidth = 3;
    ctx.strokeStyle = TOK["--panel"];
    ctx.strokeText(label, sx + 12, sy);
    ctx.fillStyle = TOK["--text"];
    ctx.fillText(label, sx + 12, sy);
  });

  // lidar scan points in map frame
  const scan = live ? S.live.scan : (S.replayView && S.replayView.scan);
  if (S.showLidar && scan && Array.isArray(scan.ranges)) {
    const ranges = scan.ranges;
    const aMin = Number(scan.angle_min) || 0;
    const aInc = Number(scan.angle_increment) || 0;
    const pX = Number.isFinite(scan.x) ? scan.x : (frame ? frame.x : 0);
    const pY = Number.isFinite(scan.y) ? scan.y : (frame ? frame.y : 0);
    const pYaw = Number.isFinite(scan.yaw) ? scan.yaw : (frame ? frame.yaw : 0);
    const ptRad = Math.max(1.5, 0.04 * g.s);

    ctx.save();
    ctx.fillStyle = TOK["--lidar"];
    for (let i = 0; i < ranges.length; i++) {
      const r_mm = ranges[i];
      if (r_mm <= 0) continue;
      const r_m = r_mm / 1000.0;
      const ang = pYaw + aMin + i * aInc;
      const ptX = pX + r_m * Math.cos(ang);
      const ptY = pY + r_m * Math.sin(ang);
      ctx.beginPath();
      ctx.arc(g.X(ptX), g.Y(ptY), ptRad, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  // drone pose as a heading arrow
  if (frame && Number.isFinite(frame.x) && Number.isFinite(frame.y)) {
    const dx = g.X(frame.x), dy = g.Y(frame.y);
    const yaw = Number.isFinite(frame.yaw) ? frame.yaw : 0;
    ctx.save();
    ctx.translate(dx, dy);
    ctx.rotate(-yaw);
    ctx.fillStyle = TOK["--drone"];
    ctx.strokeStyle = TOK["--panel"];
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(11, 0); ctx.lineTo(-7, 7); ctx.lineTo(-3, 0); ctx.lineTo(-7, -7);
    ctx.closePath();
    ctx.fill(); ctx.stroke();
    ctx.restore();
    ctx.strokeStyle = TOK["--drone"];
    ctx.globalAlpha = 0.45;
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(dx, dy, 13, 0, Math.PI * 2); ctx.stroke();
    ctx.globalAlpha = 1;
  }

  // footer readouts
  if (S.cursor) {
    const ref = cellOf(S.cursor.x, S.cursor.y);
    $("mapPos").textContent = `${S.cursor.x.toFixed(2)}, ${S.cursor.y.toFixed(2)} m · ${ref || "outside"}`;
  } else if (frame && Number.isFinite(frame.x) && Number.isFinite(frame.y)) {
    const ref = cellOf(frame.x, frame.y);
    $("mapPos").textContent = `drone ${frame.x.toFixed(2)}, ${frame.y.toFixed(2)} · ${ref || "outside"}`;
  } else {
    $("mapPos").textContent = "";
  }
}

function replayTrack() {
  if (!S.replay) return [];
  const fr = S.replay.flight.frames;
  const out = [];
  for (let i = 0; i <= S.replay.idx; i++) {
    const f = fr[i];
    if (f && Number.isFinite(f.x) && Number.isFinite(f.y)) out.push([f.x, f.y]);
  }
  return out;
}

/* ---------- camera ---------- */
function clearCam() {
  const L = S.live;
  if (L.camUrl) URL.revokeObjectURL(L.camUrl);
  L.camUrl = null;
  L.camAt = 0;
  L.camTimestamps = [];
  L.camFps = 0;
  const img = $("cam");
  img.removeAttribute("src");
  img.hidden = true;
  $("camEmpty").hidden = false;
  $("camEmpty").textContent = "No video";
  const modalImg = $("camModalImg");
  if (modalImg) modalImg.removeAttribute("src");
}

function onCam(d) {
  try {
    const blob = new Blob([b64bytes(d.jpeg)], { type: "image/jpeg" });
    const url = URL.createObjectURL(blob);
    const img = $("cam");
    const old = S.live.camUrl;
    S.live.camUrl = url;
    const now = performance.now();
    S.live.camAt = now;
    S.live.camTimestamps.push(now);
    S.live.camTimestamps = S.live.camTimestamps.filter((t) => now - t <= 3000);
    if (S.live.camTimestamps.length > 1) {
      const dt = (now - S.live.camTimestamps[0]) / 1000;
      S.live.camFps = dt > 0 ? (S.live.camTimestamps.length - 1) / dt : 0;
    } else {
      S.live.camFps = 0;
    }
    // Swapping src to a not-yet-decoded frame and freeing the old one at once blanks the
    // image for a moment on every frame (visible flicker). Decode off-screen first, then
    // swap, then free the old frame. Frames arriving while one decodes are dropped.
    if (S.live.camDecoding) { URL.revokeObjectURL(url); S.live.camUrl = old; return; }
    S.live.camDecoding = true;
    const pre = new Image();
    pre.src = url;
    const done = (ok) => {
      S.live.camDecoding = false;
      if (!ok || S.live.camUrl !== url) { if (S.live.camUrl !== url) URL.revokeObjectURL(url); return; }
      if (S.mode === "live") {  // during replay the camera shows the recorded frame
        img.src = url;
        const modalImg = $("camModalImg");
        if (modalImg && !$("camModal").hidden) modalImg.src = url;
      }
      if (old && old !== url) setTimeout(() => URL.revokeObjectURL(old), 1000);
    };
    (pre.decode ? pre.decode() : Promise.resolve()).then(() => done(true), () => {
      S.live.camUrl = old; URL.revokeObjectURL(url); done(false);
    });
    S.dirty = true;
  } catch (e) { /* ignore a corrupt frame */ }
}

function drawCamera() {
  const img = $("cam");
  const modalImg = $("camModalImg");
  const modalEmpty = $("camModalEmpty");
  if (S.mode === "replay") {
    const v = S.replayView;
    const has = v && v.camShown >= 0;
    img.hidden = !has;
    $("camEmpty").hidden = has;
    $("camEmpty").textContent = v && v.camTotal ? "Loading frame" : "No video in recording";
    $("camInfo").textContent = has ? `Replay · frame ${v.camShown + 1} of ${v.camTotal}` : "Replay";
    if (modalImg) { modalImg.hidden = !has; if (has && modalImg.src !== img.src) modalImg.src = img.src; }
    if (modalEmpty) { modalEmpty.hidden = has; modalEmpty.textContent = "No video in recording"; }
    return;
  }
  const age = S.live.camAt ? (performance.now() - S.live.camAt) / 1000 : null;
  if (age == null || age > 5) {
    img.hidden = true;
    $("camEmpty").hidden = false;
    $("camEmpty").textContent = "No video";
    $("camInfo").textContent = age != null ? `No video · last frame ${Math.round(age)} s ago` : "No video";
    if (modalImg) modalImg.hidden = true;
    if (modalEmpty) { modalEmpty.hidden = false; modalEmpty.textContent = "No video"; }
  } else {
    img.hidden = false;
    $("camEmpty").hidden = true;
    const fps = S.live.camFps ? `${S.live.camFps.toFixed(1)} fps` : "0.0 fps";
    $("camInfo").textContent = `Frame ${age.toFixed(1)} s ago · ${fps}`;
    if (modalImg) { modalImg.hidden = false; if (S.live.camUrl && modalImg.src !== S.live.camUrl) modalImg.src = S.live.camUrl; }
    if (modalEmpty) modalEmpty.hidden = true;
  }
}

function openCamModal() {
  const modal = $("camModal");
  const modalImg = $("camModalImg");
  const modalEmpty = $("camModalEmpty");
  modal.hidden = false;
  if (S.live.camUrl) {
    modalImg.src = S.live.camUrl;
    modalImg.hidden = false;
    modalEmpty.hidden = true;
  } else {
    modalImg.hidden = true;
    modalEmpty.hidden = false;
    modalEmpty.textContent = "No video";
  }
}
function closeCamModal() {
  $("camModal").hidden = true;
}

/* ---------- lidar panel ---------- */
function drawLidar() {
  const c = $("lidarCanvas");
  if (!c) return;
  const { ctx, w, h } = fitCanvas(c);
  ctx.clearRect(0, 0, w, h);

  const replaying = S.mode === "replay";
  const scan = replaying ? (S.replayView && S.replayView.scan) : S.live.scan;
  const now = performance.now();
  const fresh = scan && (replaying || (S.live.scanAt && now - S.live.scanAt <= 2000));
  const emptyEl = $("lidarEmpty");
  const metaEl = $("lidarMeta");
  const nearestEl = $("lidarNearest");

  if (!fresh) {
    if (emptyEl) emptyEl.hidden = false;
    if (metaEl) metaEl.textContent = "No lidar";
    if (nearestEl) {
      nearestEl.textContent = "Nearest obstacle --";
      nearestEl.className = "lidar-nearest";
    }
    return;
  }
  if (emptyEl) emptyEl.hidden = true;
  if (metaEl) metaEl.textContent = `${scan.ranges.length} beams`;

  const cx = w / 2, cy = h / 2;
  const maxR = Math.min(w, h) / 2 - 12;
  if (maxR <= 0) return;  // panel not laid out yet (page switch): nothing to draw
  const maxMeters = 6.0;
  const scale = maxR / maxMeters;

  // Background polar rings every 1 m to 6 m
  ctx.save();
  for (let r = 1; r <= 6; r++) {
    const rad = r * scale;
    ctx.strokeStyle = r === 6 ? TOK["--line-2"] : TOK["--grid"];
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(cx, cy, rad, 0, Math.PI * 2);
    ctx.stroke();

    if (r === 2 || r === 4 || r === 6) {
      ctx.fillStyle = TOK["--muted"];
      ctx.font = "9px " + TOK["--mono"];
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(`${r}m`, cx, cy - rad + 8);
    }
  }

  // Crosshairs
  ctx.strokeStyle = TOK["--grid"];
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(cx, cy - maxR); ctx.lineTo(cx, cy + maxR);
  ctx.moveTo(cx - maxR, cy); ctx.lineTo(cx + maxR, cy);
  ctx.stroke();

  // Drone at centre (nose up)
  ctx.fillStyle = TOK["--drone"];
  ctx.beginPath();
  ctx.moveTo(cx, cy - 7);
  ctx.lineTo(cx + 5, cy + 5);
  ctx.lineTo(cx, cy + 2);
  ctx.lineTo(cx - 5, cy + 5);
  ctx.closePath();
  ctx.fill();

  // Draw points & compute nearest obstacle
  const ranges = scan.ranges || [];
  const aMin = Number(scan.angle_min) || 0;
  const aInc = Number(scan.angle_increment) || 0;
  let minRange = Infinity;
  let minAngle = 0;

  ctx.fillStyle = TOK["--lidar"];
  for (let i = 0; i < ranges.length; i++) {
    const r_mm = ranges[i];
    if (r_mm <= 0) continue;
    const r_m = r_mm / 1000.0;
    const relAngle = aMin + i * aInc;

    // Body frame: nose is UP (-Y in canvas), +yaw is CCW (+x forward, +y left)
    const px = cx - r_m * scale * Math.sin(relAngle);
    const py = cy - r_m * scale * Math.cos(relAngle);

    if (r_m <= maxMeters) {
      ctx.beginPath();
      ctx.arc(px, py, 1.5, 0, Math.PI * 2);
      ctx.fill();
    }

    if (r_m < minRange && r_m >= 0.05) {
      minRange = r_m;
      minAngle = relAngle;
    }
  }
  ctx.restore();

  // Readout: Nearest obstacle X.XX m at angle, turning warn colour under 0.5 m and bad colour under 0.3 m.
  if (nearestEl) {
    if (minRange < Infinity) {
      let deg = Math.round((minAngle * 180 / Math.PI) % 360);
      if (deg > 180) deg -= 360;
      else if (deg < -180) deg += 360;
      const degStr = deg > 0 ? `+${deg}°` : `${deg}°`;
      nearestEl.textContent = `Nearest obstacle ${minRange.toFixed(2)} m at ${degStr}`;

      if (minRange < 0.3) {
        nearestEl.className = "lidar-nearest bad";
      } else if (minRange < 0.5) {
        nearestEl.className = "lidar-nearest warn";
      } else {
        nearestEl.className = "lidar-nearest ok";
      }
    } else {
      nearestEl.textContent = "Nearest obstacle --";
      nearestEl.className = "lidar-nearest";
    }
  }
}

/* ---------- health strip ---------- */
const NORMAL_TOPIC_RATES = {
  scan: 5.0,
  map: 1.0,
  odom: 10.0,
  camera: 5.0,
  flow: 10.0,
  range: 10.0,
};

function drawHealthStrip() {
  const f = currentFrame();
  const health = f && f.health && typeof f.health === "object" ? f.health : null;
  const topics = health && health.topics && typeof health.topics === "object" ? health.topics : {};
  const pi = health && health.pi && typeof health.pi === "object" ? health.pi : {};

  const topicMap = {
    hScan: "scan",
    hMap: "map",
    hOdom: "odom",
    hCam: "camera",
    hFlow: "flow",
    hRange: "range",
  };

  for (const [id, key] of Object.entries(topicMap)) {
    const el = $(id);
    if (!el) continue;
    const valEl = el.querySelector(".h-val");
    const rate = topics[key] != null ? Number(topics[key]) : null;
    const normal = NORMAL_TOPIC_RATES[key] || 5.0;
    if (rate == null) {
      el.className = "h-chip idle";
      if (valEl) valEl.textContent = "--";
    } else {
      const isWarn = rate < (normal / 2) || rate === 0;
      el.className = `h-chip ${isWarn ? "warn" : "ok"}`;
      if (valEl) valEl.textContent = `${rate.toFixed(1)} Hz`;
    }
  }

  const piTempEl = $("hPiTemp");
  if (piTempEl) {
    const valEl = piTempEl.querySelector(".h-val");
    const temp = pi.temp_c != null ? Number(pi.temp_c) : null;
    if (temp == null) {
      piTempEl.className = "h-chip idle";
      if (valEl) valEl.textContent = "--";
    } else {
      const isWarn = temp > 70.0;
      piTempEl.className = `h-chip ${isWarn ? "warn" : "ok"}`;
      if (valEl) valEl.textContent = `${temp.toFixed(1)}°C`;
    }
  }
}

/* ---------- mission status ---------- */
function stateKind(st) {
  if (st === "COMPLETE") return "ok";
  if (st === "HOLD" || st === "RECOVER") return "warn";
  if (st === "EXPLORE" || st === "NAVIGATE") return "active";
  return "idle";
}
function stepFor(st, exit) {
  if (exit) return 4;
  if (st === "WAIT_SLAM") return 0;
  if (st === "EXPLORE" || st === "NAVIGATE" || st === "RECOVER") return 1;
  if (st === "COMPLETE" || st === "HOLD") return 3;
  return -1;
}
function drawMission() {
  const f = currentFrame();
  const st = f && f.mission && typeof f.mission === "object" ? f.mission.state : null;
  const exit = !!(f && f.exit_reached);
  const chip = $("stateChip");
  chip.textContent = st || "—";
  chip.dataset.kind = stateKind(st);

  const live = S.mode === "live";
  const computed = stepFor(st, exit);
  if (live && computed >= 0) S.live.maxStep = Math.max(S.live.maxStep, computed);
  const cur = live ? S.live.maxStep : computed;
  const doneMax = exit ? 3 : (cur >= 0 ? cur - 1 : -1);
  document.querySelectorAll("#stepper .step").forEach((el) => {
    const i = +el.dataset.step;
    el.classList.toggle("done", i <= doneMax);
    el.classList.toggle("on", exit ? i === 4 : i === cur);
  });

  const goal = f && Array.isArray(f.goal) ? f.goal : null;
  const ref = goal && Number.isFinite(goal[0]) ? cellOf(goal[0], goal[1]) : null;
  $("missionMeta").textContent = ref ? `goal ${ref}` : "";
}

/* ---------- progress tiles ---------- */
function battery() {
  const f = currentFrame();
  let v = f && Number.isFinite(f.batt_v) ? f.batt_v : null;
  let p = f && Number.isFinite(f.batt_pct) ? f.batt_pct : null;
  const mav = S.mav;
  if (v == null && mav && mav.battery && mav.battery.voltage != null) v = mav.battery.voltage;
  if (p == null && mav && mav.battery && mav.battery.remaining != null) p = mav.battery.remaining;
  return { v, p };
}
function drawTiles() {
  const f = currentFrame();
  const live = S.mode === "live";
  const t = f && Number.isFinite(f.t) ? f.t : 0;

  $("tTime").textContent = fmtT(t);
  const fill = $("timeFill");
  fill.style.width = `${(clamp(t / MISSION_LIMIT, 0, 1) * 100).toFixed(1)}%`;
  fill.classList.toggle("over", t > MISSION_LIMIT);

  $("tExplored").textContent = live ? String(S.live.explored)
    : (S.replayView && S.replayView.map ? String(S.replayView.explored) : "—");
  $("tAlt").textContent = f && Number.isFinite(f.z) ? f.z.toFixed(1) : "--";
}

/* ---------- safety strip ---------- */
function drawSafety() {
  const f = currentFrame();
  const st = S.status;
  const live = S.mode === "live";

  // link
  const sLink = $("sLink");
  let linkText = "Offline", linkKind = "idle";
  if (!live) { linkText = "Replay"; }
  else if (st && st.session && st.since_rx < 1.5) { linkText = `${st.rate.toFixed(1)} Hz`; linkKind = "ok"; }
  else if (st && st.session) { linkText = `Lost ${Math.round(st.since_rx)} s`; linkKind = "bad"; }
  else if (st && st.listening) { linkText = "Waiting"; }
  else if (st) { linkText = "Blocked"; linkKind = "bad"; }
  sLink.className = "s-chip " + linkKind;
  sLink.querySelector("b").textContent = linkText;

  // battery
  const sBatt = $("sBatt");
  const b = battery();
  let battText = "--", battKind = "idle";
  if (b.p != null) {
    battText = `${Math.round(b.p)}%`;
    battKind = b.p < 20 ? "bad" : b.p < 40 ? "warn" : "ok";
  } else if (b.v != null) {
    battText = `${b.v.toFixed(1)} V`;
    battKind = "ok";
  }
  sBatt.className = "s-chip " + battKind;
  sBatt.querySelector("b").textContent = battText;

  // geofence
  const sFence = $("sFence");
  let fenceText = "--", fenceKind = "idle";
  if (f && Number.isFinite(f.x) && Number.isFinite(f.y)) {
    const a = arenaBox();
    const inside = f.x >= a.x0 && f.x <= a.x0 + a.size && f.y >= a.y0 && f.y <= a.y0 + a.size;
    fenceText = inside ? "Inside" : "Outside";
    fenceKind = inside ? "ok" : "bad";
  }
  sFence.className = "s-chip " + fenceKind;
  sFence.querySelector("b").textContent = fenceText;

  const mavOk = !!(S.mav && S.mav.link === "connected");
  $("btnAbort").disabled = !mavOk;
  $("btnKill").disabled = !mavOk;
}

/* ---------- survivors ---------- */
function drawSurvivors() {
  const live = S.mode === "live";
  const f = currentFrame();
  const list = f && Array.isArray(f.survivors) ? f.survivors : [];
  const order = live ? S.live.survOrder : (S.replay ? S.replay.survOrder : new Map());
  $("survCount").textContent = `${list.length} of 6 found`;

  const body = $("survBody");
  if (!list.length) {
    body.htmlIfChanged = `<tr><td colspan="5" class="empty">No survivors detected yet</td></tr>`;
    return;
  }

  // Key survivors by id so changes in array ordering cannot mix up survivor data
  const byId = new Map();
  list.forEach((s) => {
    if (s && s.id != null) byId.set(s.id, s);
  });

  const sortedIds = [...byId.keys()].sort((a, b) => {
    const oa = order.get(a) || 0;
    const ob = order.get(b) || 0;
    return oa - ob || String(a).localeCompare(String(b));
  });

  const rows = sortedIds.map((id) => {
    const s = byId.get(id);
    const n = order.get(s.id) || "?";
    const cell = survivorCell(s) || "—";
    const xy = Number.isFinite(s.x) && Number.isFinite(s.y)
      ? `${s.x.toFixed(2)}, ${s.y.toFixed(2)}` : "—";
    const conf = Number.isFinite(s.conf) ? `${Math.round(s.conf * 100)}%` : "—";
    const found = Number.isFinite(s.t_found) ? fmtT(s.t_found) : "—";
    return `<tr data-id="${escapeHtml(s.id)}" data-survivor-id="${escapeHtml(s.id)}">`
      + `<td class="n">${escapeHtml(n)}</td><td class="mono">${escapeHtml(cell)}</td>`
      + `<td class="mono">${xy}</td><td class="mono">${conf}</td><td class="mono">${found}</td></tr>`;
  });
  body.htmlIfChanged = rows.join("");
}

/* ---------- events ---------- */
function pushEvent(kind, text, t) {
  S.live.events.push({ kind, text, t: Number.isFinite(t) ? t : null });
  if (S.live.events.length > 300) S.live.events.splice(0, S.live.events.length - 300);
  S.dirty = true;
}
function drawEvents() {
  const ul = $("events");
  const ev = S.mode === "replay" && S.replay
    ? S.replay.events.filter((e) => e.i <= S.replay.idx)
    : S.live.events;
  $("eventCount").textContent = `${ev.length} event${ev.length === 1 ? "" : "s"}`;
  if (!ev.length) {
    ul.htmlIfChanged = `<li class="empty">State changes, survivors, exit and link events appear here.</li>`;
    return;
  }
  const atBottom = ul.scrollTop + ul.clientHeight >= ul.scrollHeight - 24;
  ul.htmlIfChanged = ev.map((e) => `<li class="ev-${e.kind}"><time>${e.t != null ? fmtT(e.t) : "—"}</time>`
    + `<span class="ev-dot"></span><span class="ev-text">${escapeHtml(e.text)}</span></li>`).join("");
  if (S.mode === "live" && atBottom) ul.scrollTop = ul.scrollHeight;
}

/* ---------- live stream ---------- */
function resetLive(source, sender) {
  clearCam();
  mapGen++;
  mapPending = null;
  S.live = freshLive();
  S.live.source = source;
  S.live.sender = sender;
  S.mapView = { zoom: 1, panX: 0, panY: 0 };
  mapSig = null;
  S.cursor = null;
  S.dirty = true;
}

function onTelem(d) {
  const L = S.live;
  L.telem = d;
  if (Number.isFinite(d.x) && Number.isFinite(d.y)) {
    const last = L.track[L.track.length - 1];
    if (!last || Math.hypot(d.x - last[0], d.y - last[1]) > 0.02) L.track.push([d.x, d.y]);
    if (L.track.length > 6000) L.track.splice(0, L.track.length - 6000);
  }

  const st = d.mission && typeof d.mission === "object" ? d.mission.state : null;
  if (st !== L.lastState) {
    const text = L.lastState == null
      ? (st ? `Mission ${st}` : "Mission state unknown")
      : `${L.lastState} → ${st || "unknown"}`;
    pushEvent("state", text, d.t);
    L.lastState = st;
  }

  const survivors = Array.isArray(d.survivors) ? d.survivors : [];
  survivors.forEach((s) => {
    if (!L.survOrder.has(s.id)) {
      const n = L.survOrder.size + 1;
      L.survOrder.set(s.id, n);
      pushEvent("survivor", `Survivor ${n} found · ${survivorCell(s) || "?"}`, d.t);
    }
  });

  if (d.exit_reached && !L.exitSeen) {
    L.exitSeen = true;
    pushEvent("exit", "Exit reached", d.t);
  }
  S.dirty = true;
}

function connectStream() {
  const es = new EventSource("/api/stream");
  es.addEventListener("open", () => fetchMavState());
  es.addEventListener("session", (e) => {
    let d;
    try { d = JSON.parse(e.data); } catch { return; }
    if (d.state === "start") {
      resetLive(d.source, d.sender);
      if (S.mode === "replay" && d.source === "drone") toast("Drone is sending telemetry", "Go live", goLive);
    } else if (d.state === "end") {
      if (d.saved) toast("Flight saved", "Replay it", () => openFlight(d.saved));
      refreshFlights();
    }
    S.dirty = true;
  });
  es.addEventListener("telem", (e) => {
    try { onTelem(JSON.parse(e.data)); } catch { /* ignore */ }
  });
  es.addEventListener("map", (e) => {
    try { onMap(JSON.parse(e.data)); } catch { /* ignore */ }
  });
  es.addEventListener("cam", (e) => {
    try { onCam(JSON.parse(e.data)); } catch { /* ignore */ }
  });
  es.addEventListener("scan", (e) => {
    try {
      const d = JSON.parse(e.data);
      S.live.scan = d;
      S.live.scanAt = performance.now();
      S.dirty = true;
    } catch { /* ignore */ }
  });
  es.addEventListener("deploy", (e) => {
    try {
      const d = JSON.parse(e.data);
      handleDeployEvent(d);
    } catch { /* ignore */ }
  });
  es.addEventListener("mav_state", (e) => {
    try {
      S.mav = JSON.parse(e.data);
      renderMav();
      renderMavPill();
    } catch { /* ignore */ }
  });
  es.addEventListener("mav_statustext", (e) => {
    try { addMavMsg(JSON.parse(e.data)); } catch { /* ignore */ }
  });
  es.addEventListener("mav_params", (e) => {
    try {
      const d = JSON.parse(e.data);
      S.mavParamsTotal = d.total || S.mavParamsTotal;
      S.mavParamsFetching = !!d.fetching;
      updateParamProgress(d.count, d.total);
      if (!d.fetching && !$("vehicle").hidden) pollParams();
    } catch { /* ignore */ }
  });
}

/* ---------- status ---------- */
function renderMavPill() {
  const pill = $("mavPill"), txt = $("mavText");
  const mav = S.mav;
  if (!mav || mav.link === "no_link") {
    pill.className = "pill idle";
    txt.textContent = "Autopilot: No link";
  } else if (mav.link === "connecting") {
    pill.className = "pill stale";
    txt.textContent = mav.probing ? `Autopilot: Connecting (${mav.probing})…` : "Autopilot: Connecting…";
  } else if (mav.link === "connected") {
    pill.className = "pill live";
    const age = mav.heartbeat_age != null ? `${mav.heartbeat_age}s` : "--";
    txt.textContent = `Autopilot: ${mav.armed ? "ARMED" : "DISARMED"} · ${mav.flight_mode} · ${age}`;
  }
}

async function pollStatus() {
  let st = null;
  try { st = await api("/api/status"); } catch { st = null; }
  S.status = st;

  if (st && st.arena) {
    const a = st.arena;
    const moved = a.origin_x !== S.arena.origin_x || a.origin_y !== S.arena.origin_y;
    S.arena = { ...S.arena, ...a };
    if (moved && S.live.map) S.live.explored = exploredCells(S.live.map, S.arena);
  }

  const pill = $("linkPill"), txt = $("linkText");
  pill.className = "pill idle";
  $("recPill").hidden = true;
  if (!st) {
    txt.textContent = "App offline";
  } else if (st.session && st.session.source === "demo") {
    pill.className = "pill demo";
    txt.textContent = "Demo flight";
    $("recPill").hidden = false;
    $("recTime").textContent = fmtT(lastT());
  } else if (st.session && st.since_rx < 1.5) {
    pill.className = "pill live";
    txt.textContent = `Live · ${st.sender} · ${st.rate.toFixed(1)} Hz`;
    $("recPill").hidden = false;
    $("recTime").textContent = fmtT(lastT());
  } else if (st.session) {
    pill.className = "pill stale";
    txt.textContent = `Signal lost ${Math.round(st.since_rx)} s`;
    $("recPill").hidden = false;
  } else if (!st.listening) {
    pill.className = "pill stale";
    txt.textContent = "Receiver blocked";
  } else {
    txt.textContent = "Waiting for drone";
  }
  if (S.mode === "replay") $("recPill").hidden = true;

  if (st && st.mav) {
    S.mav = st.mav;
    renderMav();
  }
  renderMavPill();

  // link lost / regained events
  if (st) {
    const up = !!(st.session && st.since_rx < 1.5);
    const L = S.live;
    if (up && !L.linkUp) {
      if (L.linkLost) { pushEvent("link-ok", "Link regained", lastT()); L.linkLost = false; }
      L.linkUp = true;
    } else if (!up && L.linkUp) {
      pushEvent("link-bad", "Link lost", lastT());
      L.linkUp = false;
      L.linkLost = true;
    }
  }

  if (!$("sheet").hidden) renderChecks();
  S.dirty = true;
}

async function fetchArena() {
  try {
    const a = await api("/api/arena");
    if (a) {
      S.arena = { ...S.arena, ...a };
      if (S.live.map) S.live.explored = exploredCells(S.live.map, S.arena);
      S.dirty = true;
    }
  } catch { /* keep defaults */ }
}

/* ---------- replay ---------- */
function buildReplayEvents(frames, survOrder) {
  const ev = [];
  let lastState = null;
  let exitSeen = false;
  const seen = new Set();
  frames.forEach((f, i) => {
    const st = f.mission && typeof f.mission === "object" ? f.mission.state : null;
    if (st !== lastState) {
      const text = lastState == null ? `Mission ${st}` : `${lastState} → ${st}`;
      ev.push({ i, t: f.t, kind: "state", text });
      lastState = st;
    }
    (Array.isArray(f.survivors) ? f.survivors : []).forEach((s) => {
      if (seen.has(s.id)) return;
      seen.add(s.id);
      ev.push({ i, t: f.t, kind: "survivor", text: `Survivor ${survOrder.get(s.id)} found · ${survivorCell(s) || "?"}` });
    });
    if (f.exit_reached && !exitSeen) {
      exitSeen = true;
      ev.push({ i, t: f.t, kind: "exit", text: "Exit reached" });
    }
  });
  return ev;
}

function setPlaying(p) {
  if (!S.replay) return;
  S.replay.playing = p;
  $("icoPlay").innerHTML = p
    ? '<path d="M7 5h4v14H7zM13 5h4v14h-4z"/>'
    : '<path d="M8 5v14l11-7z"/>';
  S.replay.wall = performance.now();
}
function tickReplay() {
  const r = S.replay;
  if (!r) return;
  const fr = r.flight.frames;
  const now = performance.now();
  r.playT += (now - r.wall) / 1000 * r.speed;
  r.wall = now;
  let i = r.idx;
  while (i + 1 < fr.length && fr[i + 1].t <= r.playT) i++;
  if (i !== r.idx) { r.idx = i; S.dirty = true; }
  if (i >= fr.length - 1) { setPlaying(false); S.dirty = true; }
}
function seek(i) {
  const r = S.replay;
  if (!r) return;
  r.idx = Math.max(0, Math.min(r.flight.frames.length - 1, i));
  r.playT = r.flight.frames[r.idx].t;
  S.dirty = true;
}
async function openFlight(id) {
  let f;
  try { f = await api("/api/flight?id=" + encodeURIComponent(id)); }
  catch (e) { toast("Could not open flight: " + e.message); return; }
  if (!f.frames || !f.frames.length) { toast("That flight has no data"); return; }

  const survOrder = new Map();
  f.frames.forEach((fr) => {
    (Array.isArray(fr.survivors) ? fr.survivors : []).forEach((s) => {
      if (!survOrder.has(s.id)) survOrder.set(s.id, survOrder.size + 1);
    });
  });

  S.replay = {
    flight: f, idx: 0, playing: false, speed: 1,
    playT: f.frames[0].t, wall: performance.now(),
    events: buildReplayEvents(f.frames, survOrder), survOrder,
  };
  S.replayView = { map: null, explored: 0, scan: null, mapIdx: -2, camWant: -1, camShown: -1,
    camLoading: false, camTotal: (f.cam_t || []).length };
  mapSig = null;
  S.mode = "replay";
  showPage("main");
  $("replayBanner").hidden = false;
  $("replayName").textContent = f.name;
  const s = f.summary || {};
  $("replayMeta").textContent = `${fmtT(s.duration)} · ${s.distance ?? 0} m flown`
    + ` · ${s.survivors ?? 0}/6 survivors${s.exit_reached ? " · exit reached" : ""}`;
  $("scrub").max = Math.max(0, f.frames.length - 1);
  $("scrub").value = 0;
  renderSpeed();
  setPlaying(true);
  S.dirty = true;
}
function goLive() {
  S.mode = "live";
  S.replay = null;
  S.replayView = null;
  mapSig = null;
  $("replayBanner").hidden = true;
  showPage("main");
  S.dirty = true;
}
function renderSpeed() {
  $("speedSeg").innerHTML = [0.5, 1, 2, 4]
    .map((s) => `<button data-s="${s}" class="${S.replay && S.replay.speed === s ? "on" : ""}">${s}×</button>`)
    .join("");
}

/* ---------- render loop ---------- */
/* ---------- replay: map, lidar and camera at the replay time ---------- */
function lastAtOrBefore(list, t, key) {
  let lo = 0, hi = list.length - 1, ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if ((key ? list[mid][key] : list[mid]) <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return ans;
}
function replaySync() {
  const v = S.replayView, f = S.replay && S.replay.flight, fr = currentFrame();
  if (!v || !f || !fr) return;
  const t = fr.t;
  const mi = lastAtOrBefore(f.maps || [], t, "t");
  if (mi !== v.mapIdx) {
    v.mapIdx = mi;
    if (mi < 0) { v.map = null; v.explored = 0; } else onMap({ ...f.maps[mi], into: v });
  }
  const si = lastAtOrBefore(f.scans || [], t, "t");
  v.scan = si >= 0 ? f.scans[si] : null;
  const ci = lastAtOrBefore(f.cam_t || [], t);
  if (ci >= 0 && ci !== v.camWant) {
    v.camWant = ci;
    if (!v.camLoading) loadReplayCam();
  }
}
function loadReplayCam() {
  const v = S.replayView;
  if (!v || v.camWant < 0) return;
  const i = v.camWant, id = S.replay.flight.id;
  v.camLoading = true;
  const pre = new Image();
  pre.src = `/api/flight/cam?id=${encodeURIComponent(id)}&i=${i}`;
  (pre.decode ? pre.decode() : Promise.resolve()).then(() => {
    if (S.replayView !== v) return;
    $("cam").src = pre.src;
    v.camShown = i;
    S.dirty = true;
  }, () => {}).finally(() => {
    v.camLoading = false;
    if (S.replayView === v && v.camWant !== i) loadReplayCam();  // caught up with scrubbing
  });
}

function render() {
  // Always schedule the next frame first: an exception in one panel used to escape here,
  // skip requestAnimationFrame and freeze the whole dashboard (map half-drawn, replay stuck).
  requestAnimationFrame(render);
  try {
    renderFrame();
  } catch (e) {
    if (!render._logged) { render._logged = true; console.error("render error", e); }
  }
}

function renderFrame() {
  if (S.mode === "replay" && S.replay) replaySync();
  if (S.dirty) {
    S.dirty = false;
    const live = S.mode === "live";
    $("waiting").hidden = !(live && !S.live.telem);
    drawMap();
    drawCamera();
    drawLidar();
    drawMission();
    drawTiles();
    drawSurvivors();
    drawSafety();
    drawHealthStrip();
    drawEvents();
    if (!$("drone").hidden) {
      renderDroneHealth();
    }
    if (S.mode === "replay" && S.replay) {
      const f = currentFrame();
      $("scrub").value = S.replay.idx;
      $("playTime").textContent = fmtT(f ? f.t : 0);
    }
  }
  if (S.mode === "replay" && S.replay && S.replay.playing) tickReplay();
}

/* ---------- map interaction ---------- */
const mapEl = $("map");
mapEl.addEventListener("dblclick", (e) => {
  e.preventDefault();
  resetMapFit();
});
mapEl.addEventListener("wheel", (e) => {
  e.preventDefault();
  const r = mapEl.getBoundingClientRect();
  zoomAt(e.clientX - r.left, e.clientY - r.top, Math.exp(-e.deltaY * 0.0015));
}, { passive: false });

let drag = null;
mapEl.addEventListener("pointerdown", (e) => {
  if (e.button !== 0) return;
  drag = { x: e.clientX, y: e.clientY, panX: S.mapView.panX, panY: S.mapView.panY };
  mapEl.classList.add("dragging");
  try { mapEl.setPointerCapture(e.pointerId); } catch { /* ignore */ }
});
mapEl.addEventListener("pointermove", (e) => {
  const r = mapEl.getBoundingClientRect();
  const mx = e.clientX - r.left, my = e.clientY - r.top;
  const g = mapGeom(r.width, r.height);
  S.cursor = {
    x: g.acx + (mx - g.cx - S.mapView.panX) / g.s,
    y: g.acy - (my - g.cy - S.mapView.panY) / g.s,
  };
  if (drag) {
    S.mapView.panX = drag.panX + (e.clientX - drag.x);
    S.mapView.panY = drag.panY + (e.clientY - drag.y);
  }
  S.dirty = true;
});
mapEl.addEventListener("pointerup", (e) => {
  drag = null;
  mapEl.classList.remove("dragging");
  try { mapEl.releasePointerCapture(e.pointerId); } catch { /* ignore */ }
});
mapEl.addEventListener("pointercancel", () => {
  drag = null;
  mapEl.classList.remove("dragging");
});
mapEl.addEventListener("pointerleave", () => {
  S.cursor = null;
  S.dirty = true;
});

/* ---------- page switching ---------- */
function showPage(p) {
  $("main").hidden = p !== "main";
  $("flights").hidden = p !== "flights";
  $("vehicle").hidden = p !== "vehicle";
  $("drone").hidden = p !== "drone";
  $("tabLive").classList.toggle("on", p === "main");
  $("tabDrone").classList.toggle("on", p === "drone");
  $("tabFlights").classList.toggle("on", p === "flights");
  $("tabVehicle").classList.toggle("on", p === "vehicle");
  $("tabLive").textContent = S.mode === "replay" ? "Replay" : "Live";
  if (p === "flights") refreshFlights();
  if (p === "drone") {
    fetchDeployInfo();
    renderDroneHealth();
  }
  if (p === "vehicle") {
    refreshPorts();
    renderMav();
    if (Object.keys(S.mavParams).length > 0) {
      updateParamProgress(Object.keys(S.mavParams).length, S.mavParamsTotal);
      renderParamsTable();
    }
    pollParams();
  }
  S.dirty = true;
}
$("tabLive").onclick = () => showPage("main");
$("tabDrone").onclick = () => showPage("drone");
$("tabFlights").onclick = () => showPage("flights");
$("tabVehicle").onclick = () => showPage("vehicle");
$("mavPill").onclick = () => showPage("vehicle");
$("mavPill").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") showPage("vehicle"); });

/* ---------- demo / setup ---------- */
$("btnDemo").onclick = async () => {
  try {
    await api("/api/demo/start", {});
    // The demo runs in a server thread; if it cannot start, the reason only shows up in
    // /api/status. Check once so a failed demo is reported instead of silently doing nothing.
    await new Promise((r) => setTimeout(r, 1500));
    const st = await api("/api/status");
    if (st.demo_error) toast("Demo could not start: " + st.demo_error);
    else if (st.session && st.session.source === "demo") toast("Demo flight started");
    else if (st.session) toast("A drone is already sending; the demo waits until it stops");
    else toast("Demo flight starting");
  } catch (e) { toast(e.message); }
};

function openSheet() {
  $("sheet").hidden = false;
  renderChecks();
  $("piHost").value = (S.status && S.status.settings && S.status.settings.pi_host) || "";
}
function closeSheet() { $("sheet").hidden = true; }
$("btnConnect").onclick = openSheet;
$("btnSetup2").onclick = openSheet;
$("btnClose").onclick = closeSheet;
$("sheet").addEventListener("click", (e) => { if (e.target.id === "sheet") closeSheet(); });

function check(state, title, detail, action) {
  const mark = { ok: "OK", bad: "!", wait: "·" }[state];
  return `<li><span class="st ${state}">${mark}</span><div class="txt"><b>${escapeHtml(title)}</b>`
    + `<span>${detail}</span></div>${action || ""}</li>`;
}
function renderChecks() {
  const st = S.status;
  if (!st) {
    $("checks").innerHTML = check("bad", "Ground station not responding", "Restart the app.");
    return;
  }
  const rows = [];
  rows.push(st.listening
    ? check("ok", "Telemetry receiver", `Listening on UDP ${st.port}`)
    : check("bad", "Telemetry receiver", st.listen_error || "Not listening"));
  if (st.firewall === true) {
    rows.push(check("ok", "Windows Firewall", "Telemetry is allowed through"));
  } else if (st.firewall === false) {
    rows.push(check(st.packets ? "ok" : "bad", "Windows Firewall",
      st.packets ? "Packets are arriving, so no rule is needed on this network"
        : "Telemetry may be blocked. Allow it once (needs admin).",
      `<button class="ghost sm" id="btnFw">Allow</button>`));
  }
  rows.push(check(st.ips.length ? "ok" : "bad", "This laptop",
    st.ips.length ? st.ips.join(" · ") : "No network connection"));

  const pi = st.pi || {};
  const src = st.settings && st.settings.pi_host ? "set by you" : st.sender ? "from telemetry" : "";
  if (!pi.host) rows.push(check("wait", "Drone", "Address unknown until the drone sends telemetry. You can enter it below."));
  else if (pi.reachable) rows.push(check("ok", "Drone", `${pi.host} (${src}) · SSH answers in ${pi.ms} ms`));
  else if (pi.reachable === false) rows.push(check("bad", "Drone", `${pi.host} (${src}) is not reachable. Same Wi-Fi? Drone powered?`));
  else rows.push(check("wait", "Drone", `${pi.host} · checking…`));

  if (st.session && st.since_rx < 3) {
    rows.push(check("ok", "Telemetry", `${st.rate.toFixed(1)} Hz from ${st.sender} · ${st.packets} packets · ${st.dropped} lost`));
  } else if (st.packets) {
    rows.push(check("wait", "Telemetry", `Last packet ${st.since_rx}s ago from ${st.sender}.`));
  } else {
    rows.push(check("wait", "Telemetry", "Nothing yet. Start the bridge on the drone."));
  }

  $("checks").innerHTML = rows.join("");
  const fw = $("btnFw");
  if (fw) {
    fw.onclick = async () => {
      fw.disabled = true;
      fw.textContent = "Waiting for Windows…";
      try {
        const r = await api("/api/firewall", {});
        toast(r.ok ? "Firewall rule added" : "Firewall rule not added");
      } catch (e) { toast(e.message); }
      pollStatus();
    };
  }
  $("sheetFoot").textContent = `Version ${st.version} · flights saved to ${st.flights_dir}`;
}
$("btnSaveHost").onclick = async () => {
  await api("/api/settings", { pi_host: $("piHost").value.trim() });
  toast("Saved");
  pollStatus();
};

/* ---------- flights ---------- */
function flightCard(f) {
  const s = f;
  const chips = f.error
    ? `<span class="chip warn">unreadable</span>`
    : [
      `<span class="chip">${fmtT(s.duration)}</span>`,
      `<span class="chip">${s.distance ?? 0} m</span>`,
      `<span class="chip">${s.survivors ?? 0}/6 survivors</span>`,
      s.exit_reached ? `<span class="chip ok">exit reached</span>` : `<span class="chip warn">no exit</span>`,
    ].join("");
  return `<button class="fcard" data-id="${encodeURIComponent(f.id)}">
      <h4>${escapeHtml(f.name)}</h4>
      <div class="when">${new Date(f.when).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</div>
      <div class="chips">${chips}</div>
      <span class="del" data-del="${encodeURIComponent(f.id)}" role="button">Delete</span>
    </button>`;
}
async function refreshFlights() {
  let list = [];
  try { list = await api("/api/flights"); } catch { /* keep empty */ }
  $("listRec").innerHTML = list.length
    ? list.map(flightCard).join("")
    : `<div class="none">No drone flights yet. They are saved here automatically when the drone flies.</div>`;
}
$("listRec").addEventListener("click", async (e) => {
  const del = e.target.closest("[data-del]");
  if (del) {
    e.stopPropagation();
    if (!confirmDelete(del)) return;
    await api("/api/flight/delete", { id: decodeURIComponent(del.dataset.del) });
    refreshFlights();
    return;
  }
  const card = e.target.closest(".fcard");
  if (card) openFlight(decodeURIComponent(card.dataset.id));
});
function confirmDelete(el) {
  if (el.dataset.armed) return true;
  el.dataset.armed = "1";
  el.textContent = "Click again to delete";
  el.style.opacity = 1;
  setTimeout(() => {
    delete el.dataset.armed;
    el.textContent = "Delete";
    el.style.opacity = "";
  }, 3000);
  return false;
}
$("btnFolder").onclick = () => api("/api/open-folder", {});

/* ---------- replay controls ---------- */
$("speedSeg").addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (!b || !S.replay) return;
  S.replay.speed = +b.dataset.s;
  renderSpeed();
});
$("btnPlay").onclick = () => {
  if (!S.replay) return;
  if (S.replay.idx >= S.replay.flight.frames.length - 1) seek(0);
  setPlaying(!S.replay.playing);
};
$("scrub").addEventListener("input", (e) => {
  setPlaying(false);
  seek(+e.target.value);
});
$("btnBackLive").onclick = goLive;
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeSheet();
    hideConfirm();
    closeCamModal();
  }
  if (S.mode !== "replay") return;
  const tag = e.target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (tag === "BUTTON" && (e.key === " " || e.key === "Enter")) return;
  if (e.key === " ") { e.preventDefault(); $("btnPlay").click(); }
  if (e.key === "ArrowRight") { e.preventDefault(); setPlaying(false); seek(S.replay.idx + (e.shiftKey ? 10 : 1)); }
  if (e.key === "ArrowLeft") { e.preventDefault(); setPlaying(false); seek(S.replay.idx - (e.shiftKey ? 10 : 1)); }
});

/* ---------- vehicle / MAVLink ---------- */
async function refreshPorts() {
  try {
    const r = await api("/api/mav/ports");
    const dl = $("vPortList");
    if (!dl) return;
    const ports = r.ports || [];
    let html = `<option value="">Auto-detect</option>
<option value="udpin:0.0.0.0:14550">udpin:0.0.0.0:14550</option>
<option value="tcp:127.0.0.1:5760">tcp:127.0.0.1:5760</option>`;
    ports.forEach((p) => {
      const dev = typeof p === "string" ? p : p.device;
      const desc = typeof p === "object" && p.description ? p.description : dev;
      const skipped = typeof p === "object" && p.skipped;
      const text = desc && desc !== dev ? `${dev} - ${desc}` : dev;
      const label = skipped ? `${text} (skipped)` : text;
      html += `<option value="${escapeHtml(text)}">${escapeHtml(label)}</option>`;
    });
    dl.innerHTML = html;

    const inp = $("vPort");
    if (inp && document.activeElement !== inp && !inp.value) {
      if (S.mav && S.mav.port && S.mav.port !== "Auto") inp.value = S.mav.port;
    }
    if (S.mav && S.mav.baud) $("vBaud").value = String(S.mav.baud);
  } catch { /* ignore */ }
}

$("btnVConnect").onclick = async () => {
  let port = $("vPort").value.trim();
  if (port.toLowerCase() === "auto-detect") port = "";
  else if (port.includes(" - ")) {
    const dev = port.split(" - ")[0].trim();
    if (dev.toUpperCase().startsWith("COM") || dev.startsWith("/")) port = dev;
  }
  const baud = +$("vBaud").value;
  try {
    await api("/api/mav/connect", { port, baud });
    toast("Reconnecting MAVLink...");
  } catch (e) { toast("Connect error: " + e.message); }
};

function renderMav() {
  const mav = S.mav;
  if (!mav) return;

  const dot = $("vLinkDot");
  const stateTxt = $("vLinkState");
  if (mav.link === "connected") {
    dot.className = "dot-sm live";
    stateTxt.textContent = `Connected (${mav.port || "Auto"})`;
  } else if (mav.link === "connecting") {
    dot.className = "dot-sm connecting";
    stateTxt.textContent = mav.probing ? `Connecting (${mav.probing})…` : "Connecting…";
  } else {
    dot.className = "dot-sm idle";
    stateTxt.textContent = "No link";
  }
  $("vHbAge").textContent = mav.heartbeat_age != null ? `Heartbeat: ${mav.heartbeat_age} s` : "Heartbeat: --";
  $("vMsgRate").textContent = `${(mav.message_rate || 0).toFixed(1)} Hz`;

  const badge = $("vArmBadge");
  if (mav.link !== "connected") {
    badge.className = "arm-badge no-link";
    badge.textContent = "NO LINK";
  } else if (mav.armed) {
    badge.className = "arm-badge armed";
    badge.textContent = "ARMED";
  } else {
    badge.className = "arm-badge disarmed";
    badge.textContent = "DISARMED";
  }

  $("vFlightMode").textContent = mav.flight_mode || "--";
  const batt = mav.battery || {};
  $("vBattery").textContent = batt.voltage != null ? `${batt.voltage.toFixed(2)} V` : "-- V";
  $("vBatteryPct").textContent = batt.remaining != null ? `${batt.remaining}%` : "";

  $("btnArm").disabled = mav.link !== "connected" || mav.armed;
  $("btnDisarm").disabled = mav.link !== "connected" || !mav.armed;
  $("btnKill2").disabled = mav.link !== "connected";

  const act = mav.attitude ? mav.attitude.yaw : null;
  $("vYaw").textContent = act != null ? `${Math.round(wrap360(act))}°` : "--°";

  $("vRcCh7").textContent = mav.rc && mav.rc.ch7 != null ? `${mav.rc.ch7} µs` : "--";
  $("vCh7Warn").hidden = !(mav.rc && mav.rc.ch7_high);

  const ekf = mav.ekf || {};
  $("vEkfAtt").className = "chip " + (ekf.attitude ? "ok" : "warn");
  $("vEkfVelH").className = "chip " + (ekf.velocity_horiz ? "ok" : "warn");
  $("vEkfPosH").className = "chip " + (ekf.pos_horiz_rel ? "ok" : "warn");
  $("vEkfPosV").className = "chip " + (ekf.pos_vert_abs ? "ok" : "warn");

  const sensors = mav.sensor_health || [];
  if (sensors.length === 0) {
    $("vSensors").htmlIfChanged = `<span class="chip ok">All healthy</span>`;
  } else {
    $("vSensors").htmlIfChanged = sensors
      .map((s) => `<span class="chip warn">${escapeHtml(s)}</span>`)
      .join("");
  }

  $("paramArmedNotice").hidden = !mav.armed;
  document.querySelectorAll(".param-input, .btn-save-param").forEach((el) => {
    el.disabled = mav.armed;
  });
}

/* ---------- confirm dialog ---------- */
let confirmCallback = null;
function showConfirm(title, msg, isKill, onOk) {
  $("confirmTitle").textContent = title;
  $("confirmMsg").textContent = msg;
  const okBtn = $("btnConfirmOk");
  okBtn.className = isKill ? "action-btn kill" : "primary";
  okBtn.textContent = isKill ? "EMERGENCY KILL" : "Confirm";
  confirmCallback = onOk;
  $("confirmModal").hidden = false;
}
function hideConfirm() {
  $("confirmModal").hidden = true;
  confirmCallback = null;
}
$("btnConfirmCancel").onclick = hideConfirm;
$("btnConfirmOk").onclick = () => {
  const cb = confirmCallback;
  hideConfirm();
  if (cb) cb();
};
$("confirmModal").addEventListener("click", (e) => {
  if (e.target.id === "confirmModal") hideConfirm();
});

async function execCmd(action) {
  try {
    const r = await api("/api/mav/command", { action, confirm: true });
    const tag = $("vAckResult");
    tag.hidden = false;
    tag.className = "ack-tag " + (r.ok ? "ok" : "bad");
    tag.textContent = `ACK: ${r.result}`;
    clearTimeout(execCmd._t);
    execCmd._t = setTimeout(() => (tag.hidden = true), 6000);
    toast(`${action.toUpperCase()} command: ${r.result}`);
  } catch (e) {
    toast(`Command error: ${e.message}`);
  }
}

function abortFlow() {
  showConfirm("Abort mission", "Switch the autopilot to LAND? The drone will descend where it is.", false, () => {
    showConfirm("Confirm abort", "Send the LAND command now?", false, () => execCmd("abort"));
  });
}
function killFlow() {
  showConfirm("EMERGENCY KILL", "Shut down motors immediately? The vehicle will lose power.", true, () => {
    showConfirm("SECOND CONFIRMATION - KILL", "CONFIRM EMERGENCY KILL? The drone will drop out of the air immediately!", true, () => execCmd("kill"));
  });
}

$("btnAbort").onclick = abortFlow;
$("btnKill").onclick = killFlow;
$("btnKill2").onclick = killFlow;
$("btnArm").onclick = () => {
  showConfirm("Arm Vehicle", "Are you sure you want to ARM the vehicle? Propellers will spin.", false, () => execCmd("arm"));
};
$("btnDisarm").onclick = () => {
  showConfirm("Disarm Vehicle", "Are you sure you want to DISARM the vehicle?", false, () => execCmd("disarm"));
};

/* ---------- MAVLink messages ---------- */
const msgKey = (m) => `${m.time}|${m.text}`;

function mergeMavMsgs(incoming) {
  if (!Array.isArray(incoming) || !incoming.length) return;
  const seen = new Set();
  const merged = [];
  for (const m of [...S.mavMsgs, ...incoming]) {
    if (!m) continue;
    const k = msgKey(m);
    if (!seen.has(k)) { seen.add(k); merged.push(m); }
  }
  merged.sort((a, b) => (b.time || 0) - (a.time || 0));
  if (merged.length > 200) merged.length = 200;
  S.mavMsgs = merged;
  renderMavMsgs();
}

function addMavMsg(m) {
  if (!m) return;
  const k = msgKey(m);
  if (S.mavMsgs.some((x) => msgKey(x) === k)) return;
  S.mavMsgs.unshift(m);
  if (S.mavMsgs.length > 200) S.mavMsgs.pop();
  renderMavMsgs();
}

async function fetchMavState() {
  try {
    const data = await api("/api/mav");
    if (data) {
      if (data.messages && Array.isArray(data.messages)) mergeMavMsgs(data.messages);
      S.mav = data;
      renderMav();
      renderMavPill();
    }
  } catch { /* ignore */ }
}

function renderMavMsgs() {
  const ul = $("vMsgList");
  if (!S.mavMsgs.length) {
    ul.htmlIfChanged = `<li class="empty">No MAVLink messages yet.</li>`;
    $("vMsgCount").textContent = "0 msgs";
    return;
  }
  $("vMsgCount").textContent = `${S.mavMsgs.length} msgs`;
  ul.htmlIfChanged = S.mavMsgs.map((m) => {
    const sev = m.severity ?? 6;
    const cls = sev <= 3 ? "sev-bad" : sev === 4 ? "sev-warn" : "sev-info";
    const isFail = /preflight fail|arming failed/i.test(m.text);
    const d = new Date(m.time * 1000);
    const tStr = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
    return `<li class="v-msg-item ${cls} ${isFail ? "msg-fail" : ""}">
      <time>${tStr}</time>
      <span class="sev-tag">${escapeHtml(m.severity_name || "INFO")}</span>
      <span class="msg-body">${escapeHtml(m.text)}</span>
    </li>`;
  }).join("");
}

/* ---------- parameters ---------- */
async function pollParams() {
  try {
    const r = await api("/api/mav/params");
    S.mavParams = r.params || {};
    S.mavParamsTotal = r.total || 0;
    S.mavParamsFetching = !!r.fetching;
    updateParamProgress(r.count, r.total);
    renderParamsTable();
    if (r.fetching) setTimeout(pollParams, 400);
    else {
      $("btnFetchParams").disabled = false;
      $("btnFetchParams").textContent = "Fetch Parameters";
    }
  } catch {
    $("btnFetchParams").disabled = false;
    $("btnFetchParams").textContent = "Fetch Parameters";
  }
}

function updateParamProgress(count, total) {
  const el = $("paramProgress");
  if (!el) return;
  const num = count !== undefined ? count : Object.keys(S.mavParams).length;
  if (S.mavParamsFetching) el.textContent = `Fetching… ${num}${total ? "/" + total : ""}`;
  else el.textContent = total ? `${num} parameters` : (num ? `${num} parameters` : "");
}

$("btnFetchParams").onclick = async () => {
  $("btnFetchParams").disabled = true;
  $("btnFetchParams").textContent = "Fetching…";
  try {
    await api("/api/mav/params/fetch", {});
    pollParams();
  } catch (e) {
    toast("Fetch error: " + e.message);
    $("btnFetchParams").disabled = false;
    $("btnFetchParams").textContent = "Fetch Parameters";
  }
};

$("paramSearch").oninput = () => renderParamsTable();

function renderParamsTable() {
  const tbody = $("paramTbody");
  const q = ($("paramSearch").value || "").trim().toLowerCase();
  const keys = Object.keys(S.mavParams).sort();
  const filtered = q ? keys.filter((k) => k.toLowerCase().includes(q)) : keys;
  if (!filtered.length) {
    tbody.htmlIfChanged = `<tr><td colspan="3" class="none">${keys.length ? "No matching parameters" : "No parameters loaded. Click Fetch Parameters."}</td></tr>`;
    return;
  }
  const isArmed = S.mav && S.mav.armed;
  tbody.htmlIfChanged = filtered.map((k) => {
    const p = S.mavParams[k];
    const val = p.value !== undefined ? p.value : "";
    return `<tr>
      <td><b>${escapeHtml(k)}</b></td>
      <td><input class="param-input" data-param="${escapeHtml(k)}" value="${escapeHtml(val)}" ${isArmed ? "disabled" : ""}></td>
      <td>
        <button class="ghost sm btn-save-param" data-param="${escapeHtml(k)}" ${isArmed ? "disabled" : ""}>Save</button>
        <span class="param-status" id="pstat-${escapeHtml(k)}"></span>
      </td>
    </tr>`;
  }).join("");
}

$("paramTbody").addEventListener("click", async (e) => {
  const b = e.target.closest(".btn-save-param");
  if (!b) return;
  const name = b.dataset.param;
  const input = $("paramTbody").querySelector(`input[data-param="${name}"]`);
  const stat = $(`pstat-${name}`);
  if (!input || !stat) return;
  b.disabled = true;
  stat.className = "param-status";
  stat.textContent = "Saving…";
  try {
    const r = await api("/api/mav/param", { name, value: input.value });
    stat.className = "param-status ok";
    stat.textContent = `Confirmed: ${r.value}`;
    input.value = r.value;
    if (S.mavParams[name]) S.mavParams[name].value = r.value;
  } catch (err) {
    stat.className = "param-status bad";
    stat.textContent = err.message;
  } finally {
    b.disabled = S.mav && S.mav.armed;
  }
});

/* ---------- camera tools & modal ---------- */
const camSnapBtn = $("btnCamSnap");
if (camSnapBtn) {
  camSnapBtn.onclick = () => {
    if (!S.live.camUrl) {
      toast("No camera frame available to snapshot");
      return;
    }
    const t = lastT();
    const tStr = fmtT(t).replace(":", "m") + "s";
    const filename = `airmouse_snap_${tStr}.jpg`;
    const a = document.createElement("a");
    a.href = S.live.camUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    toast(`Snapshot saved: ${filename}`);
  };
}
const camEnlargeBtn = $("btnCamEnlarge");
if (camEnlargeBtn) camEnlargeBtn.onclick = openCamModal;
const camModalCloseBtn = $("btnCamModalClose");
if (camModalCloseBtn) camModalCloseBtn.onclick = closeCamModal;
const camModalEl = $("camModal");
if (camModalEl) {
  camModalEl.addEventListener("click", (e) => {
    if (e.target.id === "camModal") closeCamModal();
  });
}

/* ---------- lidar toggle ---------- */
const btnToggleLidar = $("btnToggleLidar");
if (btnToggleLidar) {
  btnToggleLidar.onclick = () => {
    S.showLidar = !S.showLidar;
    btnToggleLidar.classList.toggle("on", S.showLidar);
    btnToggleLidar.setAttribute("aria-checked", String(S.showLidar));
    S.dirty = true;
  };
}

/* ---------- drone tab & deploy ---------- */
async function fetchDeployInfo() {
  try {
    const d = await api("/api/deploy");
    S.deploy = d;
    renderDeployInfo();
  } catch { /* ignore */ }
}

function renderDeployInfo() {
  const d = S.deploy;
  if (!d) return;
  const s = d.settings || {};
  const targetInp = $("dTarget");
  const wsInp = $("dRemoteWs");
  if (targetInp && document.activeElement !== targetInp && !targetInp.value) {
    targetInp.value = s.target || "";
  }
  if (wsInp && document.activeElement !== wsInp && !wsInp.value) {
    wsInp.value = s.remote_ws || "";
  }
  const locEl = $("dLocalVer");
  if (locEl) locEl.textContent = d.local_version || "--";
  renderVersionMatch();
  updateDeployBusy(d.busy);
}

function updateDeployBusy(busy) {
  S.deployBusy = !!busy;
  const chip = $("dDeployBusy");
  if (chip) {
    chip.className = busy ? "chip warn" : "chip idle";
    chip.textContent = busy ? "Busy..." : "Idle";
  }
  const btns = ["btnDeployTest", "btnDeployUpload", "btnDeployBuild", "btnDeployStart", "btnDeployStop", "btnDeployLog"];
  btns.forEach((id) => {
    const b = $(id);
    if (b) b.disabled = S.deployBusy;
  });
}

function renderVersionMatch() {
  const f = currentFrame();
  const deployedVer = (f && f.health && f.health.code_version) || "--";
  const depEl = $("dDeployedVer");
  if (depEl) depEl.textContent = deployedVer;

  const localVer = (S.deploy && S.deploy.local_version) || "";
  const badge = $("dVersionBadge");
  if (!badge) return;

  if (deployedVer === "--" || !localVer) {
    badge.className = "chip idle";
    badge.textContent = "--";
    return;
  }

  // Versions are "<commit>[-dirty] <UTC time>"; the time is when it was computed, so compare
  // only the commit. A -dirty tree can still differ in content; the label says so.
  const depCommit = deployedVer.trim().split(/\s+/)[0];
  const locCommit = localVer.trim().split(/\s+/)[0];
  const match = depCommit !== "" && depCommit === locCommit;
  if (match) {
    badge.className = "chip ok";
    badge.textContent = depCommit.endsWith("-dirty") ? "Same commit (uncommitted edits)" : "Matches";
  } else {
    badge.className = "chip warn";
    badge.textContent = "Differs";
  }
}

function renderDroneHealth() {
  const f = currentFrame();
  const health = f && f.health && typeof f.health === "object" ? f.health : null;
  const pi = health && health.pi ? health.pi : {};

  const cpuEl = $("dCpu");
  if (cpuEl) cpuEl.textContent = pi.cpu_pct != null ? `${Number(pi.cpu_pct).toFixed(1)} %` : "-- %";
  const tempEl = $("dTemp");
  if (tempEl) tempEl.textContent = pi.temp_c != null ? `${Number(pi.temp_c).toFixed(1)} °C` : "-- °C";
  const memEl = $("dMem");
  if (memEl) memEl.textContent = pi.mem_pct != null ? `${Number(pi.mem_pct).toFixed(1)} %` : "-- %";
  const diskEl = $("dDisk");
  if (diskEl) diskEl.textContent = pi.disk_free_gb != null ? `${Number(pi.disk_free_gb).toFixed(1)} GB` : "-- GB";
  const upEl = $("dUptime");
  if (upEl) upEl.textContent = pi.uptime_s != null ? fmtT(pi.uptime_s) : "--";

  const rngEl = $("dRange");
  if (rngEl) rngEl.textContent = health && health.range_m != null ? `${Number(health.range_m).toFixed(2)} m` : "-- m";
  const roll = health && health.roll_deg != null ? `${Number(health.roll_deg).toFixed(1)}°` : "--°";
  const pitch = health && health.pitch_deg != null ? `${Number(health.pitch_deg).toFixed(1)}°` : "--°";
  const attEl = $("dAtt");
  if (attEl) attEl.textContent = `${roll} / ${pitch}`;

  const vx = health && health.vx != null ? Number(health.vx).toFixed(2) : "--";
  const vy = health && health.vy != null ? Number(health.vy).toFixed(2) : "--";
  const velEl = $("dVel");
  if (velEl) velEl.textContent = `${vx}, ${vy} m/s`;

  renderVersionMatch();

  // Topic rates table
  const topics = (health && health.topics) || {};
  const tbody = $("dTopicTbody");
  if (tbody) {
    const allTopics = Object.keys({ ...NORMAL_TOPIC_RATES, ...topics }).sort();
    if (!allTopics.length || !health) {
      tbody.htmlIfChanged = `<tr><td colspan="4" class="none">Waiting for telemetry</td></tr>`;
    } else {
      tbody.htmlIfChanged = allTopics.map((name) => {
        const rate = topics[name];
        const norm = NORMAL_TOPIC_RATES[name] || "--";
        let statusHtml = `<span class="chip idle sm">Unknown</span>`;
        let rateStr = "--";
        if (rate != null) {
          const rNum = Number(rate);
          rateStr = `${rNum.toFixed(1)} Hz`;
          const isWarn = typeof norm === "number" ? (rNum < norm / 2 || rNum === 0) : false;
          statusHtml = `<span class="chip ${isWarn ? "warn" : "ok"} sm">${isWarn ? "Warn" : "OK"}</span>`;
        }
        return `<tr>
          <td><b>${escapeHtml(name)}</b></td>
          <td>${rateStr}</td>
          <td>${typeof norm === "number" ? norm.toFixed(1) + " Hz" : norm}</td>
          <td>${statusHtml}</td>
        </tr>`;
      }).join("");
    }
  }

  // Active ROS nodes list
  const nodes = (health && Array.isArray(health.nodes)) ? health.nodes : [];
  const nodeList = $("dNodeList");
  if (nodeList) {
    const nodeCountEl = $("dNodeCount");
    if (nodeCountEl) nodeCountEl.textContent = `${nodes.length} node${nodes.length === 1 ? "" : "s"}`;
    if (!nodes.length) {
      nodeList.htmlIfChanged = `<span class="muted sm none">Waiting for telemetry</span>`;
    } else {
      nodeList.htmlIfChanged = nodes.map((n) => `<span class="node-chip">${escapeHtml(n)}</span>`).join("");
    }
  }

  checkDeploySafetyNotice();
}

function checkDeploySafetyNotice() {
  const isArmed = S.mav && S.mav.armed;
  const f = currentFrame();
  const st = f && f.mission && typeof f.mission === "object" ? f.mission.state : null;
  const lockedStates = ["EXPLORE", "NAVIGATE", "RECOVER", "RETURN"];
  const isNavigating = st && lockedStates.includes(String(st).toUpperCase());
  const notice = $("dLockReason");
  if (!notice) return;

  if (isArmed) {
    notice.hidden = false;
    notice.textContent = "Safety lock: Deploy actions (upload, build, stop) are refused while vehicle is armed.";
  } else if (isNavigating) {
    notice.hidden = false;
    notice.textContent = `Safety lock: Deploy actions (upload, build, stop) are refused during mission flight (${st}).`;
  } else if (!notice.dataset.manual) {
    notice.hidden = true;
  }
}

async function runDeploy(action) {
  updateDeployBusy(true);
  const notice = $("dLockReason");
  if (notice) {
    notice.hidden = true;
    delete notice.dataset.manual;
  }

  appendDeployConsole(`>>> Requesting action: ${action}...`);
  try {
    const res = await api("/api/deploy/run", { action });
    if (!res.ok) {
      if (res.error) {
        if (notice) {
          notice.hidden = false;
          notice.dataset.manual = "1";
          notice.textContent = res.error;
        }
        appendDeployConsole(`[ERROR] ${res.error}`);
        toast(res.error);
      }
      updateDeployBusy(false);
    } else {
      toast(`Action '${action}' started`);
    }
  } catch (err) {
    if (notice) {
      notice.hidden = false;
      notice.dataset.manual = "1";
      notice.textContent = err.message;
    }
    appendDeployConsole(`[ERROR] ${err.message}`);
    toast(err.message);
    updateDeployBusy(false);
  }
}

function appendDeployConsole(line) {
  S.deployLogs.push(line);
  if (S.deployLogs.length > 1000) S.deployLogs.shift();
  const el = $("dConsole");
  if (el) el.textContent = S.deployLogs.join("\n");
  const wrap = $("dConsoleWrap");
  if (wrap) wrap.scrollTop = wrap.scrollHeight;
}

function handleDeployEvent(d) {
  if (d.line) {
    appendDeployConsole(d.line);
  }
  if (d.done) {
    updateDeployBusy(false);
    const summary = d.ok
      ? `[OK] Finished action: ${d.action} (exit code ${d.exit_code ?? 0})`
      : `[FAILED] Action '${d.action}' failed (exit code ${d.exit_code ?? -1})`;
    appendDeployConsole(summary);
    toast(summary);
    fetchDeployInfo();
  }
}

const saveDeployBtn = $("btnSaveDeploySettings");
if (saveDeployBtn) {
  saveDeployBtn.onclick = async () => {
    const target = $("dTarget").value.trim();
    const remote_ws = $("dRemoteWs").value.trim();
    try {
      await api("/api/deploy/settings", { target, remote_ws });
      toast("Deploy settings saved");
      fetchDeployInfo();
    } catch (e) {
      toast("Save failed: " + e.message);
    }
  };
}

const btnDeployTest = $("btnDeployTest");
if (btnDeployTest) btnDeployTest.onclick = () => runDeploy("test");

const btnDeployUpload = $("btnDeployUpload");
if (btnDeployUpload) {
  btnDeployUpload.onclick = () => {
    showConfirm("Upload Code", "Upload workspace code to the drone companion computer? (Step 1 of 2)", false, () => {
      showConfirm("Confirm Code Upload", "Confirm uploading to drone? Existing src files on the Pi will be overwritten. (Step 2 of 2)", false, () => runDeploy("upload"));
    });
  };
}

const btnDeployBuild = $("btnDeployBuild");
if (btnDeployBuild) {
  btnDeployBuild.onclick = () => {
    showConfirm("Build Workspace", "Run colcon build on the drone? (Step 1 of 2)", false, () => {
      showConfirm("Confirm Build", "Confirm running build on the Pi? This compiles nidar_explore and nidar_sensors. (Step 2 of 2)", false, () => runDeploy("build"));
    });
  };
}

const btnDeployStart = $("btnDeployStart");
if (btnDeployStart) btnDeployStart.onclick = () => runDeploy("start");

const btnDeployStop = $("btnDeployStop");
if (btnDeployStop) {
  btnDeployStop.onclick = () => {
    showConfirm("Stop Stack", "Stop the running GCS bridge / exploration stack on the drone? (Step 1 of 2)", false, () => {
      showConfirm("Confirm Stop Stack", "Confirm killing the drone processes? (Step 2 of 2)", true, () => runDeploy("stop"));
    });
  };
}

const btnDeployLog = $("btnDeployLog");
if (btnDeployLog) btnDeployLog.onclick = () => runDeploy("log");

const btnClearConsole = $("btnClearConsole");
if (btnClearConsole) {
  btnClearConsole.onclick = () => {
    S.deployLogs = [];
    const el = $("dConsole");
    if (el) el.textContent = "";
  };
}
loadTokens();
resetMapFit();
window.addEventListener("resize", () => {
  resetMapFit();
  S.dirty = true;
});
matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => {
  loadTokens();
  S.dirty = true;
});

connectStream();
pollStatus();
fetchMavState();
fetchArena();
setInterval(pollStatus, 1000);
refreshFlights();
requestAnimationFrame(render);
