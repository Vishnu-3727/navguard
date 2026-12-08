(() => {
  "use strict";

  const EM_DASH = "—";
  const STAGES = ["requested", "injected", "detected", "response", "recovery"];
  const FAULT_ORDER = [
    "gps_degrade",
    "telemetry_loss",
    "estimator_freeze",
    "estimator_crash",
    "invalid_command",
    "extreme_command",
    "packet_duplicate",
    "packet_delay",
    "comm_interrupt",
    "worker_restart",
  ];

  const FAULT_CODES = {
    gps_degrade: "F01",
    telemetry_loss: "F02",
    estimator_freeze: "F03",
    estimator_crash: "F04",
    invalid_command: "F05",
    extreme_command: "F07",
    packet_duplicate: "F08",
    packet_delay: "F10",
    comm_interrupt: "F11",
    worker_restart: "F14",
  };

  const STATE_CLASS = {
    NORMAL: "state-normal",
    DEGRADED: "state-degraded",
    FAILSAFE: "state-failsafe",
    RECOVERY_LOCKOUT: "state-lockout",
    INIT: "state-init",
  };

  const DEFAULT_PROCS = [
    { name: "safety_rm", pid: EM_DASH, prio: "FIFO —", p99: EM_DASH },
    { name: "telemetry", pid: EM_DASH, prio: EM_DASH, p99: EM_DASH },
    { name: "estimator", pid: EM_DASH, prio: EM_DASH, p99: EM_DASH },
    { name: "supervisor", pid: EM_DASH, prio: EM_DASH, p99: EM_DASH },
  ];

  const rootStyle = getComputedStyle(document.documentElement);
  const readToken = (name) => rootStyle.getPropertyValue(name).trim();

  const COLORS = {
    paper2: readToken("--color-paper-2"),
    mapGrid: readToken("--color-map-grid"),
    rule: readToken("--color-rule"),
    muted: readToken("--color-muted"),
    ink: readToken("--color-ink"),
    advisory: readToken("--color-advisory"),
    state: {
      NORMAL: readToken("--state-normal"),
      DEGRADED: readToken("--state-degraded"),
      FAILSAFE: readToken("--state-failsafe"),
      RECOVERY_LOCKOUT: readToken("--state-lockout"),
      INIT: readToken("--state-init"),
    },
  };

  const el = {
    sourceChip: document.getElementById("source-chip"),
    topTarget: document.getElementById("top-target"),
    streamTelem: document.getElementById("stream-telem"),
    streamDecision: document.getElementById("stream-decision"),
    streamStatus: document.getElementById("stream-status"),
    topUptime: document.getElementById("top-uptime"),
    btnHelp: document.getElementById("btn-help"),
    btnReset: document.getElementById("btn-reset"),
    helpOverlay: document.getElementById("help-overlay"),
    btnHelpClose: document.getElementById("btn-help-close"),
    resetConfirmOverlay: document.getElementById("reset-confirm-overlay"),
    btnResetConfirm: document.getElementById("btn-reset-confirm"),
    btnResetCancel: document.getElementById("btn-reset-cancel"),
    stateWord: document.getElementById("state-word"),
    stateReason: document.getElementById("state-reason"),
    activeFaultPill: document.getElementById("active-fault-pill"),
    lockoutPrompt: document.getElementById("lockout-prompt"),
    stateFallback: document.getElementById("state-fallback"),
    stateNext: document.getElementById("state-next"),
    stateRestarts: document.getElementById("state-restarts"),
    recTelem: document.getElementById("rec-telem"),
    recWorker: document.getElementById("rec-worker"),
    recHb: document.getElementById("rec-hb"),
    recHold: document.getElementById("rec-hold"),
    recHoldBar: document.getElementById("rec-hold-bar"),
    timelineBar: document.getElementById("timeline-bar"),
    timelineLabels: document.getElementById("timeline-labels"),
    gpVx: document.getElementById("gp-vx"),
    gpVy: document.getElementById("gp-vy"),
    gpVz: document.getElementById("gp-vz"),
    gpYaw: document.getElementById("gp-yaw"),
    gaVx: document.getElementById("ga-vx"),
    gaVy: document.getElementById("ga-vy"),
    gaVz: document.getElementById("ga-vz"),
    gaYaw: document.getElementById("ga-yaw"),
    gaDec: document.getElementById("ga-dec"),
    gaDecBadge: document.getElementById("ga-dec-badge"),
    gaDecText: document.getElementById("ga-dec-text"),
    gTelemVal: document.getElementById("g-telem-val"),
    gTelemBar: document.getElementById("g-telem-bar"),
    gHbVal: document.getElementById("g-hb-val"),
    gHbBar: document.getElementById("g-hb-bar"),
    gGpsVal: document.getElementById("g-gps-val"),
    gGpsBar: document.getElementById("g-gps-bar"),
    gConfVal: document.getElementById("g-conf-val"),
    gConfBar: document.getElementById("g-conf-bar"),
    faultList: document.getElementById("fault-list"),
    btnRunSuite: document.getElementById("btn-run-suite"),
    btnStopSuite: document.getElementById("btn-stop-suite"),
    btnLockoutDrill: document.getElementById("btn-lockout-drill"),
    suiteWaitNote: document.getElementById("suite-wait-note"),
    suiteSummary: document.getElementById("suite-summary"),
    suiteTotal: document.getElementById("suite-total"),
    suiteRows: document.getElementById("suite-rows"),
    mapCoords: document.getElementById("map-coords"),
    mapCanvas: document.getElementById("map-canvas"),
    rtP50: document.getElementById("rt-p50"),
    rtP50Bar: document.getElementById("rt-p50-bar"),
    rtP95: document.getElementById("rt-p95"),
    rtP95Bar: document.getElementById("rt-p95-bar"),
    rtP99: document.getElementById("rt-p99"),
    rtP99Bar: document.getElementById("rt-p99-bar"),
    rtMax: document.getElementById("rt-max"),
    rtMaxBar: document.getElementById("rt-max-bar"),
    rtMisses: document.getElementById("rt-misses"),
    rtStress: document.getElementById("rt-stress"),
    rtBaselineRow: document.getElementById("rt-baseline-row"),
    rtDp99: document.getElementById("rt-dp99"),
    rtDmax: document.getElementById("rt-dmax"),
    btnCpuStress: document.getElementById("btn-cpu-stress"),
    btnPinBaseline: document.getElementById("btn-pin-baseline"),
    rtControlsNote: document.getElementById("rt-controls-note"),
    rtUnavailable: document.getElementById("rt-unavailable"),
    procsNote: document.getElementById("procs-note"),
    procsGrid: document.getElementById("procs-grid"),
    eventFilters: document.getElementById("event-filters"),
    eventLog: document.getElementById("event-log"),
  };

  const faultRows = new Map();
  let mapWidth = 0;
  let mapHeight = 0;
  let lastTimelineKey = null;
  let lastProcsKey = null;
  let lastEventsKey = null;
  let lastSuiteKey = null;
  let lastRealtime = null;
  let pinnedBaseline = null;
  let activeEventFilter = "ALL";
  let lastSnap = null;
  let currentStateName = null;
  let lastFocusBeforeModal = null;

  if (typeof ResizeObserver === "function" && el.mapCanvas) {
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const cr = entry.contentRect;
        if (cr.width > 0 && cr.height > 0) {
          mapWidth = Math.max(200, Math.floor(cr.width));
          mapHeight = Math.max(150, Math.floor(cr.height));
        }
      }
    });
    ro.observe(el.mapCanvas);
  }

  function fmtTime(sec) {
    if (sec === null || sec === undefined) return EM_DASH;
    const mins = Math.floor(sec / 60);
    const rem = (sec % 60).toFixed(1).padStart(4, "0");
    return `${String(mins).padStart(2, "0")}:${rem}`;
  }

  function fmtNum2(v, nullLabel = EM_DASH) {
    if (v === null || v === undefined) return nullLabel;
    return Number(v).toFixed(2);
  }

  function getStateColor(stateName) {
    return COLORS.state[stateName] || COLORS.state.INIT;
  }

  function createStateGlyph(stateName, className = "state-glyph") {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", className);
    let shape;
    if (stateName === "NORMAL") {
      shape = document.createElementNS(ns, "circle");
      shape.setAttribute("cx", "8");
      shape.setAttribute("cy", "8");
      shape.setAttribute("r", "5.5");
      shape.setAttribute("fill", "none");
      shape.setAttribute("stroke", "currentColor");
      shape.setAttribute("stroke-width", "2");
    } else if (stateName === "DEGRADED") {
      shape = document.createElementNS(ns, "polygon");
      shape.setAttribute("points", "8,2 14.5,13.5 1.5,13.5");
      shape.setAttribute("fill", "currentColor");
    } else if (stateName === "FAILSAFE") {
      shape = document.createElementNS(ns, "rect");
      shape.setAttribute("x", "2.5");
      shape.setAttribute("y", "2.5");
      shape.setAttribute("width", "11");
      shape.setAttribute("height", "11");
      shape.setAttribute("fill", "currentColor");
    } else if (stateName === "RECOVERY_LOCKOUT") {
      shape = document.createElementNS(ns, "polygon");
      shape.setAttribute("points", "8,1.5 14.5,8 8,14.5 1.5,8");
      shape.setAttribute("fill", "currentColor");
    } else {
      shape = document.createElementNS(ns, "line");
      shape.setAttribute("x1", "3");
      shape.setAttribute("y1", "8");
      shape.setAttribute("x2", "13");
      shape.setAttribute("y2", "8");
      shape.setAttribute("stroke", "currentColor");
      shape.setAttribute("stroke-width", "2");
    }
    svg.appendChild(shape);
    return svg;
  }

  function createSeverityGlyph(severity) {
    if (severity === "ALARM") return createStateGlyph("FAILSAFE", "event-glyph");
    if (severity === "WARN") return createStateGlyph("DEGRADED", "event-glyph");
    return createStateGlyph("INIT", "event-glyph");
  }

  function renderStreamPill(pillEl, stream) {
    if (!pillEl) return;
    const valEl = pillEl.querySelector(".stream-val");
    if (!valEl) return;
    if (!stream || stream.age_ms === null || stream.age_ms === undefined) {
      valEl.textContent = EM_DASH;
      pillEl.classList.remove("is-stale");
      return;
    }
    const hzStr = `${Math.round(stream.hz || 0)} Hz`;
    if (stream.stale || stream.age_ms > 500) {
      valEl.textContent = `STALE ${stream.age_ms} ms`;
      pillEl.classList.add("is-stale");
    } else {
      valEl.textContent = `${hzStr} ${stream.age_ms} ms`;
      pillEl.classList.remove("is-stale");
    }
  }

  function decisionClass(action) {
    if (action === "PASS") return "";
    if (action === "CLAMP") return "state-degraded";
    if (action) return "state-failsafe";
    return "";
  }

  function buildFaultRows(faults) {
    if (faultRows.size > 0) return;
    const mid = Math.ceil(FAULT_ORDER.length / 2);
    const cols = [0, 1].map((colIdx) => {
      const col = document.createElement("div");
      col.className = `fault-col fault-col-${colIdx + 1}`;
      const head = document.createElement("div");
      head.className = "fault-table-head";
      ["", "req", "inj", "det", "resp", "rec"].forEach((title) => {
        const h = document.createElement("span");
        h.textContent = title;
        head.appendChild(h);
      });
      col.appendChild(head);
      el.faultList.appendChild(col);
      return col;
    });

    FAULT_ORDER.forEach((name, idx) => {
      const spec = faults[name] || {
        name,
        code: FAULT_CODES[name] || `F${String(idx + 1).padStart(2, "0")}`,
        label: name,
      };
      const shortcut = idx === 9 ? "0" : String(idx + 1);

      const row = document.createElement("div");
      row.className = "fault-row";

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fault-btn";
      btn.dataset.fault = name;
      const nameSpan = document.createElement("span");
      nameSpan.textContent = `${spec.code} ${spec.label}`;
      const keySup = document.createElement("sup");
      keySup.className = "fault-key muted";
      keySup.textContent = shortcut;
      btn.appendChild(nameSpan);
      btn.appendChild(keySup);
      btn.addEventListener("click", () => triggerFault(name));
      row.appendChild(btn);

      const stageEls = {};
      STAGES.forEach((stage) => {
        const cell = document.createElement("span");
        cell.className = "fault-stage muted";
        cell.textContent = EM_DASH;
        row.appendChild(cell);
        stageEls[stage] = cell;
      });

      const err = document.createElement("div");
      err.className = "fault-err";
      err.hidden = true;
      row.appendChild(err);

      const targetCol = idx < mid ? cols[0] : cols[1];
      targetCol.appendChild(row);
      faultRows.set(name, { btn, stageEls, err });
    });
  }

  async function triggerFault(name) {
    try {
      const resp = await fetch(`/fault/${encodeURIComponent(name)}`, { method: "POST" });
      if (!resp.ok) {
        const ui = faultRows.get(name);
        if (ui) {
          ui.btn.dataset.state = "error";
          ui.err.textContent = `HTTP ${resp.status}`;
          ui.err.hidden = false;
        }
      }
    } catch (e) {
      const ui = faultRows.get(name);
      if (ui) {
        ui.btn.dataset.state = "error";
        ui.err.textContent = String(e);
        ui.err.hidden = false;
      }
    }
  }

  async function postAction(path) {
    try {
      await fetch(path, { method: "POST" });
    } catch (_) {
      // SSE will reflect target state
    }
  }

  function openModal(overlay, focusTarget) {
    if (!overlay || !overlay.hidden) return;
    lastFocusBeforeModal = document.activeElement;
    overlay.hidden = false;
    if (focusTarget) focusTarget.focus();
  }

  function closeModal(overlay) {
    if (!overlay || overlay.hidden) return;
    overlay.hidden = true;
    if (lastFocusBeforeModal && typeof lastFocusBeforeModal.focus === "function") {
      lastFocusBeforeModal.focus();
    }
    lastFocusBeforeModal = null;
  }

  function trapFocus(overlay, ev) {
    if (ev.key !== "Tab" || !overlay || overlay.hidden) return;
    const focusables = Array.from(
      overlay.querySelectorAll('button:not([disabled]), [href], [tabindex]:not([tabindex="-1"])')
    );
    if (focusables.length === 0) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (ev.shiftKey && document.activeElement === first) {
      ev.preventDefault();
      last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) {
      ev.preventDefault();
      first.focus();
    }
  }

  document.addEventListener("click", (ev) => {
    const btn = ev.target && ev.target.closest ? ev.target.closest("button") : null;
    if (btn && ev.detail > 0) {
      btn.blur();
    }
  });

  if (el.btnHelp) {
    el.btnHelp.addEventListener("click", () => openModal(el.helpOverlay, el.btnHelpClose));
  }
  if (el.btnHelpClose) {
    el.btnHelpClose.addEventListener("click", () => closeModal(el.helpOverlay));
  }
  if (el.helpOverlay) {
    el.helpOverlay.addEventListener("click", (ev) => {
      if (ev.target === el.helpOverlay) closeModal(el.helpOverlay);
    });
    el.helpOverlay.addEventListener("keydown", (ev) => trapFocus(el.helpOverlay, ev));
  }
  if (el.btnResetCancel) {
    el.btnResetCancel.addEventListener("click", () => closeModal(el.resetConfirmOverlay));
  }
  if (el.btnResetConfirm) {
    el.btnResetConfirm.addEventListener("click", () => {
      postAction("/reset");
      closeModal(el.resetConfirmOverlay);
    });
  }
  if (el.resetConfirmOverlay) {
    el.resetConfirmOverlay.addEventListener("click", (ev) => {
      if (ev.target === el.resetConfirmOverlay) closeModal(el.resetConfirmOverlay);
    });
    el.resetConfirmOverlay.addEventListener("keydown", (ev) => trapFocus(el.resetConfirmOverlay, ev));
  }

  if (el.eventFilters) {
    el.eventFilters.addEventListener("click", (ev) => {
      const btn = ev.target && ev.target.closest ? ev.target.closest(".filter-chip") : null;
      if (!btn) return;
      activeEventFilter = btn.dataset.filter || "ALL";
      el.eventFilters.querySelectorAll(".filter-chip").forEach((chip) => {
        chip.setAttribute("aria-pressed", chip === btn ? "true" : "false");
      });
      lastEventsKey = null;
      if (lastSnap) renderEvents(lastSnap);
    });
  }

  el.btnReset.addEventListener("click", () => postAction("/reset"));
  el.btnRunSuite.addEventListener("click", () => postAction("/suite"));
  el.btnStopSuite.addEventListener("click", () => postAction("/suite/stop"));
  el.btnLockoutDrill.addEventListener("click", () => postAction("/lockout-drill"));
  el.btnCpuStress.addEventListener("click", () => {
    const on = !(lastRealtime && lastRealtime.stress);
    postAction(on ? "/stress/on" : "/stress/off");
  });
  el.btnPinBaseline.addEventListener("click", () => {
    if (!lastRealtime || lastRealtime.loop_p99_us == null || lastRealtime.loop_max_us == null) {
      return;
    }
    pinnedBaseline = {
      p99: lastRealtime.loop_p99_us,
      max: lastRealtime.loop_max_us,
    };
    renderRealtime(lastRealtime, true);
  });

  document.addEventListener("keydown", (ev) => {
    if (el.helpOverlay && !el.helpOverlay.hidden) {
      if (ev.key === "Escape" || ev.key === "?") {
        ev.preventDefault();
        closeModal(el.helpOverlay);
      }
      return;
    }
    if (el.resetConfirmOverlay && !el.resetConfirmOverlay.hidden) {
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeModal(el.resetConfirmOverlay);
      }
      return;
    }
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key === "?") {
      ev.preventDefault();
      openModal(el.helpOverlay, el.btnHelpClose);
    } else if (ev.key >= "1" && ev.key <= "9") {
      const idx = Number(ev.key) - 1;
      if (FAULT_ORDER[idx]) triggerFault(FAULT_ORDER[idx]);
    } else if (ev.key === "0") {
      triggerFault(FAULT_ORDER[9]);
    } else if (ev.key === "r" || ev.key === "R") {
      if (currentStateName === "RECOVERY_LOCKOUT") {
        ev.preventDefault();
        openModal(el.resetConfirmOverlay, el.btnResetConfirm);
      }
    } else if (ev.key === "s" || ev.key === "S") {
      ev.preventDefault();
      postAction("/suite");
    }
  });

  function drawMap(path, drone) {
    const canvas = el.mapCanvas;
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    let cssW = mapWidth;
    let cssH = mapHeight;
    if (cssW <= 0 || cssH <= 0) {
      const rect = canvas.getBoundingClientRect();
      cssW = Math.max(200, Math.floor(rect.width));
      cssH = Math.max(150, Math.floor(rect.height));
      mapWidth = cssW;
      mapHeight = cssH;
    }
    const w = Math.max(200, Math.floor(cssW * dpr));
    const h = Math.max(150, Math.floor(cssH * dpr));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }

    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = COLORS.paper2;
    ctx.fillRect(0, 0, w, h);

    // Auto-fit bounds to path + home (0, 0) + drone with margin
    let minE = 0;
    let maxE = 0;
    let minN = 0;
    let maxN = 0;
    if (path) {
      for (const p of path) {
        if (p.e < minE) minE = p.e;
        if (p.e > maxE) maxE = p.e;
        if (p.n < minN) minN = p.n;
        if (p.n > maxN) maxN = p.n;
      }
    }
    if (drone) {
      if (drone.e < minE) minE = drone.e;
      if (drone.e > maxE) maxE = drone.e;
      if (drone.n < minN) minN = drone.n;
      if (drone.n > maxN) maxN = drone.n;
    }

    const rawSpanE = Math.max(10, maxE - minE);
    const rawSpanN = Math.max(10, maxN - minN);
    const midE = (minE + maxE) * 0.5;
    const midN = (minN + maxN) * 0.5;
    const margin = 1.25;
    const scale = Math.min(w / (rawSpanE * margin), h / (rawSpanN * margin));
    const toX = (east) => w * 0.5 + (east - midE) * scale;
    const toY = (north) => h * 0.5 - (north - midN) * scale;

    const worldLeft = midE - (w * 0.5) / scale;
    const worldRight = midE + (w * 0.5) / scale;
    const worldBottom = midN - (h * 0.5) / scale;
    const worldTop = midN + (h * 0.5) / scale;
    const startE = Math.floor(worldLeft / 10) * 10;
    const endE = Math.ceil(worldRight / 10) * 10;
    const startN = Math.floor(worldBottom / 10) * 10;
    const endN = Math.ceil(worldTop / 10) * 10;

    ctx.strokeStyle = COLORS.mapGrid;
    ctx.lineWidth = 1;
    for (let m = startE; m <= endE; m += 10) {
      const gx = toX(m);
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx, h);
      ctx.stroke();
    }
    for (let m = startN; m <= endN; m += 10) {
      const gy = toY(m);
      ctx.beginPath();
      ctx.moveTo(0, gy);
      ctx.lineTo(w, gy);
      ctx.stroke();
    }

    // Home marker at (0, 0)
    const hx = toX(0);
    const hy = toY(0);
    ctx.fillStyle = COLORS.muted;
    ctx.font = `${Math.round(13 * dpr)}px sans-serif`;
    ctx.fillText("⌂", hx - 5 * dpr, hy + 4 * dpr);

    // Path segments: NORMAL in neutral ink, others in their state colour
    if (path && path.length > 1) {
      ctx.lineWidth = 2 * dpr;
      for (let i = 1; i < path.length; i++) {
        const prev = path[i - 1];
        const curr = path[i];
        const st = curr.state;
        ctx.strokeStyle = !st || st === "NORMAL" ? COLORS.ink : getStateColor(st);
        ctx.setLineDash(st === "DEGRADED" ? [6 * dpr, 4 * dpr] : []);
        ctx.beginPath();
        ctx.moveTo(toX(prev.e), toY(prev.n));
        ctx.lineTo(toX(curr.e), toY(curr.n));
        ctx.stroke();
      }
      ctx.setLineDash([]);
    }

    // Drone glyph + heading
    if (drone) {
      const dx = toX(drone.e);
      const dy = toY(drone.n);
      const heading = Math.atan2(drone.ve || 0, drone.vn || 0.001);
      ctx.save();
      ctx.translate(dx, dy);
      ctx.rotate(heading);
      ctx.fillStyle = COLORS.ink;
      const r = 6 * dpr;
      ctx.beginPath();
      ctx.moveTo(0, -r * 1.4);
      ctx.lineTo(r * 0.9, r);
      ctx.lineTo(-r * 0.9, r);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }
  }

  function renderTimeline(timeline, uptimeMs, faultTicks) {
    const nowLabel = Array.isArray(timeline) && timeline.length > 0
      ? fmtTime((uptimeMs ?? timeline[timeline.length - 1].t_start_ms) / 1000)
      : EM_DASH;
    const key = JSON.stringify([timeline || null, faultTicks || null, nowLabel]);
    if (key === lastTimelineKey) return;
    lastTimelineKey = key;

    if (!Array.isArray(timeline) || timeline.length === 0) {
      el.timelineBar.replaceChildren();
      const empty = document.createElement("span");
      empty.textContent = EM_DASH;
      el.timelineLabels.replaceChildren(empty);
      return;
    }

    const nowMs = uptimeMs ?? timeline[timeline.length - 1].t_start_ms;
    const startMs = timeline[0].t_start_ms;
    const span = Math.max(1, nowMs - startMs);

    const barFrag = document.createDocumentFragment();
    timeline.forEach((seg, idx) => {
      const segEnd = idx + 1 < timeline.length ? timeline[idx + 1].t_start_ms : nowMs;
      const pct = Math.max(0.5, ((segEnd - seg.t_start_ms) / span) * 100);
      const div = document.createElement("div");
      const segSlug = String(seg.state || "INIT").toLowerCase();
      div.className = `timeline-seg timeline-seg-${segSlug}`;
      div.style.width = `${pct.toFixed(2)}%`;
      div.title = `${seg.state} ${fmtTime(seg.t_start_ms / 1000)}`;
      barFrag.appendChild(div);
    });
    if (Array.isArray(faultTicks)) {
      const visibleTicks = faultTicks
        .filter((tick) => tick.t_ms >= startMs)
        .map((tick) => {
          const leftPct = Math.max(0, Math.min(99.5, ((tick.t_ms - startMs) / span) * 100));
          return { tick, leftPct };
        });

      // Place labels newest-first on 2 rows; omit label (keep mark) if both rows overlap.
      const labelWidthPct = 5.5;
      const placedByRow = [[], []];
      const placements = new Array(visibleTicks.length);
      for (let i = visibleTicks.length - 1; i >= 0; i--) {
        const { leftPct } = visibleTicks[i];
        const alignLeft = leftPct > 93;
        const x0 = alignLeft ? leftPct - labelWidthPct : leftPct;
        const x1 = alignLeft ? leftPct : leftPct + labelWidthPct;
        let chosenRow = -1;
        for (let r = 0; r < 2; r++) {
          const overlaps = placedByRow[r].some(([a, b]) => x0 < b && x1 > a);
          if (!overlaps) {
            chosenRow = r;
            placedByRow[r].push([x0, x1]);
            break;
          }
        }
        placements[i] = { row: chosenRow, alignLeft };
      }

      visibleTicks.forEach(({ tick, leftPct }, i) => {
        const mark = document.createElement("span");
        mark.className = "timeline-tick";
        mark.style.left = `${leftPct.toFixed(2)}%`;
        mark.title = `${tick.code} ${tick.name} at ${fmtTime(tick.t_ms / 1000)}`;
        const { row, alignLeft } = placements[i];
        if (row !== -1) {
          const lbl = document.createElement("span");
          lbl.className = `timeline-tick-label is-row-${row}${alignLeft ? " is-left" : ""}`;
          lbl.textContent = tick.code;
          mark.appendChild(lbl);
        }
        barFrag.appendChild(mark);
      });
    }
    el.timelineBar.replaceChildren(barFrag);

    // Show up to 4 transition labels + "now" on the right
    const sample = timeline.length <= 4
      ? timeline
      : [timeline[0], timeline[Math.floor(timeline.length / 2)], timeline[timeline.length - 1]];
    const labelFrag = document.createDocumentFragment();
    sample.forEach((seg) => {
      const spanEl = document.createElement("span");
      const cls = seg.state === "FAILSAFE" || seg.state === "DEGRADED" || seg.state === "RECOVERY_LOCKOUT"
        ? STATE_CLASS[seg.state]
        : "";
      if (cls) spanEl.className = cls;
      spanEl.textContent = `${seg.state} ${fmtTime(seg.t_start_ms / 1000)}`;
      labelFrag.appendChild(spanEl);
    });
    const nowSpan = document.createElement("span");
    nowSpan.textContent = `now ${fmtTime(nowMs / 1000)}`;
    labelFrag.appendChild(nowSpan);
    el.timelineLabels.replaceChildren(labelFrag);
  }

  function renderGauge(valEl, barEl, value, limit, isUpperBound) {
    const card = valEl.closest(".gauge-card");
    if (value === null || value === undefined) {
      valEl.textContent = EM_DASH;
      barEl.style.width = "0%";
      barEl.style.background = COLORS.state.INIT;
      if (card) card.classList.remove("is-warn", "is-fault");
      return;
    }
    valEl.textContent = String(value);
    if (isUpperBound) {
      const pct = Math.max(0, Math.min(100, (value / limit) * 100));
      const ok = value <= limit;
      barEl.style.width = `${pct.toFixed(0)}%`;
      barEl.style.background = ok ? COLORS.muted : COLORS.state.FAILSAFE;
      if (card) {
        card.classList.toggle("is-fault", !ok);
        card.classList.remove("is-warn");
      }
    } else {
      const pct = Math.max(0, Math.min(100, value));
      const ok = value >= limit;
      barEl.style.width = `${pct.toFixed(0)}%`;
      barEl.style.background = ok ? COLORS.muted : COLORS.state.DEGRADED;
      if (card) {
        card.classList.toggle("is-warn", !ok);
        card.classList.remove("is-fault");
      }
    }
  }

  function renderRtBar(valEl, barEl, value, budget) {
    if (value === null || value === undefined) {
      valEl.textContent = EM_DASH;
      valEl.className = "rt-val muted";
      barEl.style.width = "0%";
      barEl.style.background = COLORS.state.INIT;
      return;
    }
    valEl.textContent = `${value} µs`;
    const pct = Math.max(0, Math.min(100, (value / budget) * 100));
    barEl.style.width = `${pct.toFixed(1)}%`;
    if (value > budget) {
      valEl.className = "rt-val state-failsafe";
      barEl.style.background = COLORS.state.FAILSAFE;
    } else if (value > budget * 0.5) {
      valEl.className = "rt-val state-degraded";
      barEl.style.background = COLORS.state.DEGRADED;
    } else {
      valEl.className = "rt-val";
      barEl.style.background = COLORS.muted;
    }
  }

  function renderRealtime(rt, isQnx) {
    const data = rt || {};
    lastRealtime = data;
    const budget = data.budget_us || 10000;
    renderRtBar(el.rtP50, el.rtP50Bar, data.loop_p50_us, budget);
    renderRtBar(el.rtP95, el.rtP95Bar, data.loop_p95_us, budget);
    renderRtBar(el.rtP99, el.rtP99Bar, data.loop_p99_us, budget);
    renderRtBar(el.rtMax, el.rtMaxBar, data.loop_max_us, budget);

    const hasTiming = [
      data.loop_p50_us,
      data.loop_p95_us,
      data.loop_p99_us,
      data.loop_max_us,
      data.loop_miss,
    ].some((v) => v !== null && v !== undefined);
    el.rtUnavailable.hidden = hasTiming;

    if (data.loop_miss === null || data.loop_miss === undefined) {
      el.rtMisses.textContent = EM_DASH;
      el.rtMisses.className = "muted";
    } else if (data.loop_miss === 0) {
      el.rtMisses.textContent = "0";
      el.rtMisses.className = "ink";
    } else {
      el.rtMisses.textContent = `${data.loop_miss} DEADLINE MISS`;
      el.rtMisses.className = "state-failsafe";
    }

    if (data.stress === null || data.stress === undefined) {
      el.rtStress.textContent = EM_DASH;
      el.rtStress.className = "muted";
    } else if (data.stress) {
      el.rtStress.textContent = "ON";
      el.rtStress.className = "state-degraded";
    } else {
      el.rtStress.textContent = "OFF";
      el.rtStress.className = "ink";
    }

    el.btnCpuStress.disabled = !isQnx;
    el.btnCpuStress.classList.toggle("is-active", Boolean(isQnx && data.stress));
    el.btnPinBaseline.disabled = !isQnx || data.loop_p99_us == null || data.loop_max_us == null;
    el.rtControlsNote.hidden = isQnx;

    if (
      isQnx &&
      pinnedBaseline &&
      data.loop_p99_us != null &&
      data.loop_max_us != null
    ) {
      const dp99 = data.loop_p99_us - pinnedBaseline.p99;
      const dmax = data.loop_max_us - pinnedBaseline.max;
      el.rtDp99.textContent = `${dp99 >= 0 ? "+" : ""}${dp99} µs`;
      el.rtDmax.textContent = `${dmax >= 0 ? "+" : ""}${dmax} µs`;
      el.rtBaselineRow.hidden = false;
    } else {
      el.rtBaselineRow.hidden = true;
    }
  }

  function renderSuiteSummary(suite) {
    const key = JSON.stringify(suite || null);
    if (key === lastSuiteKey) return;
    lastSuiteKey = key;

    const results = suite && Array.isArray(suite.results) ? suite.results : [];
    const show = Boolean(suite && (suite.done || results.length > 0));
    el.suiteSummary.hidden = !show;
    if (!show) return;

    el.suiteTotal.textContent = `${suite.passed} of ${suite.total} passed`;
    el.suiteTotal.className = `mono section-note ${
      suite.done && suite.passed === suite.total ? "ink" : "state-degraded"
    }`;

    const frag = document.createDocumentFragment();
    results.forEach((r) => {
      const row = document.createElement("div");
      row.className = "suite-row";
      const nameSpan = document.createElement("span");
      nameSpan.textContent = `${r.code} ${r.label}`;
      const statSpan = document.createElement("span");
      statSpan.className = r.passed ? "muted" : "state-failsafe";
      const det = r.detect_ms ?? EM_DASH;
      const resp = r.respond_ms ?? EM_DASH;
      const rec = r.recover_ms ?? EM_DASH;
      statSpan.textContent = `${det}/${resp}/${rec} ms · ${r.passed ? "PASS" : "FAIL"}`;
      row.appendChild(nameSpan);
      row.appendChild(statSpan);
      frag.appendChild(row);
    });
    el.suiteRows.replaceChildren(frag);
  }

  function renderProcesses(processes) {
    const key = JSON.stringify(processes ?? null);
    if (key === lastProcsKey) return;
    lastProcsKey = key;

    const hasProcs = Array.isArray(processes) && processes.length > 0;
    el.procsNote.hidden = hasProcs;

    const rows = hasProcs
      ? processes.map((p) => ({
          name: p.name || p.process || EM_DASH,
          pid: p.pid ?? EM_DASH,
          prio: p.prio ?? EM_DASH,
          p99: p.loop_p99 ?? (p.p99_us !== undefined && p.p99_us !== null ? `${p.p99_us} µs` : EM_DASH),
        }))
      : DEFAULT_PROCS;

    const frag = document.createDocumentFragment();
    ["process", "pid", "prio", "loop p99"].forEach((col) => {
      const h = document.createElement("span");
      h.className = "muted";
      h.textContent = col;
      frag.appendChild(h);
    });
    rows.forEach((r) => {
      [r.name, r.pid, r.prio, r.p99].forEach((val) => {
        const cell = document.createElement("span");
        cell.textContent = String(val);
        frag.appendChild(cell);
      });
    });
    el.procsGrid.replaceChildren(frag);
  }

  function render(snap) {
    // Top bar & source chip
    const src = typeof snap.source === "string" ? snap.source : "";
    const isStandIn = src.toLowerCase().includes("stand-in");
    const isQnx = src.startsWith("qnx-");
    if (isStandIn) {
      el.sourceChip.textContent = "DEV STAND-IN · not QNX";
      el.sourceChip.className = "source-chip mono is-dev";
      el.sourceChip.hidden = false;
    } else if (isQnx) {
      el.sourceChip.textContent = `QNX 8.0 · ${src}`;
      el.sourceChip.className = "source-chip mono is-qnx";
      el.sourceChip.hidden = false;
    } else if (src) {
      el.sourceChip.textContent = "unknown target";
      el.sourceChip.className = "source-chip mono";
      el.sourceChip.hidden = false;
    } else {
      el.sourceChip.hidden = true;
    }

    el.topTarget.textContent = snap.target_addr || snap.source || EM_DASH;
    const streams = snap.streams || {};
    renderStreamPill(el.streamTelem, streams.telem);
    renderStreamPill(el.streamDecision, streams.decision);
    renderStreamPill(el.streamStatus, streams.status);
    el.topUptime.textContent = snap.uptime_ms !== null && snap.uptime_ms !== undefined
      ? fmtTime(snap.uptime_ms / 1000)
      : EM_DASH;

    // Row 1 left: Safety state + 3-cell strip
    const stName = (snap.state && snap.state.name) || null;
    currentStateName = stName;
    lastSnap = snap;
    const stateLabel = document.createElement("span");
    stateLabel.textContent = stName ? stName.replace(/_/g, " ") : EM_DASH;
    el.stateWord.replaceChildren(createStateGlyph(stName, "state-glyph"), stateLabel);
    el.stateWord.className = `state-word ${STATE_CLASS[stName] || "state-init"}`;

    const rawReason = snap.state && snap.state.reason;
    const reasonText = snap.state && snap.state.reason_text;
    const reason = !rawReason || rawReason === "NONE" ? "all checks met" : (reasonText || rawReason);
    const sinceVal = snap.state && snap.state.since_s !== null && snap.state.since_s !== undefined
      ? `${Number(snap.state.since_s).toFixed(1)} s`
      : EM_DASH;
    el.stateReason.textContent = `${reason} · for ${sinceVal}`;

    const activeFault = snap.faults
      ? Object.values(snap.faults).find((f) => f && f.active)
      : null;
    if (activeFault) {
      const elapsedStr = activeFault.elapsed_s !== null && activeFault.elapsed_s !== undefined
        ? `${Number(activeFault.elapsed_s).toFixed(1)} s`
        : EM_DASH;
      const detMs = activeFault.reached_ms ? activeFault.reached_ms.detected : null;
      const detStr = detMs !== null && detMs !== undefined ? `${detMs} ms` : "pending";
      el.activeFaultPill.textContent = `${activeFault.code} ${activeFault.label} · ${elapsedStr} · detect ${detStr}`;
      el.activeFaultPill.hidden = false;
    } else {
      el.activeFaultPill.textContent = "";
      el.activeFaultPill.hidden = true;
    }

    const isLockout = stName === "RECOVERY_LOCKOUT";
    el.lockoutPrompt.hidden = !isLockout;
    el.btnReset.classList.toggle("is-lockout", isLockout);

    el.stateFallback.textContent = (snap.state && snap.state.fallback) || EM_DASH;
    const nextState = snap.next_state || null;
    el.stateNext.textContent = nextState ? nextState.replace(/_/g, " ") : EM_DASH;
    const nextCls = nextState ? (nextState === "NORMAL" ? "ink" : (STATE_CLASS[nextState] || "")) : "muted";
    el.stateNext.className = `strip-val mono ${nextCls}`;

    const restarts = snap.restarts !== undefined ? snap.restarts : (snap.metrics && snap.metrics.restarts);
    const restartMax = snap.restart_window_max ?? 3;
    el.stateRestarts.textContent = `${restarts !== null && restarts !== undefined ? restarts : EM_DASH} of ${restartMax}`;

    // Recovery conditions
    const rec = snap.recovery || {};
    if (rec.telem_age_ms === null || rec.telem_age_ms === undefined) {
      el.recTelem.textContent = EM_DASH;
      el.recTelem.className = "muted";
    } else {
      el.recTelem.textContent = `${rec.telem_ok ? "met" : "not met"} · ${rec.telem_age_ms} ms`;
      el.recTelem.className = rec.telem_ok ? "muted" : "state-failsafe";
    }

    if (rec.worker_alive === null || rec.worker_alive === undefined) {
      el.recWorker.textContent = EM_DASH;
      el.recWorker.className = "muted";
    } else if (rec.worker_alive) {
      el.recWorker.textContent = restarts > 0 ? "met · restarted" : "met";
      el.recWorker.className = "muted";
    } else {
      el.recWorker.textContent = "not met";
      el.recWorker.className = "state-failsafe";
    }

    if (rec.hb_age_ms === null || rec.hb_age_ms === undefined) {
      el.recHb.textContent = EM_DASH;
      el.recHb.className = "muted";
    } else {
      el.recHb.textContent = `${rec.hb_ok ? "met" : "not met"} · ${rec.hb_age_ms} ms`;
      el.recHb.className = rec.hb_ok ? "muted" : "state-failsafe";
    }

    const holdTarget = rec.hold_target_ms || 1000;
    const hasHold = rec.hold_ms !== null && rec.hold_ms !== undefined;
    if (stName === "NORMAL") {
      if (!hasHold) {
        el.recHold.textContent = EM_DASH;
        el.recHold.className = "muted";
        el.recHoldBar.style.width = "0%";
        el.recHoldBar.style.background = COLORS.state.INIT;
      } else {
        el.recHold.textContent = `met · ${rec.hold_ms} / ${holdTarget} ms`;
        el.recHold.className = "muted";
        el.recHoldBar.style.width = "100%";
        el.recHoldBar.style.background = COLORS.muted;
      }
    } else if (stName === "FAILSAFE" || stName === "DEGRADED") {
      if (!hasHold) {
        el.recHold.textContent = EM_DASH;
        el.recHold.className = "muted";
        el.recHoldBar.style.width = "0%";
        el.recHoldBar.style.background = COLORS.state.INIT;
      } else {
        const holdMs = rec.hold_ms;
        const pct = Math.max(0, Math.min(100, (holdMs / holdTarget) * 100));
        el.recHold.textContent = `${holdMs} / ${holdTarget} ms`;
        el.recHold.className = "state-degraded";
        el.recHoldBar.style.width = `${pct.toFixed(0)}%`;
        el.recHoldBar.style.background = COLORS.state.DEGRADED;
      }
    } else {
      el.recHold.textContent = stName === "RECOVERY_LOCKOUT" ? "operator reset required" : EM_DASH;
      el.recHold.className = stName === "RECOVERY_LOCKOUT" ? "state-lockout" : "muted";
      el.recHoldBar.style.width = "0%";
      el.recHoldBar.style.background = COLORS.state.INIT;
    }

    // Row 1 right: Timeline + Command gate + Threshold gauges
    renderTimeline(snap.timeline, snap.uptime_ms, snap.fault_ticks);

    const g = snap.gate || {};
    const prop = g.proposed || null;
    const acc = g.accepted || null;
    const decCls = decisionClass(g.action);

    el.gpVx.textContent = prop ? fmtNum2(prop.vx, "NaN") : EM_DASH;
    el.gpVy.textContent = prop ? fmtNum2(prop.vy, "NaN") : EM_DASH;
    el.gpVz.textContent = prop ? fmtNum2(prop.vz, "NaN") : EM_DASH;
    el.gpYaw.textContent = prop ? fmtNum2(prop.yaw_rate, "NaN") : EM_DASH;

    const setAccCell = (cell, aVal, pVal) => {
      if (!acc) {
        cell.textContent = EM_DASH;
        cell.className = "gate-cell";
        return;
      }
      cell.textContent = fmtNum2(aVal);
      const differs = !prop || pVal === null || pVal === undefined || Math.abs(aVal - pVal) > 0.005;
      cell.className = `gate-cell ${differs ? decCls : ""}`;
    };

    setAccCell(el.gaVx, acc && acc.vx, prop && prop.vx);
    setAccCell(el.gaVy, acc && acc.vy, prop && prop.vy);
    setAccCell(el.gaVz, acc && acc.vz, prop && prop.vz);
    setAccCell(el.gaYaw, acc && acc.yaw_rate, prop && prop.yaw_rate);

    const gReason = g.reason && g.reason !== "NONE" ? (g.reason_text || g.reason) : null;
    if (g.action) {
      let badgeLabel = "BLOCKED";
      let badgeCls = "is-blocked";
      if (g.action === "PASS") {
        badgeLabel = "PASSED";
        badgeCls = "is-passed";
      } else if (g.action === "CLAMP") {
        badgeLabel = "CLAMPED";
        badgeCls = "is-clamped";
      }
      el.gaDecBadge.textContent = badgeLabel;
      el.gaDecBadge.className = `gate-badge ${badgeCls}`;
      el.gaDecBadge.hidden = false;
      el.gaDecText.textContent = gReason ? `${g.action} · ${gReason}` : g.action;
    } else {
      el.gaDecBadge.hidden = true;
      el.gaDecText.textContent = EM_DASH;
    }
    el.gaDec.className = `gate-cell gate-dec ${decCls}`;

    const h = snap.health || {};
    renderGauge(el.gTelemVal, el.gTelemBar, h.telem_age_ms, 500, true);
    renderGauge(el.gHbVal, el.gHbBar, h.hb_age_ms, 250, true);
    renderGauge(el.gGpsVal, el.gGpsBar, h.gps_quality, 50, false);
    renderGauge(el.gConfVal, el.gConfBar, h.nav_confidence, 60, false);

    // Row 2 left: Fault bench
    const suiteRunning = Boolean(snap.suite && snap.suite.running);
    el.btnRunSuite.disabled = suiteRunning;
    el.btnStopSuite.hidden = !suiteRunning;
    el.btnLockoutDrill.disabled = suiteRunning;
    const waitMsg = suiteRunning && snap.suite ? snap.suite.wait_message : null;
    if (waitMsg) {
      el.suiteWaitNote.textContent = waitMsg;
      el.suiteWaitNote.hidden = false;
    } else {
      el.suiteWaitNote.hidden = true;
    }

    if (snap.faults) {
      buildFaultRows(snap.faults);
      const anyActive = Object.values(snap.faults).some((f) => f.active);
      FAULT_ORDER.forEach((name) => {
        const f = snap.faults[name];
        const ui = faultRows.get(name);
        if (!f || !ui) return;

        ui.btn.disabled = anyActive || suiteRunning;
        ui.btn.classList.toggle("has-error", Boolean(f.error));
        const hasFailedStage = STAGES.some((s) => f.stages && f.stages[s] === "failed");
        if (f.active) {
          ui.btn.dataset.state = "running";
        } else if (hasFailedStage || f.error) {
          ui.btn.dataset.state = "error";
        } else {
          delete ui.btn.dataset.state;
        }

        STAGES.forEach((s) => {
          const cell = ui.stageEls[s];
          const st = (f.stages && f.stages[s]) || "pending";
          const ms = f.reached_ms ? f.reached_ms[s] : null;
          if (st === "reached") {
            cell.textContent = `■ ${ms !== null && ms !== undefined ? ms : 0}`;
            cell.className = "fault-stage ink";
          } else if (st === "failed") {
            cell.textContent = "×";
            cell.className = "fault-stage state-failsafe";
          } else if (
            s === "recovery" &&
            f.active &&
            f.stages &&
            f.stages.response === "reached" &&
            (stName === "FAILSAFE" || stName === "DEGRADED")
          ) {
            cell.textContent = `□ hold ${rec.hold_ms ?? 0}`;
            cell.className = "fault-stage state-degraded";
          } else {
            cell.textContent = EM_DASH;
            cell.className = "fault-stage muted";
          }
        });

        if (f.error) {
          ui.err.textContent = f.error;
          ui.err.hidden = false;
        } else {
          ui.err.hidden = true;
        }
      });
    }
    renderSuiteSummary(snap.suite);

    // Row 2 right: Map + Real-time + QNX processes + Events
    if (snap.drone) {
      el.mapCoords.textContent = `N ${snap.drone.n.toFixed(1)} · E ${snap.drone.e.toFixed(1)} · ALT ${snap.drone.alt.toFixed(1)} m`;
    } else {
      el.mapCoords.textContent = `N ${EM_DASH} · E ${EM_DASH} · ALT ${EM_DASH}`;
    }
    drawMap(snap.path, snap.drone);

    renderRealtime(snap.realtime, isQnx);
    renderProcesses(snap.processes);
    renderEvents(snap);
  }

  function renderEvents(snap) {
    if (!Array.isArray(snap.events)) return;
    const stName = (snap.state && snap.state.name) || null;
    const pinActiveAlarms = Boolean(stName && stName !== "NORMAL" && stName !== "INIT");

    const pinned = [];
    const rest = [];
    let pastNormal = false;
    snap.events.forEach((ev) => {
      if (ev.kind === "transition" && ev.state === "NORMAL") {
        pastNormal = true;
      }
      const sev = ev.severity || "INFO";
      if (pinActiveAlarms && !pastNormal && sev === "ALARM") {
        pinned.push({ ev, isPinned: true });
      } else {
        rest.push({ ev, isPinned: false });
      }
    });

    const ordered = pinned.concat(rest).filter(({ ev }) => {
      if (activeEventFilter === "ALL") return true;
      return (ev.severity || "INFO") === activeEventFilter;
    });

    const visible = ordered.slice(0, 30);
    const evKey = JSON.stringify([activeEventFilter, stName, visible]);
    if (evKey === lastEventsKey) return;
    lastEventsKey = evKey;

    const frag = document.createDocumentFragment();
    visible.forEach(({ ev, isPinned }) => {
      const row = document.createElement("div");
      row.className = `event-item${isPinned ? " is-pinned" : ""}`;
      const sev = ev.severity || "INFO";
      const sevBadge = document.createElement("span");
      sevBadge.className = `event-sev is-${sev.toLowerCase()}`;
      sevBadge.appendChild(createSeverityGlyph(sev));
      const sevText = document.createElement("span");
      sevText.textContent = sev;
      sevBadge.appendChild(sevText);

      const timeSpan = document.createElement("span");
      timeSpan.className = "event-time muted";
      timeSpan.textContent = fmtTime(ev.t_s);

      const text = (ev.display || ev.text || "").replace(/\s+NONE$/, "");
      const textSpan = document.createElement("span");
      textSpan.className = "event-text";
      textSpan.textContent = text;
      textSpan.title = text;

      row.appendChild(sevBadge);
      row.appendChild(timeSpan);
      row.appendChild(textSpan);
      frag.appendChild(row);
    });
    el.eventLog.replaceChildren(frag);
  }

  const sse = new EventSource("/events");
  sse.onmessage = (ev) => {
    try {
      render(JSON.parse(ev.data));
    } catch (_) {
      // ignore malformed frame
    }
  };
})();
