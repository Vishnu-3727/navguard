(() => {
  "use strict";

  const EM_DASH = "—";
  const VIEWS = ["overview", "faults", "realtime", "map", "log"];
  const VIEW_TITLES = {
    overview: "Overview",
    faults: "Faults",
    realtime: "Real-time",
    map: "Map",
    log: "Log",
  };
  const GOTO_KEYS = {
    o: "overview",
    f: "faults",
    r: "realtime",
    m: "map",
    l: "log",
  };
  const STAGES = ["requested", "injected", "detected", "response", "recovery"];
  const FAULT_ORDER = [
    "gps_degrade",
    "telemetry_loss",
    "estimator_freeze",
    "estimator_crash",
    "invalid_command",
    "inf_command",
    "extreme_command",
    "packet_duplicate",
    "packet_out_of_order",
    "packet_delay",
    "comm_interrupt",
    "worker_restart",
    "bad_version",
    "bad_crc",
    "truncated_frame",
    "duplicate_proposal",
    "safety_rm_crash",
    "estimator_startup_hang",
    "safety_rm_stall",
    "geofence_breach",
  ];

  const FAULT_CODES = {
    gps_degrade: "F01",
    telemetry_loss: "F02",
    estimator_freeze: "F03",
    estimator_crash: "F04",
    invalid_command: "F05",
    inf_command: "F06",
    extreme_command: "F07",
    packet_duplicate: "F08",
    packet_out_of_order: "F09",
    packet_delay: "F10",
    comm_interrupt: "F11",
    worker_restart: "F14",
    bad_version: "F15",
    bad_crc: "F16",
    truncated_frame: "F17",
    duplicate_proposal: "F18",
    safety_rm_crash: "F19",
    estimator_startup_hang: "F20",
    safety_rm_stall: "F21",
    geofence_breach: "F22",
  };

  const FAULT_LABELS = {
    gps_degrade: "gps degrade",
    telemetry_loss: "telem loss",
    estimator_freeze: "est freeze",
    estimator_crash: "est crash",
    invalid_command: "invalid cmd",
    inf_command: "inf cmd",
    extreme_command: "extreme cmd",
    packet_duplicate: "pkt dup",
    packet_out_of_order: "pkt reorder",
    packet_delay: "pkt delay",
    comm_interrupt: "comm drop",
    worker_restart: "wkr restart",
    bad_version: "bad version",
    bad_crc: "bad crc",
    truncated_frame: "truncated",
    duplicate_proposal: "dup proposal",
    safety_rm_crash: "safety_rm crash",
    estimator_startup_hang: "wkr hang",
    safety_rm_stall: "safety_rm stall",
    geofence_breach: "geofence breach",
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
    topbar: document.querySelector(".topbar"),
    sourceChip: document.getElementById("source-chip"),
    topStateBadge: document.getElementById("top-state-badge"),
    topTarget: document.getElementById("top-target"),
    streamTelem: document.getElementById("stream-telem"),
    streamDecision: document.getElementById("stream-decision"),
    streamStatus: document.getElementById("stream-status"),
    topUptime: document.getElementById("top-uptime"),
    btnRec: document.getElementById("btn-rec"),
    btnReplay: document.getElementById("btn-replay"),
    btnExport: document.getElementById("btn-export"),
    replayStrip: document.getElementById("replay-strip"),
    replayRunName: document.getElementById("replay-run-name"),
    replayTime: document.getElementById("replay-time"),
    replayEnded: document.getElementById("replay-ended"),
    btnReplayExit: document.getElementById("btn-replay-exit"),
    replayPanel: document.getElementById("replay-panel"),
    btnReplayClose: document.getElementById("btn-replay-close"),
    replaySelect: document.getElementById("replay-select"),
    btnReplayRefresh: document.getElementById("btn-replay-refresh"),
    btnReplayPlay: document.getElementById("btn-replay-play"),
    replayPanelTime: document.getElementById("replay-panel-time"),
    replayScrub: document.getElementById("replay-scrub"),
    btnVoice: document.getElementById("btn-voice"),
    btnHelp: document.getElementById("btn-help"),
    btnReset: document.getElementById("btn-reset"),
    btnPopout: document.getElementById("btn-popout"),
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
    recCompact: document.getElementById("rec-compact"),
    timelineBar: document.getElementById("timeline-bar"),
    timelineLabels: document.getElementById("timeline-labels"),
    gpVx: document.getElementById("gp-vx"),
    gpVy: document.getElementById("gp-vy"),
    gpVz: document.getElementById("gp-vz"),
    gpYaw: document.getElementById("gp-yaw"),
    gpDec: document.getElementById("gp-dec"),
    gaVx: document.getElementById("ga-vx"),
    gaVy: document.getElementById("ga-vy"),
    gaVz: document.getElementById("ga-vz"),
    gaYaw: document.getElementById("ga-yaw"),
    gaDec: document.getElementById("ga-dec"),
    gaDecBadge: document.getElementById("ga-dec-badge"),
    gaDecText: document.getElementById("ga-dec-text"),
    gTelemVal: document.getElementById("g-telem-val"),
    gTelemBar: document.getElementById("g-telem-bar"),
    gTelemSpark: document.getElementById("g-telem-spark"),
    gHbVal: document.getElementById("g-hb-val"),
    gHbBar: document.getElementById("g-hb-bar"),
    gHbSpark: document.getElementById("g-hb-spark"),
    gGpsVal: document.getElementById("g-gps-val"),
    gGpsBar: document.getElementById("g-gps-bar"),
    gGpsSpark: document.getElementById("g-gps-spark"),
    gConfVal: document.getElementById("g-conf-val"),
    gConfBar: document.getElementById("g-conf-bar"),
    gConfSpark: document.getElementById("g-conf-spark"),
    faultList: document.getElementById("fault-list"),
    btnRunSuite: document.getElementById("btn-run-suite"),
    btnStopSuite: document.getElementById("btn-stop-suite"),
    btnLockoutDrill: document.getElementById("btn-lockout-drill"),
    readinessLine: document.getElementById("readiness-line"),
    suiteWaitNote: document.getElementById("suite-wait-note"),
    suiteSummary: document.getElementById("suite-summary"),
    suiteTotal: document.getElementById("suite-total"),
    suiteRows: document.getElementById("suite-rows"),
    mapCoords: document.getElementById("map-coords"),
    mapCanvas: document.getElementById("map-canvas"),
    rtP50Row: document.getElementById("rt-p50-row"),
    rtP50: document.getElementById("rt-p50"),
    rtP50Bar: document.getElementById("rt-p50-bar"),
    rtP95Row: document.getElementById("rt-p95-row"),
    rtP95: document.getElementById("rt-p95"),
    rtP95Bar: document.getElementById("rt-p95-bar"),
    rtP99Row: document.getElementById("rt-p99-row"),
    rtP99Label: document.getElementById("rt-p99-label"),
    rtP99: document.getElementById("rt-p99"),
    rtP99Bar: document.getElementById("rt-p99-bar"),
    rtMaxRow: document.getElementById("rt-max-row"),
    rtMaxLabel: document.getElementById("rt-max-label"),
    rtMax: document.getElementById("rt-max"),
    rtMaxBar: document.getElementById("rt-max-bar"),
    rtLateRow: document.getElementById("rt-late-row"),
    rtLate: document.getElementById("rt-late"),
    rtLateBar: document.getElementById("rt-late-bar"),
    rtPeriodKv: document.getElementById("rt-period-kv"),
    rtPeriod: document.getElementById("rt-period"),
    rtMissesLabel: document.getElementById("rt-misses-label"),
    rtMisses: document.getElementById("rt-misses"),
    rtTicksKv: document.getElementById("rt-ticks-kv"),
    rtTicks: document.getElementById("rt-ticks"),
    rtStress: document.getElementById("rt-stress"),
    rtBaselineRow: document.getElementById("rt-baseline-row"),
    rtDp99: document.getElementById("rt-dp99"),
    rtDmax: document.getElementById("rt-dmax"),
    btnCpuStress: document.getElementById("btn-cpu-stress"),
    btnPinBaseline: document.getElementById("btn-pin-baseline"),
    rtControlsNote: document.getElementById("rt-controls-note"),
    rtUnavailable: document.getElementById("rt-unavailable"),
    rtHistogramNote: document.getElementById("rt-histogram-note"),
    rtHistogramBars: document.getElementById("rt-histogram-bars"),
    rtHistogramPlaceholder: document.getElementById("rt-histogram-placeholder"),
    procsNote: document.getElementById("procs-note"),
    procsGrid: document.getElementById("procs-grid"),
    eventFilters: document.getElementById("event-filters"),
    eventLog: document.getElementById("event-log"),
    alarmBanner: document.getElementById("alarm-banner"),
    alarmBannerMarker: document.getElementById("alarm-banner-marker"),
    alarmBannerText: document.getElementById("alarm-banner-text"),
    alarmBannerCount: document.getElementById("alarm-banner-count"),
    btnAlarmAck: document.getElementById("btn-alarm-ack"),
    schematicContainer: document.getElementById("schematic-container"),
    schematicSvg: document.getElementById("schematic-svg"),
  };

  const viewSections = Array.from(document.querySelectorAll(".view-section"));
  const navLinks = Array.from(document.querySelectorAll(".nav-link"));
  const faultRows = new Map();
  let activeView = "overview";
  let pendingGoto = false;
  let pendingGotoTimer = null;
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
  let lastLiveSnap = null;
  let currentStateName = null;
  let lastFocusBeforeModal = null;
  let isRecording = false;
  let isReplaying = false;
  let replayPlaying = false;
  let replaySpeed = 1;
  let replayFrames = [];
  let replayIndex = 0;
  let replayRun = null;
  let replayTimer = null;
  const MAX_REPLAY_BYTES = 50 * 1024 * 1024;
  const runSizes = new Map();
  let gaugeHistory = [];
  const ackedAlarmKeys = new Set();
  let lastSpokenStateKey = null;
  let lastSpokenAtMs = 0;
  const VOICE_KEY = "navguard.voice.enabled";
  let voiceEnabled = false;
  let lastSnapshotAtMs = Date.now();
  let linkLost = false;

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
    const ageSpan = document.createElement("span");
    ageSpan.className = "stream-ms";
    ageSpan.textContent = `${stream.age_ms} ms`;
    valEl.replaceChildren();
    if (stream.stale || stream.age_ms > 500) {
      const stale = document.createElement("span");
      stale.textContent = "STALE ";
      valEl.appendChild(stale);
      valEl.appendChild(ageSpan);
      pillEl.classList.add("is-stale");
    } else {
      const hz = document.createElement("span");
      hz.textContent = `${hzStr} `;
      valEl.appendChild(hz);
      valEl.appendChild(ageSpan);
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
    if (faultRows.size > 0 || !el.faultList) return;
    const col = document.createElement("div");
    col.className = "fault-col fault-col-1";
    const head = document.createElement("div");
    head.className = "fault-table-head";
    ["", "req", "inj", "det", "resp", "rec"].forEach((title) => {
      const h = document.createElement("span");
      h.textContent = title;
      head.appendChild(h);
    });
    col.appendChild(head);
    el.faultList.appendChild(col);

    FAULT_ORDER.forEach((name, idx) => {
      const spec = faults[name] || {
        name,
        code: FAULT_CODES[name] || `F${String(idx + 1).padStart(2, "0")}`,
        label: FAULT_LABELS[name] || name,
      };
      // Only indices 0..9 have shortcuts (keys 1..9 and 0); F19+ have none.
      const shortcut = idx >= 10 ? "" : idx === 9 ? "0" : String(idx + 1);

      const row = document.createElement("div");
      row.className = "fault-row";

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fault-btn";
      btn.dataset.fault = name;
      const nameSpan = document.createElement("span");
      nameSpan.textContent = `${spec.code} ${spec.label}`;
      btn.appendChild(nameSpan);
      if (shortcut) {
        const keySup = document.createElement("span");
        keySup.className = "fault-key muted";
        keySup.textContent = `[${shortcut}]`;
        btn.appendChild(keySup);
      }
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

      col.appendChild(row);
      faultRows.set(name, { btn, stageEls, err });
    });
  }

  async function triggerFault(name) {
    if (isReplaying) return;
    const ui = faultRows.get(name);
    try {
      const resp = await fetch(`/fault/${encodeURIComponent(name)}`, { method: "POST" });
      if (!resp.ok) {
        if (ui) {
          ui.btn.dataset.state = "error";
          ui.err.textContent = `HTTP ${resp.status}`;
          ui.err.hidden = false;
        }
      } else if (ui) {
        ui.err.textContent = "";
        ui.err.hidden = true;
        delete ui.btn.dataset.state;
      }
    } catch (e) {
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
  if (el.btnAlarmAck) {
    el.btnAlarmAck.addEventListener("click", () => ackAllAlarms());
  }
  initVoice();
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
      if (isReplaying) return;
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

  el.btnReset.addEventListener("click", () => {
    if (isReplaying) return;
    postAction("/reset");
  });
  el.btnRunSuite.addEventListener("click", () => {
    if (isReplaying) return;
    postAction("/suite");
  });
  el.btnStopSuite.addEventListener("click", () => {
    if (isReplaying) return;
    postAction("/suite/stop");
  });
  el.btnLockoutDrill.addEventListener("click", () => {
    if (isReplaying) return;
    postAction("/lockout-drill");
  });
  if (el.btnRec) {
    el.btnRec.addEventListener("click", () => {
      if (isReplaying) return;
      postAction(isRecording ? "/record/stop" : "/record/start");
    });
  }
  if (el.btnExport) {
    el.btnExport.addEventListener("click", exportSnapshot);
  }
  function positionReplayPanel() {
    if (!el.replayPanel || el.replayPanel.hidden) return;
    const anchor = el.replayStrip && !el.replayStrip.hidden ? el.replayStrip : el.topbar;
    if (!anchor) return;
    const rect = anchor.getBoundingClientRect();
    el.replayPanel.style.top = `${Math.ceil(rect.bottom + 4)}px`;
  }

  window.addEventListener("resize", positionReplayPanel);

  if (el.btnReplay) {
    el.btnReplay.addEventListener("click", () => {
      const opening = el.replayPanel.hidden;
      el.replayPanel.hidden = !opening;
      el.btnReplay.setAttribute("aria-expanded", opening ? "true" : "false");
      if (opening) {
        positionReplayPanel();
        loadRunsList();
      }
    });
  }
  if (el.btnReplayClose) {
    el.btnReplayClose.addEventListener("click", () => {
      el.replayPanel.hidden = true;
      el.btnReplay.setAttribute("aria-expanded", "false");
    });
  }
  if (el.btnReplayRefresh) {
    el.btnReplayRefresh.addEventListener("click", loadRunsList);
  }
  if (el.replaySelect) {
    el.replaySelect.addEventListener("change", () => {
      const name = el.replaySelect.value;
      if (name) loadReplayRun(name);
    });
  }
  if (el.btnReplayPlay) {
    el.btnReplayPlay.addEventListener("click", () => {
      if (replayPlaying) pauseReplay();
      else playReplay();
    });
  }
  if (el.btnReplayExit) {
    el.btnReplayExit.addEventListener("click", exitReplay);
  }
  if (el.replayScrub) {
    el.replayScrub.addEventListener("input", () => {
      const idx = Number(el.replayScrub.value);
      if (Number.isFinite(idx)) scrubReplayTo(idx);
    });
  }
  document.querySelectorAll(".replay-speed").forEach((btn) => {
    btn.addEventListener("click", () => {
      replaySpeed = Number(btn.dataset.speed) || 1;
      document.querySelectorAll(".replay-speed").forEach((b) => {
        b.setAttribute("aria-pressed", b === btn ? "true" : "false");
      });
    });
  });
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

  function clearPendingGoto() {
    pendingGoto = false;
    if (pendingGotoTimer !== null) {
      clearTimeout(pendingGotoTimer);
      pendingGotoTimer = null;
    }
  }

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

    if (ev.altKey && !ev.ctrlKey && !ev.metaKey && !ev.shiftKey) {
      if (ev.key >= "1" && ev.key <= "5") {
        const targetView = VIEWS[Number(ev.key) - 1];
        if (targetView) {
          ev.preventDefault();
          clearPendingGoto();
          setActiveView(targetView, true);
        }
      }
      return;
    }

    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;

    if (pendingGoto) {
      const gotoView = GOTO_KEYS[ev.key.toLowerCase()];
      clearPendingGoto();
      if (gotoView) {
        ev.preventDefault();
        setActiveView(gotoView, true);
        return;
      }
    }

    if (ev.key === "g" || ev.key === "G") {
      clearPendingGoto();
      pendingGoto = true;
      pendingGotoTimer = setTimeout(clearPendingGoto, 1000);
      return;
    }

    if (ev.key === "?") {
      ev.preventDefault();
      openModal(el.helpOverlay, el.btnHelpClose);
    } else if (ev.key === "a" || ev.key === "A") {
      ev.preventDefault();
      ackAllAlarms();
    } else if (ev.key >= "1" && ev.key <= "9") {
      if (activeView !== "faults" || isReplaying) return;
      const idx = Number(ev.key) - 1;
      if (FAULT_ORDER[idx]) triggerFault(FAULT_ORDER[idx]);
    } else if (ev.key === "0") {
      if (activeView !== "faults" || isReplaying) return;
      triggerFault(FAULT_ORDER[9]);
    } else if (ev.key === "r" || ev.key === "R") {
      if (isReplaying) return;
      if (currentStateName === "RECOVERY_LOCKOUT") {
        ev.preventDefault();
        openModal(el.resetConfirmOverlay, el.btnResetConfirm);
      }
    } else if (ev.key === "s" || ev.key === "S") {
      if (activeView !== "faults" || isReplaying) return;
      if (!el.btnRunSuite.disabled) {
        ev.preventDefault();
        postAction("/suite");
      }
    } else if (ev.key === " " && isReplaying) {
      ev.preventDefault();
      if (replayPlaying) pauseReplay();
      else playReplay();
    }
  });

  function drawMap(path, drone, reasonCode) {
    const canvas = el.mapCanvas;
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    const FENCE_RADIUS_M = 40;
    let cssW = mapWidth;
    let cssH = mapHeight;
    if (cssW <= 0 || cssH <= 0) {
      const rect = canvas.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        cssW = Math.max(200, Math.floor(rect.width));
        cssH = Math.max(150, Math.floor(rect.height));
        mapWidth = cssW;
        mapHeight = cssH;
      } else {
        cssW = 800;
        cssH = 600;
      }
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
    // Include geofence bounds (radius 40 m around home).
    minE = Math.min(minE, -FENCE_RADIUS_M);
    maxE = Math.max(maxE, FENCE_RADIUS_M);
    minN = Math.min(minN, -FENCE_RADIUS_M);
    maxN = Math.max(maxN, FENCE_RADIUS_M);

    const spanE = Math.max(20, maxE - minE);
    const spanN = Math.max(20, maxN - minN);
    const midE = (minE + maxE) * 0.5;
    const midN = (minN + maxN) * 0.5;
    const pad = 0.1;
    const usableW = w * (1 - pad * 2);
    const usableH = h * (1 - pad * 2);
    const scale = Math.min(usableW / spanE, usableH / spanN);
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

    // Geofence circle (40 m radius around home)
    ctx.save();
    ctx.strokeStyle = reasonCode === "GEOFENCE" ? COLORS.state.FAILSAFE : COLORS.muted;
    ctx.lineWidth = 1 * dpr;
    ctx.globalAlpha = 0.7;
    ctx.setLineDash([]);
    ctx.beginPath();
    ctx.arc(toX(0), toY(0), FENCE_RADIUS_M * scale, 0, Math.PI * 2);
    ctx.stroke();
    ctx.restore();

    // Home marker at (0, 0)
    const hx = toX(0);
    const hy = toY(0);
    ctx.fillStyle = COLORS.muted;
    ctx.font = `${Math.round(13 * dpr)}px sans-serif`;
    ctx.fillText("⌂", hx - 5 * dpr, hy + 4 * dpr);

    ctx.fillStyle = COLORS.muted;
    ctx.font = `${Math.round(12 * dpr)}px sans-serif`;
    ctx.fillText("grid 10 m  |  fence 40 m", 8 * dpr, h - 8 * dpr);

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
      barEl.style.transform = "scaleX(0)";
      barEl.style.background = COLORS.state.INIT;
      if (card) card.classList.remove("is-warn", "is-fault");
      return;
    }
    valEl.textContent = String(value);
    if (isUpperBound) {
      const pct = Math.max(0, Math.min(100, (value / limit) * 100));
      const ok = value <= limit;
      barEl.style.transform = `scaleX(${(pct / 100).toFixed(4)})`;
      barEl.style.background = ok ? COLORS.muted : COLORS.state.FAILSAFE;
      if (card) {
        card.classList.toggle("is-fault", !ok);
        card.classList.remove("is-warn");
      }
    } else {
      const pct = Math.max(0, Math.min(100, value));
      const ok = value >= limit;
      barEl.style.transform = `scaleX(${(pct / 100).toFixed(4)})`;
      barEl.style.background = ok ? COLORS.muted : COLORS.state.DEGRADED;
      if (card) {
        card.classList.toggle("is-warn", !ok);
        card.classList.remove("is-fault");
      }
    }
  }

  function pushGaugeHistory(snap) {
    const tMs = snap.uptime_ms;
    if (tMs === null || tMs === undefined) return;
    if (gaugeHistory.length > 0 && tMs < gaugeHistory[gaugeHistory.length - 1].tMs) {
      gaugeHistory = [];
    }
    const h = snap.health || {};
    if (gaugeHistory.length === 0 || tMs > gaugeHistory[gaugeHistory.length - 1].tMs) {
      gaugeHistory.push({
        tMs,
        telem: h.telem_age_ms,
        hb: h.hb_age_ms,
        gps: h.gps_quality,
        conf: h.nav_confidence,
      });
    }
    const cutoff = tMs - 10000;
    while (gaugeHistory.length > 0 && gaugeHistory[0].tMs < cutoff) {
      gaugeHistory.shift();
    }
  }

  function renderSparkline(svgEl, key, limit, yMax, isUpperBound, breachColor) {
    if (!svgEl) return;
    const ns = "http://www.w3.org/2000/svg";
    const W = 200;
    const H = 110;
    const padY = 4;
    const pts = gaugeHistory
      .filter((d) => d[key] !== null && d[key] !== undefined)
      .map((d) => ({ tMs: d.tMs, v: Number(d[key]) }));

    const scaleMax = Math.max(1, yMax || limit);
    const toY = (v) => {
      const clamped = Math.max(0, Math.min(scaleMax, v));
      return H - padY - (clamped / scaleMax) * (H - padY * 2);
    };

    const frag = document.createDocumentFragment();
    const yLim = toY(limit);
    const limLine = document.createElementNS(ns, "line");
    limLine.setAttribute("x1", "0");
    limLine.setAttribute("x2", String(W));
    limLine.setAttribute("y1", yLim.toFixed(1));
    limLine.setAttribute("y2", yLim.toFixed(1));
    limLine.setAttribute("stroke", COLORS.muted);
    limLine.setAttribute("stroke-width", "1");
    limLine.setAttribute("stroke-dasharray", "4,3");
    limLine.setAttribute("vector-effect", "non-scaling-stroke");
    limLine.setAttribute("opacity", "0.7");
    frag.appendChild(limLine);

    if (pts.length >= 2) {
      const tMax = pts[pts.length - 1].tMs;
      const actualSpan = tMax - pts[0].tMs;
      const tMin = actualSpan >= 10000 ? tMax - 10000 : pts[0].tMs;
      const span = Math.max(1, tMax - tMin);
      const toX = (t) => Math.max(0, Math.min(W, ((t - tMin) / span) * W));
      const isBreach = (v) => (isUpperBound ? v > limit : v < limit);

      const addSeg = (x1, y1, x2, y2, breach) => {
        const line = document.createElementNS(ns, "line");
        line.setAttribute("x1", x1.toFixed(1));
        line.setAttribute("y1", y1.toFixed(1));
        line.setAttribute("x2", x2.toFixed(1));
        line.setAttribute("y2", y2.toFixed(1));
        line.setAttribute("stroke", breach ? breachColor : COLORS.ink);
        line.setAttribute("stroke-width", "1.6");
        line.setAttribute("stroke-linecap", "round");
        line.setAttribute("vector-effect", "non-scaling-stroke");
        frag.appendChild(line);
      };

      for (let i = 1; i < pts.length; i++) {
        const p0 = pts[i - 1];
        const p1 = pts[i];
        const x0 = toX(p0.tMs);
        const y0 = toY(p0.v);
        const x1 = toX(p1.tMs);
        const y1 = toY(p1.v);
        const b0 = isBreach(p0.v);
        const b1 = isBreach(p1.v);
        if (b0 === b1) {
          addSeg(x0, y0, x1, y1, b0);
        } else {
          const frac = (limit - p0.v) / (p1.v - p0.v);
          const xm = x0 + frac * (x1 - x0);
          const ym = yLim;
          addSeg(x0, y0, xm, ym, b0);
          addSeg(xm, ym, x1, y1, b1);
        }
      }
    }
    svgEl.replaceChildren(frag);
  }

  function evaluateReadiness(snap) {
    const statusStream = snap.streams && snap.streams.status;
    const linkUp = Boolean(
      statusStream &&
      statusStream.age_ms !== null &&
      statusStream.age_ms !== undefined &&
      statusStream.age_ms < 500
    );
    const src = snap.source;
    const targetKnown = typeof src === "string" && src.length > 0 && src !== "unknown-target";
    const stName = snap.state && snap.state.name;
    const stateNormal = stName === "NORMAL";
    const restarts = snap.restarts !== undefined ? snap.restarts : (snap.metrics && snap.metrics.restarts);
    const restartsZero = restarts === 0;
    const suiteRunning = Boolean(snap.suite && snap.suite.running);

    const checks = [
      { ok: linkUp, fail: "STATUS age ≥ 500 ms" },
      { ok: targetKnown, fail: "target label unknown" },
      { ok: stateNormal, fail: `state ${stName || "INIT"}` },
      { ok: restartsZero, fail: `restarts ${restarts ?? EM_DASH} of 3` },
      { ok: !suiteRunning, fail: "suite running" },
    ];
    const firstFail = checks.find((c) => !c.ok);
    return { ready: !firstFail, reason: firstFail ? firstFail.fail : null };
  }

  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportSnapshot() {
    if (!lastSnap) return;
    const sec = (lastSnap.uptime_ms ?? 0) / 1000;
    const mins = String(Math.floor(sec / 60)).padStart(2, "0");
    const rem = (sec % 60).toFixed(1).padStart(4, "0");
    const stamp = `${mins}m${rem}s`;
    const jsonBlob = new Blob([JSON.stringify(lastSnap, null, 2)], { type: "application/json" });
    downloadBlob(jsonBlob, `navguard_${stamp}.json`);
    if (el.mapCanvas && typeof el.mapCanvas.toBlob === "function") {
      if (activeView !== "map") {
        drawMap(lastSnap.path, lastSnap.drone, lastSnap.decision?.reason);
      }
      el.mapCanvas.toBlob((pngBlob) => {
        if (pngBlob) downloadBlob(pngBlob, `navguard_${stamp}.png`);
      }, "image/png");
    }
  }

  async function loadRunsList() {
    try {
      const resp = await fetch("/runs");
      if (!resp.ok) return;
      const data = await resp.json();
      const runs = Array.isArray(data.runs) ? data.runs : [];
      const current = el.replaySelect.value;
      const frag = document.createDocumentFragment();
      const def = document.createElement("option");
      def.value = "";
      def.textContent = runs.length > 0 ? "Select a run…" : "No recorded runs";
      frag.appendChild(def);
      runSizes.clear();
      runs.forEach((r) => {
        const opt = document.createElement("option");
        opt.value = r.name;
        runSizes.set(r.name, Number(r.size || 0));
        const kb = Math.max(1, Math.round((r.size || 0) / 1024));
        opt.textContent = `${r.name} · ${fmtTime(r.duration_s)} · ${kb} KB`;
        frag.appendChild(opt);
      });
      el.replaySelect.replaceChildren(frag);
      if (current && runs.some((r) => r.name === current)) {
        el.replaySelect.value = current;
      }
    } catch (_) {
      // ignore network error
    }
  }

  async function loadReplayRun(name) {
    pauseReplay();
    const size = runSizes.get(name);
    if (size !== undefined && size > MAX_REPLAY_BYTES) {
      const mb = (size / (1024 * 1024)).toFixed(1);
      if (el.replayPanelTime) {
        el.replayPanelTime.textContent = `Too large (${mb} MB > 50 MB limit)`;
      }
      if (el.replaySelect) el.replaySelect.value = "";
      return;
    }
    try {
      const resp = await fetch(`/runs/${encodeURIComponent(name)}`);
      if (!resp.ok) return;
      const text = await resp.text();
      const frames = [];
      for (const line of text.split(/\r?\n/)) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        const obj = JSON.parse(trimmed);
        if (obj && obj.type === "header") continue;
        frames.push(obj);
      }
      if (frames.length === 0) return;
      closeModal(el.resetConfirmOverlay);
      isReplaying = true;
      replayRun = name;
      replayFrames = frames;
      replayIndex = 0;
      gaugeHistory = [];
      el.replayScrub.min = "0";
      el.replayScrub.max = String(frames.length - 1);
      el.replayScrub.value = "0";
      el.replayScrub.disabled = false;
      el.btnReplayPlay.disabled = false;
      if (el.replayEnded) el.replayEnded.hidden = true;
      el.replayStrip.hidden = false;
      renderReplayFrame(0);
      positionReplayPanel();
    } catch (_) {
      // ignore malformed run
    }
  }

  function renderReplayFrame(idx) {
    if (replayFrames.length === 0) return;
    const clamped = Math.max(0, Math.min(replayFrames.length - 1, idx));
    replayIndex = clamped;
    el.replayScrub.value = String(clamped);
    const frame = replayFrames[clamped];
    const t0 = (replayFrames[0].uptime_ms ?? 0) / 1000;
    const tEnd = (replayFrames[replayFrames.length - 1].uptime_ms ?? 0) / 1000;
    const tCur = (frame.uptime_ms ?? 0) / 1000;
    const timeText = `${fmtTime(Math.max(0, tCur - t0))} / ${fmtTime(Math.max(0, tEnd - t0))}`;
    el.replayRunName.textContent = replayRun || EM_DASH;
    el.replayTime.textContent = timeText;
    el.replayPanelTime.textContent = timeText;
    if (el.replayEnded) {
      el.replayEnded.hidden = !(clamped >= replayFrames.length - 1 && !replayPlaying);
    }
    render(frame);
  }

  function scrubReplayTo(idx) {
    const clamped = Math.max(0, Math.min(replayFrames.length - 1, idx));
    gaugeHistory = [];
    const start = Math.max(0, clamped - 120);
    for (let i = start; i < clamped; i++) {
      pushGaugeHistory(replayFrames[i]);
    }
    renderReplayFrame(clamped);
  }

  function playReplay() {
    if (!isReplaying || replayFrames.length === 0) return;
    if (replayIndex >= replayFrames.length - 1) {
      scrubReplayTo(0);
    }
    if (el.replayEnded) el.replayEnded.hidden = true;
    replayPlaying = true;
    el.btnReplayPlay.textContent = "PAUSE";
    stepReplay();
  }

  function pauseReplay() {
    replayPlaying = false;
    if (replayTimer !== null) {
      clearTimeout(replayTimer);
      replayTimer = null;
    }
    if (el.btnReplayPlay) el.btnReplayPlay.textContent = "PLAY";
  }

  function stepReplay() {
    if (!isReplaying || !replayPlaying || replayFrames.length === 0) return;
    if (replayIndex >= replayFrames.length - 1) {
      pauseReplay();
      if (el.replayEnded) el.replayEnded.hidden = false;
      return;
    }
    const curr = replayFrames[replayIndex];
    const next = replayFrames[replayIndex + 1];
    const rawDelta = Math.max(20, Math.min(2000, ((next.uptime_ms ?? 0) - (curr.uptime_ms ?? 0)) || 100));
    const delayMs = Math.max(10, rawDelta / replaySpeed);
    replayTimer = setTimeout(() => {
      replayTimer = null;
      if (!isReplaying || !replayPlaying) return;
      renderReplayFrame(replayIndex + 1);
      stepReplay();
    }, delayMs);
  }

  function exitReplay() {
    pauseReplay();
    isReplaying = false;
    replayFrames = [];
    replayRun = null;
    replayIndex = 0;
    gaugeHistory = [];
    if (el.replayEnded) el.replayEnded.hidden = true;
    el.replayStrip.hidden = true;
    el.replayPanel.hidden = true;
    el.btnReplay.setAttribute("aria-expanded", "false");
    el.btnReplayPlay.disabled = true;
    el.replayScrub.disabled = true;
    el.replaySelect.value = "";
    if (lastLiveSnap) {
      render(lastLiveSnap);
    } else {
      el.btnReset.disabled = false;
      el.btnReset.title = "";
      el.btnLockoutDrill.disabled = false;
      el.btnLockoutDrill.title = "";
      el.btnStopSuite.disabled = false;
      el.btnStopSuite.title = "";
      el.btnRunSuite.title = "";
      if (el.btnRec) el.btnRec.disabled = false;
      faultRows.forEach(({ btn }) => {
        btn.disabled = false;
        btn.title = "";
      });
    }
  }

  function renderRtBar(valEl, barEl, value, budget, unit) {
    const suffix = unit || "µs";
    if (value === null || value === undefined) {
      valEl.textContent = EM_DASH;
      valEl.className = "rt-val muted";
      barEl.style.width = "0%";
      barEl.style.background = COLORS.state.INIT;
      return;
    }
    valEl.textContent = `${value} ${suffix}`;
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

  const LATE_HIST_LABELS = [
    "under 100 µs",
    "100-250",
    "250-500",
    "500-750",
    "750-1000",
    "1000+",
  ];
  let lastHistKey = null;

  function renderLatencyHistogram(lateHist) {
    if (!el.rtHistogramBars || !el.rtHistogramPlaceholder) return;
    const hasHist = Array.isArray(lateHist) && lateHist.length === 6;
    if (!hasHist) {
      lastHistKey = null;
      el.rtHistogramBars.hidden = true;
      el.rtHistogramPlaceholder.hidden = false;
      if (el.rtHistogramNote) {
        el.rtHistogramNote.textContent = "awaiting data";
        el.rtHistogramNote.className = "mono section-note advisory";
      }
      return;
    }

    el.rtHistogramPlaceholder.hidden = true;
    el.rtHistogramBars.hidden = false;
    if (el.rtHistogramNote) {
      el.rtHistogramNote.textContent = "µs buckets";
      el.rtHistogramNote.className = "mono section-note muted";
    }

    const key = JSON.stringify(lateHist);
    if (key === lastHistKey) return;
    lastHistKey = key;

    const counts = lateHist.map((v) => Math.max(0, Number(v) || 0));
    const maxCount = Math.max(1, ...counts);
    const frag = document.createDocumentFragment();
    LATE_HIST_LABELS.forEach((label, idx) => {
      const count = counts[idx];
      const row = document.createElement("div");
      row.className = "rt-row";
      row.style.gridTemplateColumns = "108px 64px minmax(0, 1fr)";

      const lblSpan = document.createElement("span");
      lblSpan.className = "muted";
      lblSpan.textContent = label;

      const valSpan = document.createElement("span");
      valSpan.className = "rt-val";
      valSpan.style.fontSize = "14px";
      valSpan.textContent = String(count);

      const track = document.createElement("div");
      track.className = "rt-track";
      const fill = document.createElement("div");
      fill.className = "rt-fill";
      fill.style.width = `${((count / maxCount) * 100).toFixed(1)}%`;
      fill.style.background = idx === 5 && count > 0 ? COLORS.state.FAILSAFE : COLORS.muted;
      track.appendChild(fill);

      row.appendChild(lblSpan);
      row.appendChild(valSpan);
      row.appendChild(track);
      frag.appendChild(row);
    });
    el.rtHistogramBars.replaceChildren(frag);
  }

  function renderRealtime(rt, isQnx) {
    const data = rt || {};
    lastRealtime = data;
    const budget = data.budget_us || 10000;

    if (el.rtP50Row) el.rtP50Row.hidden = isQnx;
    if (el.rtP95Row) el.rtP95Row.hidden = isQnx;
    if (el.rtLateRow) el.rtLateRow.hidden = !isQnx;
    if (el.rtPeriodKv) el.rtPeriodKv.hidden = !isQnx;
    if (el.rtTicksKv) el.rtTicksKv.hidden = !isQnx;
    if (el.rtP99Label) el.rtP99Label.textContent = isQnx ? "exec p99" : "p99";
    if (el.rtMaxLabel) el.rtMaxLabel.textContent = isQnx ? "exec max" : "max";
    if (el.rtMissesLabel) el.rtMissesLabel.textContent = isQnx ? "deadline misses" : "misses";

    const rowCols = isQnx ? "max-content 104px minmax(0, 1fr)" : "";
    if (el.rtP99Row) el.rtP99Row.style.gridTemplateColumns = rowCols;
    if (el.rtMaxRow) el.rtMaxRow.style.gridTemplateColumns = rowCols;
    if (el.rtLateRow) el.rtLateRow.style.gridTemplateColumns = rowCols;

    if (!isQnx) {
      renderRtBar(el.rtP50, el.rtP50Bar, data.loop_p50_us, budget);
      renderRtBar(el.rtP95, el.rtP95Bar, data.loop_p95_us, budget);
    } else if (el.rtLate && el.rtLateBar) {
      renderRtBar(el.rtLate, el.rtLateBar, data.max_late_us, budget);
    }
    const useNsP99 = data.p99_exec_ns !== null && data.p99_exec_ns !== undefined;
    const useNsMax = data.max_exec_ns !== null && data.max_exec_ns !== undefined;
    const p99Val = useNsP99 ? data.p99_exec_ns : data.loop_p99_us;
    const maxVal = useNsMax ? data.max_exec_ns : data.loop_max_us;
    renderRtBar(el.rtP99, el.rtP99Bar, p99Val, useNsP99 ? budget * 1000 : budget, useNsP99 ? "ns" : "µs");
    renderRtBar(el.rtMax, el.rtMaxBar, maxVal, useNsMax ? budget * 1000 : budget, useNsMax ? "ns" : "µs");

    if (el.rtPeriod) {
      if (data.min_per_us != null && data.max_per_us != null) {
        el.rtPeriod.textContent = `${data.min_per_us}–${data.max_per_us} µs`;
        el.rtPeriod.className = "ink";
      } else {
        el.rtPeriod.textContent = EM_DASH;
        el.rtPeriod.className = "muted";
      }
    }

    if (el.rtTicks) {
      const ticksVal = (data.window_ticks !== null && data.window_ticks !== undefined)
        ? data.window_ticks
        : data.loop_seq;
      if (ticksVal !== null && ticksVal !== undefined) {
        el.rtTicks.textContent = String(ticksVal);
        el.rtTicks.className = "ink";
      } else {
        el.rtTicks.textContent = EM_DASH;
        el.rtTicks.className = "muted";
      }
    }

    const hasTiming = [
      data.loop_p50_us,
      data.loop_p95_us,
      data.loop_p99_us,
      data.loop_max_us,
      data.p99_exec_ns,
      data.max_exec_ns,
      data.loop_miss,
      data.max_late_us,
      data.min_per_us,
      data.max_per_us,
      data.loop_seq,
      data.window_ticks,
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

    el.suiteSummary.hidden = false;
    const results = suite && Array.isArray(suite.results) ? suite.results : [];
    const hasRun = Boolean(suite && (suite.running || suite.done || results.length > 0));

    if (!hasRun) {
      el.suiteTotal.textContent = "run the suite to fill this scorecard";
      el.suiteTotal.className = "mono section-note muted";
    } else {
      el.suiteTotal.textContent = `${suite.passed} of ${suite.total} passed`;
      el.suiteTotal.className = `mono section-note ${
        suite.done && suite.passed === suite.total ? "ink" : "state-degraded"
      }`;
    }

    const byName = new Map(results.map((r) => [r.name, r]));
    const frag = document.createDocumentFragment();
    FAULT_ORDER.forEach((name) => {
      const r = byName.get(name);
      const code = (r && r.code) || FAULT_CODES[name] || "";
      const label = (r && r.label) || FAULT_LABELS[name] || name;
      const row = document.createElement("div");
      row.className = "suite-row";
      const nameSpan = document.createElement("span");
      nameSpan.textContent = `${code} ${label}`;
      const statSpan = document.createElement("span");
      if (r) {
        statSpan.className = r.passed ? "muted" : "state-failsafe";
        const det = r.detect_ms ?? EM_DASH;
        const resp = r.respond_ms ?? EM_DASH;
        const rec = r.recover_ms ?? EM_DASH;
        statSpan.textContent = `${det}/${resp}/${rec} ms · ${r.passed ? "PASS" : "FAIL"}`;
      } else {
        statSpan.className = "muted";
        statSpan.textContent = `${EM_DASH}/${EM_DASH}/${EM_DASH} ms · ${EM_DASH}`;
      }
      row.appendChild(nameSpan);
      row.appendChild(statSpan);
      frag.appendChild(row);
    });
    el.suiteRows.replaceChildren(frag);
  }

  function renderProcesses(snap, isQnx) {
    const processes = snap && snap.processes;
    const hasProcs = Array.isArray(processes) && processes.length > 0;
    if (hasProcs) {
      const key = JSON.stringify(["list", processes]);
      if (key === lastProcsKey) return;
      lastProcsKey = key;

      el.procsNote.hidden = true;
      el.procsGrid.style.gridTemplateColumns = "";
      const rows = processes.map((p) => ({
        name: p.name || p.process || EM_DASH,
        pid: p.pid ?? EM_DASH,
        prio: p.prio ?? EM_DASH,
        p99: p.loop_p99 ?? (p.p99_us !== undefined && p.p99_us !== null ? `${p.p99_us} µs` : EM_DASH),
      }));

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
      return;
    }

    if (isQnx) {
      const statusStream = snap && snap.streams && snap.streams.status;
      const statusFresh = Boolean(
        statusStream &&
        statusStream.age_ms !== null &&
        statusStream.age_ms !== undefined &&
        !statusStream.stale &&
        statusStream.age_ms <= 500
      );
      const rt = (snap && snap.realtime) || {};
      const rec = (snap && snap.recovery) || {};
      const restarts = snap && snap.restarts !== undefined
        ? snap.restarts
        : (snap && snap.metrics && snap.metrics.restarts);

      const safetyDetail = (rt.loop_policy && rt.loop_prio != null)
        ? `${rt.loop_policy} ${rt.loop_prio}`
        : (statusFresh ? "running" : EM_DASH);
      const telemDetail = statusFresh ? "running" : EM_DASH;
      let estDetail = EM_DASH;
      if (rec.worker_alive === true) {
        estDetail = restarts != null ? `alive · ${restarts} restarts` : "alive";
      } else if (rec.worker_alive === false) {
        estDetail = restarts != null ? `down · ${restarts} restarts` : "down";
      }
      const supDetail = statusFresh ? "running" : EM_DASH;

      const rows = [
        ["safety_rm", safetyDetail],
        ["telemetry", telemDetail],
        ["estimator", estDetail],
        ["supervisor", supDetail],
      ];
      const key = JSON.stringify(["qnx", statusFresh, rows]);
      if (key === lastProcsKey) return;
      lastProcsKey = key;

      el.procsNote.hidden = statusFresh;
      if (!statusFresh) el.procsNote.textContent = "STATUS stale";
      el.procsGrid.style.gridTemplateColumns = "minmax(96px, 1fr) minmax(120px, 1.4fr)";

      const frag = document.createDocumentFragment();
      ["process", "status"].forEach((col) => {
        const h = document.createElement("span");
        h.className = "muted";
        h.textContent = col;
        frag.appendChild(h);
      });
      rows.forEach(([name, detail]) => {
        const nameCell = document.createElement("span");
        nameCell.textContent = name;
        const detailCell = document.createElement("span");
        detailCell.textContent = detail;
        frag.appendChild(nameCell);
        frag.appendChild(detailCell);
      });
      el.procsGrid.replaceChildren(frag);
      return;
    }

    const key = JSON.stringify(["default"]);
    if (key === lastProcsKey) return;
    lastProcsKey = key;

    el.procsNote.hidden = false;
    el.procsNote.textContent = "awaiting QNX target";
    el.procsGrid.style.gridTemplateColumns = "";

    const frag = document.createDocumentFragment();
    ["process", "pid", "prio", "loop p99"].forEach((col) => {
      const h = document.createElement("span");
      h.className = "muted";
      h.textContent = col;
      frag.appendChild(h);
    });
    DEFAULT_PROCS.forEach((r) => {
      [r.name, r.pid, r.prio, r.p99].forEach((val) => {
        const cell = document.createElement("span");
        cell.textContent = String(val);
        frag.appendChild(cell);
      });
    });
    el.procsGrid.replaceChildren(frag);
  }

  function isStandInSource(src) {
    const low = typeof src === "string" ? src.trim().toLowerCase() : "";
    return low === "dev-stand-in" || low === "fake" || low.includes("stand-in");
  }

  function isQnxSource(src) {
    const low = typeof src === "string" ? src.trim().toLowerCase() : "";
    return low === "qnx" || low.startsWith("qnx-");
  }

  function eventKey(ev) {
    const t = ev && ev.t_s !== undefined && ev.t_s !== null ? String(ev.t_s) : "";
    const text = (ev && (ev.display || ev.text)) || "";
    return `${t}|${text}`;
  }

  function isAlarmEvent(ev) {
    const sev = ev && ev.severity;
    return sev === "ALARM" || sev === "WARN";
  }

  function alarmSeverityRank(sev) {
    if (sev === "ALARM") return 0;
    if (sev === "WARN") return 1;
    return 2;
  }

  function getUnackedAlarms(snap) {
    const events = snap && Array.isArray(snap.events) ? snap.events : [];
    return events.filter((ev) => isAlarmEvent(ev) && !ackedAlarmKeys.has(eventKey(ev)));
  }

  function renderAlarmBanner(snap) {
    if (!el.alarmBanner) return;
    const unacked = getUnackedAlarms(snap);
    const sorted = unacked.slice().sort((a, b) => {
      const sr = alarmSeverityRank(a.severity) - alarmSeverityRank(b.severity);
      if (sr !== 0) return sr;
      const ta = a.t_s === null || a.t_s === undefined ? Number.POSITIVE_INFINITY : Number(a.t_s);
      const tb = b.t_s === null || b.t_s === undefined ? Number.POSITIVE_INFINITY : Number(b.t_s);
      return ta - tb;
    });
    const top = sorted[0] || null;
    el.alarmBanner.classList.toggle("is-unacked", unacked.length > 0);
    el.alarmBanner.classList.toggle("is-alarm", Boolean(top && top.severity === "ALARM"));
    el.alarmBanner.classList.toggle("is-warn", Boolean(top && top.severity === "WARN"));
    if (!top) {
      el.alarmBannerText.textContent = "no unacknowledged alarms";
      el.alarmBannerText.className = "alarm-banner-text muted";
      el.alarmBannerCount.textContent = "";
      if (el.btnAlarmAck) el.btnAlarmAck.disabled = true;
      return;
    }
    const time = fmtTime(top.t_s);
    const text = (top.display || top.text || "").replace(/\s+NONE$/, "");
    el.alarmBannerText.textContent = `${time}  ${text}`;
    el.alarmBannerText.className = `alarm-banner-text ${top.severity === "ALARM" ? "state-failsafe" : "state-degraded"}`;
    el.alarmBannerCount.textContent = `${unacked.length} unacknowledged`;
    el.alarmBannerCount.className = "alarm-banner-count muted";
    if (el.btnAlarmAck) el.btnAlarmAck.disabled = false;
  }

  function ackAllAlarms() {
    if (!lastSnap) return;
    const unacked = getUnackedAlarms(lastSnap);
    unacked.forEach((ev) => ackedAlarmKeys.add(eventKey(ev)));
    renderAlarmBanner(lastSnap);
  }

  function initVoice() {
    if (!el.btnVoice) return;
    const supported = typeof window !== "undefined" && "speechSynthesis" in window && typeof window.SpeechSynthesisUtterance === "function";
    if (!supported) {
      el.btnVoice.hidden = true;
      return;
    }
    try {
      voiceEnabled = window.localStorage.getItem(VOICE_KEY) === "1";
    } catch (_) {
      voiceEnabled = false;
    }
    syncVoiceButton();
    el.btnVoice.addEventListener("click", () => {
      voiceEnabled = !voiceEnabled;
      try {
        window.localStorage.setItem(VOICE_KEY, voiceEnabled ? "1" : "0");
      } catch (_) {
        // ignore storage failures
      }
      syncVoiceButton();
    });
  }

  function syncVoiceButton() {
    if (!el.btnVoice) return;
    el.btnVoice.setAttribute("aria-pressed", voiceEnabled ? "true" : "false");
    el.btnVoice.textContent = voiceEnabled ? "VOICE ON" : "VOICE OFF";
    el.btnVoice.setAttribute("aria-label", voiceEnabled ? "Voice callouts on" : "Voice callouts off");
    el.btnVoice.title = voiceEnabled ? "Voice callouts (on)" : "Voice callouts (off)";
  }

  function maybeSpeakStateTransition(snap) {
    if (!voiceEnabled || !("speechSynthesis" in window)) return;
    const st = snap && snap.state ? snap.state : {};
    const name = st.name || "UNKNOWN";
    const reason = st.reason_text || st.reason || "";
    const key = `${name}|${reason}`;
    if (lastSpokenStateKey === null) {
      lastSpokenStateKey = key;
      return;
    }
    if (key === lastSpokenStateKey) return;
    lastSpokenStateKey = key;
    const nowMs = Date.now();
    if (nowMs - lastSpokenAtMs < 1000) return;
    const stateWords = String(name).toLowerCase().replace(/_/g, " ");
    let reasonWords = String(reason).toLowerCase().replace(/_/g, " ").trim();
    if (reasonWords === "none") reasonWords = "";
    const line = reasonWords ? `NavGuard ${stateWords}, ${reasonWords}` : `NavGuard ${stateWords}`;
    try {
      window.speechSynthesis.cancel();
      const utter = new window.SpeechSynthesisUtterance(line);
      utter.rate = 1;
      utter.pitch = 1;
      utter.volume = 1;
      lastSpokenAtMs = nowMs;
      window.speechSynthesis.speak(utter);
    } catch (_) {
      // ignore speech errors
    }
  }

  function updateLinkLostDisplay() {
    if (!linkLost) return;
    const lastKnown = currentStateName ? currentStateName.replace(/_/g, " ") : EM_DASH;
    const sec = lastSnapshotAtMs !== null ? Math.max(0, (Date.now() - lastSnapshotAtMs) / 1000) : null;
    const secText = sec !== null ? `${sec.toFixed(1)} s since last snapshot` : "no snapshot received";

    const label = document.createElement("span");
    label.textContent = "NO DATA";
    el.stateWord.replaceChildren(createStateGlyph(null, "state-glyph"), label);
    el.stateWord.className = "state-word state-failsafe";

    const known = document.createElement("span");
    known.className = "muted";
    known.textContent = `last known: ${lastKnown}`;
    const sep = document.createTextNode("  \u00b7  ");
    const since = document.createElement("span");
    since.className = "muted";
    since.textContent = secText;
    el.stateReason.replaceChildren(known, sep, since);

    if (el.topTarget) {
      el.topTarget.textContent = "LINK LOST";
      el.topTarget.className = "state-failsafe";
      el.topTarget.title = "Link lost";
    }
  }

  function renderTopBar(liveSnap) {
    const data = liveSnap || {};
    const src = typeof data.source === "string" ? data.source : "";
    const isStandIn = isStandInSource(src);
    const isQnx = isQnxSource(src);
    if (isStandIn) {
      el.sourceChip.textContent = "DEV STAND-IN · not QNX";
      el.sourceChip.className = "source-chip mono is-dev";
      el.sourceChip.hidden = false;
    } else if (isQnx) {
      el.sourceChip.textContent = src.trim().toLowerCase() === "qnx" ? "QNX 8.0 target" : `QNX 8.0 · ${src}`;
      el.sourceChip.className = "source-chip mono is-qnx";
      el.sourceChip.hidden = false;
    } else if (src === "unknown-target") {
      el.sourceChip.textContent = "unknown target";
      el.sourceChip.className = "source-chip mono";
      el.sourceChip.hidden = false;
    } else if (src) {
      el.sourceChip.textContent = src;
      el.sourceChip.className = "source-chip mono";
      el.sourceChip.hidden = false;
    } else {
      el.sourceChip.hidden = true;
    }

    const stName = (data.state && data.state.name) || null;
    if (el.topStateBadge) {
      const lbl = document.createElement("span");
      lbl.className = "top-state-label";
      lbl.textContent = stName ? stName.replace(/_/g, " ") : EM_DASH;
      el.topStateBadge.replaceChildren(createStateGlyph(stName, "top-state-glyph"), lbl);
      el.topStateBadge.className = `top-state-badge mono ${STATE_CLASS[stName] || "state-init"}`;
    }

    if (linkLost && !isReplaying) {
      el.topTarget.textContent = "LINK LOST";
      el.topTarget.className = "state-failsafe";
      el.topTarget.title = "Link lost";
    } else {
      el.topTarget.textContent = data.target_addr || data.source || EM_DASH;
      el.topTarget.title = data.target_labeled ? "Target" : "Target address";
      el.topTarget.className = "ink";
    }
    const streams = data.streams || {};
    renderStreamPill(el.streamTelem, streams.telem);
    renderStreamPill(el.streamDecision, streams.decision);
    renderStreamPill(el.streamStatus, streams.status);
    el.topUptime.textContent = data.uptime_ms !== null && data.uptime_ms !== undefined
      ? fmtTime(data.uptime_ms / 1000)
      : EM_DASH;

    const recInfo = data.recording || {};
    isRecording = Boolean(recInfo.active);
    if (el.btnRec) {
      el.btnRec.disabled = isReplaying;
      el.btnRec.classList.toggle("is-recording", isRecording);
      el.btnRec.setAttribute("aria-pressed", isRecording ? "true" : "false");
      el.btnRec.textContent = isRecording ? `● REC ${fmtTime(recInfo.elapsed_s ?? 0)}` : "REC";
    }
    const isLockout = stName === "RECOVERY_LOCKOUT";
    el.btnReset.classList.toggle("is-lockout", !isReplaying && isLockout);
    el.btnReset.disabled = isReplaying;
    el.btnReset.title = isReplaying ? "Disabled: replay active" : "";
    positionReplayPanel();
  }

  function renderSchematic(snap) {
    if (!el.schematicSvg) return;
    const ns = "http://www.w3.org/2000/svg";
    const streams = (snap && snap.streams) || {};
    const telem = streams.telem || null;
    const decision = streams.decision || null;
    const status = streams.status || null;
    const workerAlive = snap && Object.prototype.hasOwnProperty.call(snap, "worker_alive") ? snap.worker_alive : (snap && snap.recovery ? snap.recovery.worker_alive : null);
    const restarts = snap && (snap.restarts !== undefined ? snap.restarts : (snap.metrics && snap.metrics.restarts));
    const estRestarting = typeof restarts === "number" && restarts > 0;
    const estAlive = workerAlive === true;
    const estDead = workerAlive === false;
    const telemStale = !telem || telem.age_ms === null || telem.age_ms === undefined || telem.stale || telem.age_ms > 500;
    const statusStale = !status || status.age_ms === null || status.age_ms === undefined || status.stale || status.age_ms > 500;
    const decisionStale = !decision || decision.age_ms === null || decision.age_ms === undefined || decision.stale || decision.age_ms > 500;

    function nodeHealth(kind) {
      if (kind === "estimator") {
        if (estDead) return { tone: "alarm", suffix: "dead" };
        if (estRestarting) return { tone: "warn", suffix: "restarting" };
        if (estAlive) return { tone: "ok", suffix: "alive" };
        return { tone: "unknown", suffix: "-" };
      }
      if (kind === "telemetry_rx") {
        if (telemStale) return { tone: "warn", suffix: "stale" };
        return { tone: "ok", suffix: "ok" };
      }
      if (kind === "safety_rm") {
        if (statusStale) return { tone: "warn", suffix: "stale" };
        return { tone: "ok", suffix: "ok" };
      }
      return { tone: "ok", suffix: "" };
    }

    function toneColor(tone) {
      if (tone === "alarm") return COLORS.state.FAILSAFE;
      if (tone === "warn") return COLORS.state.DEGRADED;
      if (tone === "unknown") return COLORS.muted;
      return COLORS.ink;
    }

    function hzLabel(stream) {
      if (!stream || stream.hz === null || stream.hz === undefined) return "- Hz";
      return `${Math.round(stream.hz)} Hz`;
    }

    const nodes = [
      { id: "host", label: "host planner", sub: "untrusted", x: 5, y: 142, w: 124, h: 40, health: { tone: "ok", suffix: "" } },
      { id: "telem", label: "telemetry_rx", sub: "FIFO 30", x: 136, y: 142, w: 124, h: 40, health: nodeHealth("telemetry_rx") },
      { id: "safety", label: "safety_rm", sub: "FIFO 50 cpu 3", x: 268, y: 142, w: 124, h: 40, health: nodeHealth("safety_rm") },
      { id: "act", label: "actuators", sub: "output", x: 400, y: 142, w: 124, h: 40, health: { tone: "ok", suffix: "" } },
      { id: "est", label: "estimator", sub: "uid 1000", x: 268, y: 216, w: 124, h: 40, health: nodeHealth("estimator") },
      { id: "sup", label: "supervisor", sub: "FIFO 20", x: 268, y: 72, w: 124, h: 40, health: { tone: "ok", suffix: "" } },
      { id: "guard", label: "guardian", sub: "FIFO 22", x: 268, y: 12, w: 124, h: 40, health: { tone: "ok", suffix: "" } },
    ];
    const byId = {};
    nodes.forEach((n) => { byId[n.id] = n; });
    function midRight(n){ return {x:n.x+n.w, y:n.y+n.h/2}; }
    function midLeft(n){ return {x:n.x, y:n.y+n.h/2}; }
    function midTop(n){ return {x:n.x+n.w/2, y:n.y}; }
    function midBottom(n){ return {x:n.x+n.w/2, y:n.y+n.h}; }

    const edges = [
      { from:"host", to:"telem", label: hzLabel(telem), kind:"data", stale: telemStale },
      { from:"telem", to:"safety", label:"", kind:"data", stale: telemStale },
      { from:"est", to:"safety", label:"proposals", kind:"data", stale: estDead },
      { from:"safety", to:"act", label: hzLabel(decision), kind:"data", stale: decisionStale },
      { from:"safety", to:"host", label:`${hzLabel(status)} STATUS`, kind:"back", stale: statusStale },
      { from:"guard", to:"sup", label:"", kind:"supervise", stale:false },
      { from:"sup", to:"safety", label:"", kind:"supervise", stale:false },
      { from:"sup", to:"est", label:"supervises", kind:"supervise", stale:false },
    ];

    const frag = document.createDocumentFragment();
    const defs = document.createElementNS(ns, "defs");
    function makeMarker(id, color) {
      const m = document.createElementNS(ns, "marker");
      m.setAttribute("id", id);
      m.setAttribute("viewBox", "0 0 10 10");
      m.setAttribute("refX", "9");
      m.setAttribute("refY", "5");
      m.setAttribute("markerWidth", "7");
      m.setAttribute("markerHeight", "7");
      m.setAttribute("orient", "auto-start-reverse");
      const p = document.createElementNS(ns, "path");
      p.setAttribute("d", "M 1 1 L 9 5 L 1 9 z");
      p.setAttribute("fill", color);
      m.appendChild(p);
      defs.appendChild(m);
    }
    makeMarker("arr-ink", COLORS.ink);
    makeMarker("arr-muted", COLORS.muted);
    makeMarker("arr-warn", COLORS.state.DEGRADED);
    frag.appendChild(defs);

    function addText(x, y, text, fill, size, anchor, bg) {
      if (bg) {
        const approxW = String(text).length * size * 0.62;
        const padX = 3;
        const padY = 2;
        let rx = x - padX;
        if (anchor === "middle") rx = x - approxW / 2 - padX;
        else if (anchor === "end") rx = x - approxW - padX;
        const rect = document.createElementNS(ns, "rect");
        rect.setAttribute("x", String(rx));
        rect.setAttribute("y", String(y - size - padY + 2));
        rect.setAttribute("width", String(approxW + padX * 2));
        rect.setAttribute("height", String(size + padY * 2));
        rect.setAttribute("fill", bg);
        rect.setAttribute("rx", "2");
        rect.setAttribute("ry", "2");
        frag.appendChild(rect);
      }
      const t = document.createElementNS(ns, "text");
      t.setAttribute("x", String(x));
      t.setAttribute("y", String(y));
      t.setAttribute("fill", fill);
      t.setAttribute("font-size", String(size));
      t.setAttribute("font-family", "JetBrains Mono, ui-monospace, monospace");
      t.setAttribute("text-anchor", anchor || "middle");
      t.textContent = text;
      frag.appendChild(t);
    }
    function addPath(d, color, dashed, markerEnd) {
      const p = document.createElementNS(ns, "path");
      p.setAttribute("d", d);
      p.setAttribute("fill", "none");
      p.setAttribute("stroke", color);
      p.setAttribute("stroke-width", "1.5");
      if (dashed) p.setAttribute("stroke-dasharray", "5 4");
      if (markerEnd) p.setAttribute("marker-end", markerEnd);
      frag.appendChild(p);
    }

    edges.forEach((e) => {
      const a = byId[e.from];
      const b = byId[e.to];
      let d = "";
      let lx = 0; let ly = 0; let anchor = "middle";
      const isSuper = e.kind === "supervise";
      const color = isSuper ? COLORS.muted : (e.stale ? COLORS.state.DEGRADED : COLORS.ink);
      const dashed = isSuper || e.stale;
      const marker = isSuper ? "url(#arr-muted)" : (e.stale ? "url(#arr-warn)" : "url(#arr-ink)");
      const labelBg = COLORS.paper2;
      if (e.from === "host" && e.to === "telem") {
        const s = midRight(a), t = midLeft(b); d = `M ${s.x} ${s.y} L ${t.x-8} ${t.y}`; lx = (s.x+t.x)/2; ly = a.y - 12;
      } else if (e.from === "telem" && e.to === "safety") {
        const s = midRight(a), t = midLeft(b); d = `M ${s.x} ${s.y} L ${t.x-8} ${t.y}`; lx = (s.x+t.x)/2; ly = a.y - 12;
      } else if (e.from === "est" && e.to === "safety") {
        const s = midTop(a), t = midBottom(b); d = `M ${s.x} ${s.y} L ${t.x} ${t.y+8}`; lx = s.x + 8; ly = (s.y+t.y)/2 + 4; anchor = "start";
      } else if (e.from === "safety" && e.to === "act") {
        const s = midRight(a), t = midLeft(b); d = `M ${s.x} ${s.y} L ${t.x-8} ${t.y}`; lx = (s.x+t.x)/2 - 30; ly = a.y - 12;
      } else if (e.from === "safety" && e.to === "host") {
        const y = 282;
        d = `M ${a.x + 20} ${a.y + a.h} L ${a.x + 20} ${y} L ${b.x + b.w - 20} ${y} L ${b.x + b.w - 20} ${b.y + b.h + 8}`;
        lx = (a.x + b.x + b.w) / 2; ly = y - 8;
      } else if (e.from === "guard" && e.to === "sup") {
        const s = midBottom(a), t = midTop(b); d = `M ${s.x} ${s.y} L ${t.x} ${t.y+8}`;
      } else if (e.from === "sup" && e.to === "safety") {
        const s = midBottom(a), t = midTop(b); d = `M ${s.x} ${s.y} L ${t.x} ${t.y+8}`;
      } else if (e.from === "sup" && e.to === "est") {
        const s = {x: a.x + a.w, y: a.y + a.h/2};
        const t = {x: b.x + b.w, y: b.y + b.h/2};
        const x = a.x + a.w + 18;
        d = `M ${s.x} ${s.y} L ${x} ${s.y} L ${x} ${t.y} L ${t.x+8} ${t.y}`;
        lx = x + 6; ly = (s.y + t.y) / 2 + 38; anchor = "start";
      }
      if (d) addPath(d, color, dashed, marker);
      if (e.label) {
        const labelColor = isSuper ? COLORS.muted : (e.stale ? COLORS.state.DEGRADED : COLORS.muted);
        addText(lx, ly, e.label, labelColor, 11, anchor, labelBg);
      }
    });

    nodes.forEach((n) => {
      const h = n.health || {tone:"ok", suffix:""};
      const stroke = toneColor(h.tone);
      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("x", String(n.x));
      rect.setAttribute("y", String(n.y));
      rect.setAttribute("width", String(n.w));
      rect.setAttribute("height", String(n.h));
      rect.setAttribute("rx", "4");
      rect.setAttribute("ry", "4");
      rect.setAttribute("fill", COLORS.paper2);
      rect.setAttribute("stroke", stroke);
      rect.setAttribute("stroke-width", "1.5");
      frag.appendChild(rect);
      addText(n.x + n.w/2, n.y + 16, n.label, COLORS.ink, 13, "middle");
      const subText = h.suffix && h.suffix !== "ok" && h.suffix !== "" ? `${n.sub} \u00b7 ${h.suffix}` : n.sub;
      addText(n.x + n.w/2, n.y + 30, subText, h.tone === "ok" ? COLORS.muted : stroke, 11, "middle");
    });

    el.schematicSvg.replaceChildren(frag);
  }

  function renderRail(snap) {
    const stName = (snap.state && snap.state.name) || null;
    const lastKnown = stName ? stName.replace(/_/g, " ") : EM_DASH;
    if (linkLost) {
      const label = document.createElement("span");
      label.textContent = "NO DATA";
      el.stateWord.replaceChildren(createStateGlyph(null, "state-glyph"), label);
      el.stateWord.className = "state-word state-failsafe";
      updateLinkLostDisplay();
    } else {
      const stateLabel = document.createElement("span");
      stateLabel.textContent = lastKnown;
      el.stateWord.replaceChildren(createStateGlyph(stName, "state-glyph"), stateLabel);
      el.stateWord.className = `state-word ${STATE_CLASS[stName] || "state-init"}`;

      const rawReason = snap.state && snap.state.reason;
      const reasonText = snap.state && snap.state.reason_text;
      const reason = !rawReason || rawReason === "NONE" ? "all checks met" : (reasonText || rawReason);
      const sinceVal = snap.state && snap.state.since_s !== null && snap.state.since_s !== undefined
        ? `${Number(snap.state.since_s).toFixed(1)} s`
        : EM_DASH;
      el.stateReason.textContent = `${reason} \u00b7 for ${sinceVal}`;
    }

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
        el.recHoldBar.style.transform = "scaleX(0)";
        el.recHoldBar.style.background = COLORS.state.INIT;
      } else {
        el.recHold.textContent = `met · ${rec.hold_ms} / ${holdTarget} ms`;
        el.recHold.className = "muted";
        el.recHoldBar.style.transform = "scaleX(1)";
        el.recHoldBar.style.background = COLORS.muted;
      }
    } else if (stName === "FAILSAFE" || stName === "DEGRADED") {
      if (!hasHold) {
        el.recHold.textContent = EM_DASH;
        el.recHold.className = "muted";
        el.recHoldBar.style.transform = "scaleX(0)";
        el.recHoldBar.style.background = COLORS.state.INIT;
      } else {
        const holdMs = rec.hold_ms;
        const pct = Math.max(0, Math.min(100, (holdMs / holdTarget) * 100));
        el.recHold.textContent = `${holdMs} / ${holdTarget} ms`;
        el.recHold.className = "state-degraded";
        el.recHoldBar.style.transform = `scaleX(${(pct / 100).toFixed(4)})`;
        el.recHoldBar.style.background = COLORS.state.DEGRADED;
      }
    } else {
      el.recHold.textContent = stName === "RECOVERY_LOCKOUT" ? "operator reset required" : EM_DASH;
      el.recHold.className = stName === "RECOVERY_LOCKOUT" ? "state-lockout" : "muted";
      el.recHoldBar.style.transform = "scaleX(0)";
      el.recHoldBar.style.background = COLORS.state.INIT;
    }

    if (el.recCompact) {
      const telemMark = rec.telem_ok === true ? "ok" : rec.telem_ok === false ? "fail" : EM_DASH;
      const workerMark = rec.worker_alive === true ? "ok" : rec.worker_alive === false ? "fail" : EM_DASH;
      const hbMark = rec.hb_ok === true ? "ok" : rec.hb_ok === false ? "fail" : EM_DASH;
      const holdMark = stName === "NORMAL" ? "ok" : (stName === "RECOVERY_LOCKOUT" ? "lockout" : (rec.hold_ms !== null && rec.hold_ms !== undefined ? `${rec.hold_ms}/${holdTarget}` : EM_DASH));
      el.recCompact.textContent = `telem ${telemMark} · worker ${workerMark} · hb ${hbMark} · hold ${holdMark}`;
    }
  }

  function renderOverview(snap) {
    renderTimeline(snap.timeline, snap.uptime_ms, snap.fault_ticks);

    const g = snap.gate || {};
    const prop = g.proposed || null;
    const acc = g.accepted || null;
    const decCls = decisionClass(g.action);

    if (prop && prop.label) {
      el.gpVx.textContent = EM_DASH;
      el.gpVy.textContent = EM_DASH;
      el.gpVz.textContent = EM_DASH;
      el.gpYaw.textContent = EM_DASH;
      el.gpDec.textContent = `from ${prop.label}`;
    } else {
      el.gpVx.textContent = prop ? fmtNum2(prop.vx, "NaN") : EM_DASH;
      el.gpVy.textContent = prop ? fmtNum2(prop.vy, "NaN") : EM_DASH;
      el.gpVz.textContent = prop ? fmtNum2(prop.vz, "NaN") : EM_DASH;
      el.gpYaw.textContent = prop ? fmtNum2(prop.yaw_rate, "NaN") : EM_DASH;
      el.gpDec.textContent = "from host planner";
    }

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
      el.gaDecText.textContent = gReason || "";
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
    renderSparkline(el.gTelemSpark, "telem", 500, 650, true, COLORS.state.FAILSAFE);
    renderSparkline(el.gHbSpark, "hb", 250, 350, true, COLORS.state.FAILSAFE);
    renderSparkline(el.gGpsSpark, "gps", 50, 100, false, COLORS.state.DEGRADED);
    renderSparkline(el.gConfSpark, "conf", 60, 100, false, COLORS.state.DEGRADED);
    renderSchematic(snap);
  }

  function renderFaultsView(snap) {
    const stName = (snap.state && snap.state.name) || null;
    const rec = snap.recovery || {};
    const suiteRunning = Boolean(snap.suite && snap.suite.running);
    const readiness = evaluateReadiness(snap);
    if (el.readinessLine) {
      if (isReplaying) {
        el.readinessLine.textContent = "DISABLED · replay active";
        el.readinessLine.className = "readiness-line mono section-note is-not-ready";
      } else if (readiness.ready) {
        el.readinessLine.textContent = "READY";
        el.readinessLine.className = "readiness-line mono section-note";
      } else {
        el.readinessLine.textContent = `NOT READY · ${readiness.reason}`;
        el.readinessLine.className = "readiness-line mono section-note is-not-ready";
      }
    }
    el.btnRunSuite.disabled = isReplaying || !readiness.ready;
    el.btnRunSuite.title = isReplaying
      ? "Disabled: replay active"
      : (readiness.ready ? "Run all bench faults sequentially (S)" : `NOT READY: ${readiness.reason}`);
    el.btnStopSuite.hidden = !suiteRunning;
    el.btnStopSuite.disabled = isReplaying;
    el.btnStopSuite.title = isReplaying ? "Disabled: replay active" : "";
    el.btnLockoutDrill.disabled = isReplaying || suiteRunning;
    el.btnLockoutDrill.title = isReplaying ? "Disabled: replay active" : "";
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

        ui.btn.disabled = isReplaying || anyActive || suiteRunning;
        ui.btn.title = isReplaying ? "Disabled: replay active" : "";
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
  }

  function renderMapView(snap) {
    if (snap.drone) {
      el.mapCoords.textContent = `N ${snap.drone.n.toFixed(1)} · E ${snap.drone.e.toFixed(1)} · ALT ${snap.drone.alt.toFixed(1)} m`;
    } else {
      el.mapCoords.textContent = `N ${EM_DASH} · E ${EM_DASH} · ALT ${EM_DASH}`;
    }
    drawMap(snap.path, snap.drone, snap.decision?.reason);
  }

  function render(snap) {
    renderTopBar(isReplaying ? lastLiveSnap : snap);
    const isQnx = isQnxSource(snap.source);

    currentStateName = (snap.state && snap.state.name) || null;
    lastSnap = snap;
    pushGaugeHistory(snap);
    renderRail(snap);
    renderAlarmBanner(snap);
    maybeSpeakStateTransition(snap);

    if (activeView === "overview") {
      renderOverview(snap);
    } else if (activeView === "faults") {
      renderFaultsView(snap);
    } else if (activeView === "realtime") {
      renderRealtime(snap.realtime, isQnx);
      renderProcesses(snap, isQnx);
      renderLatencyHistogram(snap.realtime && snap.realtime.late_hist);
    } else if (activeView === "map") {
      renderMapView(snap);
    } else if (activeView === "log") {
      renderEvents(snap);
    }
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

  function parseHashView() {
    const raw = window.location.hash.replace(/^#/, "").toLowerCase();
    return VIEWS.includes(raw) ? raw : "overview";
  }

  function setActiveView(viewName, updateHash = false) {
    const nextView = VIEWS.includes(viewName) ? viewName : "overview";
    activeView = nextView;
    viewSections.forEach((sec) => {
      sec.hidden = sec.dataset.view !== activeView;
    });
    navLinks.forEach((link) => {
      if (link.dataset.view === activeView) {
        link.setAttribute("aria-current", "page");
      } else {
        link.removeAttribute("aria-current");
      }
    });
    document.title = `NavGuard — ${VIEW_TITLES[activeView] || "Ground Control"}`;

    if (activeView !== "log" && el.replayPanel && !el.replayPanel.hidden) {
      el.replayPanel.hidden = true;
      if (el.btnReplay) el.btnReplay.setAttribute("aria-expanded", "false");
    }
    if (activeView === "map") {
      mapWidth = 0;
      mapHeight = 0;
    }
    if (updateHash && window.location.hash !== `#${activeView}`) {
      window.location.hash = activeView;
    }

    const snapToRender = isReplaying
      ? (replayFrames[replayIndex] || lastSnap)
      : lastLiveSnap;
    if (snapToRender) {
      render(snapToRender);
    }
  }

  function openCurrentViewPopout() {
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.open_view === "function") {
      window.pywebview.api.open_view(activeView);
      return;
    }
    const url = `${window.location.pathname}${window.location.search}#${activeView}`;
    window.open(url, "_blank", "noopener");
  }

  if (el.btnPopout) {
    el.btnPopout.addEventListener("click", openCurrentViewPopout);
  }

  window.addEventListener("hashchange", () => {
    setActiveView(parseHashView(), false);
  });
  setActiveView(parseHashView(), false);
  renderSuiteSummary(null);

  const sse = new EventSource("/events");
  let lastSseErrorLogKey = null;
  sse.addEventListener("error", (ev) => {
    // Named SSE "error" event from server (snapshot failure). Ignore
    // transport errors here (those have no data) — handled by onerror.
    if (!ev || typeof ev.data !== "string") return;
    let key = ev.data;
    try {
      const parsed = JSON.parse(ev.data);
      key = (parsed && parsed.error) ? String(parsed.error) : key;
    } catch (_) {
      // keep raw key
    }
    if (key !== lastSseErrorLogKey) {
      lastSseErrorLogKey = key;
      console.error("SSE snapshot error event:", ev.data);
    }
  });
  sse.onmessage = (ev) => {
    try {
      const parsed = JSON.parse(ev.data);
      if (parsed && parsed.type === "error") {
        return;
      }
      lastSnapshotAtMs = Date.now();
      if (linkLost) {
        linkLost = false;
      }
      lastLiveSnap = parsed;
      if (isReplaying) {
        renderTopBar(parsed);
      } else {
        render(parsed);
      }
    } catch (err) {
      const key = (err && err.message) ? err.message : String(err);
      if (key !== lastSseErrorLogKey) {
        lastSseErrorLogKey = key;
        console.error("SSE render error:", err);
      }
    }
  };
  sse.onerror = (ev) => {
    // Ignore named SSE error events from server (they carry data); only
    // treat transport-level failures as link loss.
    if (ev && typeof ev.data === "string") return;
    if (isReplaying) return;
    if (!linkLost) {
      linkLost = true;
      updateLinkLostDisplay();
    }
  };

  setInterval(() => {
    if (isReplaying) return;
    const stale = lastSnapshotAtMs !== null && (Date.now() - lastSnapshotAtMs) > 2000;
    if (stale && !linkLost) {
      linkLost = true;
    }
    if (linkLost) {
      updateLinkLostDisplay();
    }
  }, 500);
})();
