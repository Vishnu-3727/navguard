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

  const rootStyle = getComputedStyle(document.documentElement);
  const readToken = (name) => rootStyle.getPropertyValue(name).trim();

  const COLORS = {
    paper2: readToken("--color-paper-2"),
    mapGrid: readToken("--color-map-grid"),
    muted: readToken("--color-muted"),
    ink: readToken("--color-ink"),
    state: {
      NORMAL: readToken("--state-normal"),
      DEGRADED: readToken("--state-degraded"),
      FAILSAFE: readToken("--state-failsafe"),
      RECOVERY_LOCKOUT: readToken("--state-lockout"),
      INIT: readToken("--state-init"),
    },
  };

  const el = {
    topTarget: document.getElementById("top-target"),
    topLink: document.getElementById("top-link"),
    topLoop: document.getElementById("top-loop"),
    linkDot: document.getElementById("link-dot"),
    devBanner: document.getElementById("dev-banner"),
    stateWord: document.getElementById("state-word"),
    stateReason: document.getElementById("state-reason"),
    stateSince: document.getElementById("state-since"),
    stateFallback: document.getElementById("state-fallback"),
    mapCoords: document.getElementById("map-coords"),
    mapCanvas: document.getElementById("map-canvas"),
    faultList: document.getElementById("fault-list"),
    btnReset: document.getElementById("btn-reset"),
    hTelem: document.getElementById("h-telem"),
    hTelemBar: document.getElementById("h-telem-bar"),
    hHb: document.getElementById("h-hb"),
    hHbBar: document.getElementById("h-hb-bar"),
    hGps: document.getElementById("h-gps"),
    hGpsBar: document.getElementById("h-gps-bar"),
    hConf: document.getElementById("h-conf"),
    hEst: document.getElementById("h-est"),
    gProposed: document.getElementById("g-proposed"),
    gAccepted: document.getElementById("g-accepted"),
    gAction: document.getElementById("g-action"),
    gReason: document.getElementById("g-reason"),
    mP50: document.getElementById("m-p50"),
    mP95: document.getElementById("m-p95"),
    mP99: document.getElementById("m-p99"),
    mMax: document.getElementById("m-max"),
    mLoopLabel: document.getElementById("m-loop-label"),
    mMisses: document.getElementById("m-misses"),
    mRestarts: document.getElementById("m-restarts"),
    mRejects: document.getElementById("m-rejects"),
    eventLog: document.getElementById("event-log"),
  };

  const faultRows = new Map();

  function fmtVal(v, suffix = "") {
    if (v === null || v === undefined) return EM_DASH;
    return suffix ? `${v} ${suffix}` : String(v);
  }

  function fmtTime(sec) {
    if (sec === null || sec === undefined) return EM_DASH;
    const mins = Math.floor(sec / 60);
    const rem = (sec % 60).toFixed(1).padStart(4, "0");
    return `${String(mins).padStart(2, "0")}:${rem}`;
  }

  function fmtBar(ratio) {
    if (ratio === null || ratio === undefined) return "▯▯▯▯▯";
    const filled = Math.max(0, Math.min(5, Math.round(ratio * 5)));
    return "▮".repeat(filled) + "▯".repeat(5 - filled);
  }

  function fmtCmd(cmd) {
    if (!cmd) return EM_DASH;
    const f = (v) => (v === null || v === undefined ? "NaN" : Number(v).toFixed(1));
    return `vx ${f(cmd.vx)} vy ${f(cmd.vy)} vz ${f(cmd.vz)}`;
  }

  function buildFaultRows(faults) {
    if (faultRows.size > 0) return;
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
      btn.innerHTML = `<span>${spec.code} ${spec.label}</span><span class="muted">[${shortcut}]</span>`;
      btn.addEventListener("click", () => triggerFault(name));

      const pips = document.createElement("div");
      pips.className = "fault-pips";
      const pipEls = {};
      STAGES.forEach((stage) => {
        const pip = document.createElement("span");
        pip.className = "pip pending";
        pip.title = stage;
        pips.appendChild(pip);
        pipEls[stage] = pip;
      });

      const err = document.createElement("div");
      err.className = "fault-err";
      err.hidden = true;

      row.appendChild(btn);
      row.appendChild(pips);
      row.appendChild(err);
      el.faultList.appendChild(row);

      faultRows.set(name, { row, btn, pipEls, err });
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

  async function triggerReset() {
    try {
      await fetch("/reset", { method: "POST" });
    } catch (_) {
      // SSE will reflect target state
    }
  }

  el.btnReset.addEventListener("click", triggerReset);

  document.addEventListener("keydown", (ev) => {
    const tag = (document.activeElement && document.activeElement.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key >= "1" && ev.key <= "9") {
      const idx = Number(ev.key) - 1;
      if (FAULT_ORDER[idx]) triggerFault(FAULT_ORDER[idx]);
    } else if (ev.key === "0") {
      triggerFault(FAULT_ORDER[9]);
    }
  });

  function getStateColor(stateName) {
    return COLORS.state[stateName] || COLORS.state.INIT;
  }

  function drawMap(path, drone) {
    const canvas = el.mapCanvas;
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(200, Math.floor(rect.width * dpr));
    const h = Math.max(150, Math.floor(rect.height * dpr));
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

    // Path segments coloured by state token at each point
    if (path && path.length > 1) {
      ctx.lineWidth = 2 * dpr;
      for (let i = 1; i < path.length; i++) {
        const prev = path[i - 1];
        const curr = path[i];
        ctx.strokeStyle = getStateColor(curr.state);
        ctx.beginPath();
        ctx.moveTo(toX(prev.e), toY(prev.n));
        ctx.lineTo(toX(curr.e), toY(curr.n));
        ctx.stroke();
      }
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

  function render(snap) {
    // Top bar & DEV banner
    el.topTarget.textContent = snap.source || EM_DASH;
    el.topLink.textContent = snap.link_ms !== null && snap.link_ms !== undefined ? `${snap.link_ms} ms` : EM_DASH;
    el.topLoop.textContent = snap.loop_ms !== null && snap.loop_ms !== undefined ? `${snap.loop_ms} ms` : EM_DASH;
    el.linkDot.className = "link-dot " + (snap.link_ms !== null && snap.link_ms < 500 ? "ok" : "stale");

    const isStandIn = typeof snap.source === "string" && snap.source.toLowerCase().includes("stand-in");
    el.devBanner.hidden = !isStandIn;

    // State block
    const stName = (snap.state && snap.state.name) || null;
    el.stateWord.textContent = stName || EM_DASH;
    el.stateWord.className = `state-word ${STATE_CLASS[stName] || "state-init"}`;

    const reason = (snap.state && snap.state.reason) || EM_DASH;
    const since = snap.state ? fmtTime(snap.state.since_s) : EM_DASH;
    el.stateReason.textContent = reason;
    el.stateSince.textContent = `since ${since}`;
    el.stateFallback.innerHTML = `<span class="muted">fallback</span> ${(snap.state && snap.state.fallback) || EM_DASH}`;

    // Health
    const h = snap.health || {};
    el.hTelem.textContent = fmtVal(h.telem_age_ms, "ms");
    el.hTelemBar.textContent = fmtBar(h.telem_age_ms !== null ? 1 - Math.min(1, h.telem_age_ms / 500) : null);
    el.hHb.textContent = fmtVal(h.hb_age_ms, "ms");
    el.hHbBar.textContent = fmtBar(h.hb_age_ms !== null ? 1 - Math.min(1, h.hb_age_ms / 250) : null);
    el.hGps.textContent = fmtVal(h.gps_quality);
    el.hGpsBar.textContent = fmtBar(h.gps_quality !== null ? h.gps_quality / 100 : null);
    el.hConf.textContent = fmtVal(h.nav_confidence);
    el.hEst.textContent = fmtVal(h.estimator_health);

    // Gate
    const g = snap.gate || {};
    el.gProposed.textContent = fmtCmd(g.proposed);
    el.gAccepted.textContent = fmtCmd(g.accepted);
    el.gAction.textContent = g.action || EM_DASH;
    el.gAction.className =
      g.action === "PASS" ? "state-normal" :
      g.action === "CLAMP" ? "state-degraded" :
      g.action ? "state-failsafe" : "";
    el.gReason.textContent = g.reason || EM_DASH;

    // Metrics
    el.mLoopLabel.textContent = snap.source === "dev-stand-in" ? "stand-in loop" : "safety loop";
    const m = snap.metrics || {};
    el.mP50.textContent = fmtVal(m.p50_us);
    el.mP95.textContent = fmtVal(m.p95_us);
    el.mP99.textContent = fmtVal(m.p99_us);
    el.mMax.textContent = fmtVal(m.max_us);
    el.mMisses.textContent = fmtVal(m.misses);
    el.mRestarts.textContent = fmtVal(m.restarts);
    el.mRejects.textContent = fmtVal(m.rejects);

    // Faults
    if (snap.faults) {
      buildFaultRows(snap.faults);
      const anyActive = Object.values(snap.faults).some((f) => f.active);
      FAULT_ORDER.forEach((name) => {
        const f = snap.faults[name];
        const ui = faultRows.get(name);
        if (!f || !ui) return;
        ui.row.classList.toggle("is-active", Boolean(f.active));
        ui.btn.disabled = anyActive;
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
          const st = (f.stages && f.stages[s]) || "pending";
          ui.pipEls[s].className = `pip ${st}`;
        });
        if (f.error) {
          ui.err.textContent = f.error;
          ui.err.hidden = false;
        } else {
          ui.err.hidden = true;
        }
      });
    }

    // Events
    if (Array.isArray(snap.events)) {
      el.eventLog.innerHTML = snap.events
        .slice(0, 30)
        .map((ev) => `<div class="event-item"><span class="muted">${fmtTime(ev.t_s)}</span> ${ev.text}</div>`)
        .join("");
    }

    // Map
    if (snap.drone) {
      el.mapCoords.textContent = `N ${snap.drone.n.toFixed(1)} · E ${snap.drone.e.toFixed(1)} · ALT ${snap.drone.alt.toFixed(1)} m`;
    } else {
      el.mapCoords.textContent = `N ${EM_DASH} · E ${EM_DASH} · ALT ${EM_DASH}`;
    }
    drawMap(snap.path, snap.drone);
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
