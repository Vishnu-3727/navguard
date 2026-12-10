# R1 — Prior Art Research: Ground-Control & Safety-Monitor UIs

Web-search synthesis across QGroundControl, Mission Planner, PX4 Flight Review, Foxglove Studio, ROS 2 `rqt_robot_monitor`, aircraft EICAS/ECAM crew alerting, and QNX Momentics / QNX 8.0 safety-monitor demos, mapped to [index.html](../../host/dashboard/index.html) and [app.js](../../host/dashboard/app.js).

> **Source verification note:** Web findings come from search summaries (domain names cited; exact deep URLs not fetched directly and marked where unverified). Repo citations reflect directly inspected files.

---

## Findings

### R1-1. State-shaded time-series sparklines for health metrics
- **Finding:** PX4 Flight Review shades the background of every time-series plot by the active flight mode so operators immediately correlate sensor/controller spikes with mode transitions.
- **Evidence:** PX4 Flight Review documentation (`px4.io` search summary); NavGuard currently renders instantaneous bars without history in `renderGauge` ([app.js:359-376](../../host/dashboard/app.js#L359-L376), [index.html:93-114](../../host/dashboard/index.html#L93-L114)).
- **Concrete dashboard change:** Add compact 10 s sparklines inside `gauges-grid` for `telem_age_ms`, `hb_age_ms`, `gps_quality`, and `nav_confidence`, with a dashed threshold line (500 ms, 250 ms, 50, 60) and background bands tinted by the safety state at each sample.
- **Effort:** M
- **Impact:** high

### R1-2. Synchronized timeline with fault-injection & causal event markers
- **Finding:** Foxglove Studio's State Transitions panel locks all panels to a single global timeline, aligns x-axes with adjacent plots, and shows exact transition details on hover.
- **Evidence:** Foxglove Studio docs (`foxglove.dev` search summary); NavGuard's `renderTimeline` ([app.js:324-357](../../host/dashboard/app.js#L324-L357)) draws state segments only, with no fault-injection ticks and at most 4 sampled text labels.
- **Concrete dashboard change:** Overlay vertical tick markers on `#timeline-bar` ([index.html:64](../../host/dashboard/index.html#L64)) for `inject`, `detect`, and `gate reject/clamp` events, with hover tooltips showing exact `t_s`, state, and trigger reason.
- **Effort:** M
- **Impact:** high

### R1-3. Dual-layer timeline strip for Gate Enforcement alongside Safety State
- **Finding:** PX4 Flight Review pairs a main flight-phase background with a dedicated bottom strip for VTOL sub-modes (blue/yellow/red), showing two coupled state machines in one horizontal band.
- **Evidence:** PX4 Flight Review docs (`px4.io` search summary); NavGuard tracks both `state.name` (`STATE TIMELINE`, [index.html:60-65](../../host/dashboard/index.html#L60-L65)) and `gate.action` (`PASS`/`CLAMP`/`HOLD`, [app.js:499-528](../../host/dashboard/app.js#L499-L528)), but only shows `gate.action` instantaneously.
- **Concrete dashboard change:** Add a 4 px sub-strip directly under `#timeline-bar` coloured by `gate.action` (`PASS` normal, `CLAMP` degraded, fallback/reject failsafe) over the same 10 s window so judges see planner misbehaviour and QNX gate clamping simultaneously.
- **Effort:** S
- **Impact:** high

### R1-4. Distinct `STALE` vs `ERROR` status badges and worst-status rollup
- **Finding:** ROS 2 `rqt_robot_monitor` distinguishes four diagnostic levels (`OK` green, `WARN` yellow, `ERROR` red, `STALE` grey/crossed-out for timed-out publishers) and propagates the worst child status to the parent subsystem.
- **Evidence:** ROS 2 `diagnostic_msgs` / `rqt_robot_monitor` docs (`ros2.org`, `github.com`, `foxglove.dev` search summaries); NavGuard's `QNX PROCESSES` grid ([index.html:148-157](../../host/dashboard/index.html#L148-L157), [app.js:378-404](../../host/dashboard/app.js#L378-L404)) prints `pid`, `prio`, and `loop p99` with no per-process health state.
- **Concrete dashboard change:** Add a status column (`OK`, `WARN`, `ERROR`, `STALE`) to `#procs-grid` and display a single worst-status summary badge in the `QNX PROCESSES` header so a hung `estimator` (`STALE`) reads differently from a crashed one (`ERROR`) in one glance.
- **Effort:** S
- **Impact:** high

### R1-5. EICAS/ECAM three-tier alerting hierarchy & severity-pinned event log
- **Finding:** Aircraft EICAS/ECAM (FAA 14 CFR § 25.1322) and Mission Planner route alerts strictly by urgency—pinning active Warnings (red) and Cautions (amber) at the top while relegating routine info to lower-priority message logs.
- **Evidence:** EICAS/ECAM standards (`faa.gov` / 14 CFR § 25.1322 referenced in search summary) and ArduPilot Mission Planner docs (`ardupilot.org` search summary); NavGuard's `#event-log` ([app.js:599-607](../../host/dashboard/app.js#L599-L607)) renders all events in uniform text, newest first.
- **Concrete dashboard change:** Color-code `#event-log` rows by severity (`FAILSAFE`/reject in `--state-failsafe`, `DEGRADED`/`CLAMP` in `--state-degraded`, `NORMAL` in `--color-muted`) and pin the active fault/alert banner above the scrolling log so routine recovery chatter never pushes the root cause off-screen.
- **Effort:** S
- **Impact:** high

### R1-6. ECAM "action to be taken" cue for `RECOVERY_LOCKOUT`
- **Finding:** Airbus ECAM uses a dedicated cyan/blue colour grammar to tell the crew the exact corrective action required, separating "what failed" from "what you must press".
- **Evidence:** ECAM alerting philosophy (`scribd.com`, `flightsimacademy.co.uk` search summaries); NavGuard's `RECOVERY CONDITIONS` prints `"operator reset required"` in `--state-lockout` ([app.js:490-491](../../host/dashboard/app.js#L490-L491)) while `#btn-reset` sits separately in `.topbar` ([index.html:23](../../host/dashboard/index.html#L23)).
- **Concrete dashboard change:** When `state === "RECOVERY_LOCKOUT"`, highlight `#btn-reset` with a high-contrast border/label (`ACTION: OPERATOR RESET`) and show an inline arrow/cue in `RECOVERY CONDITIONS` so judges immediately connect the lockout state to the human-in-the-loop reset.
- **Effort:** S
- **Impact:** med

### R1-7. Active-fault story pill bridging Fault Bench and Safety State
- **Finding:** QGroundControl's Fly Toolbar pairs a single top-level Flight Status pill with interactive component indicators so operators do not scan across distant corners of the screen during an incident.
- **Evidence:** QGroundControl Fly View docs (`qgroundcontrol.com` search summary); NavGuard places `SAFETY STATE` top-left ([index.html:27-57](../../host/dashboard/index.html#L27-L57)) and `FAULT BENCH` bottom-left ([index.html:117-133](../../host/dashboard/index.html#L117-L133)).
- **Concrete dashboard change:** When any fault in `snap.faults` is active or most recently completed, show a compact one-line summary pill directly under `#state-reason` (e.g., `F04 estimator_crash · det 8 ms · resp 12 ms`) so a 3-minute video viewer sees fault → detection → response without looking down.
- **Effort:** S
- **Impact:** high

### R1-8. QNX determinism & microkernel IPC proof metrics
- **Finding:** QNX Momentics System Profiler and QNX 8.0 safety-cockpit demos prove RTOS value visually by pairing thread scheduling/priority with IPC (`MsgSendPulse`) activity and bounded loop jitter under 100% CPU-starvation stress tests.
- **Evidence:** QNX Momentics System Profiler docs (`qnx.com` search summary) and QNX 8.0 safety HMI demo (`qnx.software`, `devpost.com` search summaries); NavGuard's `#procs-grid` ([index.html:148-157](../../host/dashboard/index.html#L148-L157)) shows `loop p99` only, and lacks `max` jitter or IPC/CPU stress context (cf. CPU-stress differentiator in [2026-12-08-navguard-design.md:20](../superpowers/specs/2026-12-08-navguard-design.md#L20)).
- **Concrete dashboard change:** Add `max` jitter (or `p99 / max µs`) and a `SCHED_FIFO` / pulse-rate or CPU-load summary row to `QNX PROCESSES` (showing `—` when unpopulated on stand-in), making the RTOS determinism claim immediately legible to QNX judges.
- **Effort:** M
- **Impact:** high

### R1-9. HUD-style proposed vs. accepted velocity vectors on the flight map
- **Finding:** QGroundControl and Mission Planner overlay directional vectors and safety cues directly onto the Fly View map/HUD so spatial anomalies are visible without reading numeric tables.
- **Evidence:** QGroundControl HUD docs (`qgroundcontrol.com`) and Mission Planner HUD docs (`ardupilot.org`); NavGuard's `drawMap` ([app.js:212-322](../../host/dashboard/app.js#L212-L322)) draws the path and drone heading triangle, while proposed vs. accepted velocities live only in `COMMAND GATE` ([index.html:69-90](../../host/dashboard/index.html#L69-L90)).
- **Concrete dashboard change:** On `#map-canvas`, draw two thin velocity vector arrows from the drone glyph—dashed/muted for `gate.proposed (vx, vy)` and solid state-coloured for `gate.accepted (vx, vy)`—plus a subtle geofence/home-return ring when `HOLD`/`RTL` is active.
- **Effort:** M
- **Impact:** med

### R1-10. Click-to-inspect detail drawer on status & recovery rows
- **Finding:** Both QGroundControl (clicking an amber/red Flight Status box opens Pre-Flight Arming Checks) and `rqt_robot_monitor` (double-clicking a node opens key-value diagnostics) keep the main surface clean while offering one-click root-cause detail.
- **Evidence:** QGC Fly View docs (`qgroundcontrol.com`) and `rqt_robot_monitor` docs (`github.com`, `amd.com`); NavGuard displays fixed-format strings in `#state-reason` and `.recovery-list` ([app.js:433-494](../../host/dashboard/app.js#L433-L494)).
- **Concrete dashboard change:** Allow clicking `#state-reason` or any `QNX PROCESSES` row to toggle a compact inline detail popover showing exact threshold comparisons, last exit status, and `slog2` / gate reason codes.
- **Effort:** M
- **Impact:** low

### R1-11. Optional audio callout toggle for fault-test runs
- **Finding:** Mission Planner pairs HUD warnings with text-to-speech callouts and EICAS/ECAM pairs Master Warning/Caution with distinct aural chimes so operators notice state changes without watching the screen continuously.
- **Evidence:** Mission Planner HUD docs (`ardupilot.org`) and EICAS/ECAM alerting docs (`flightsimacademy.co.uk`); NavGuard has no audio feedback ([index.html:14-24](../../host/dashboard/index.html#L14-L24)).
- **Concrete dashboard change:** Add a muted-by-default `AUDIO` toggle in `.topbar` using Web Audio chimes / `speechSynthesis` on state transitions (`FAILSAFE`, `RECOVERY_LOCKOUT`), helpful during live fault-bench testing and muted cleanly for video capture.
- **Effort:** S
- **Impact:** low

---

## Top-10 Ranked Recommendations (Judge Clarity × Feasibility)

| Rank | ID | Change | Effort | Impact |
|---|---|---|---|---|
| 1 | R1-3 | Add 4 px `COMMAND GATE` enforcement sub-strip under `STATE TIMELINE` | S | high |
| 2 | R1-7 | Show active-fault summary pill (`code · det ms · resp ms`) under `#state-reason` | S | high |
| 3 | R1-4 | Add `OK / WARN / ERROR / STALE` badges + worst-status rollup to `QNX PROCESSES` | S | high |
| 4 | R1-5 | Color-code `EVENTS` by severity and pin active fault/alert above normal memos | S | high |
| 5 | R1-1 | Add 10 s state-shaded sparklines with threshold lines to the 4 health gauges | M | high |
| 6 | R1-2 | Add fault inject/detect/reject tick markers & hover tooltips to `STATE TIMELINE` | M | high |
| 7 | R1-8 | Show `p99 / max µs` jitter + `SCHED_FIFO` / IPC proof row in `QNX PROCESSES` | M | high |
| 8 | R1-6 | Highlight `OPERATOR RESET` as ECAM-style required action during `RECOVERY_LOCKOUT` | S | med |
| 9 | R1-9 | Draw proposed vs. accepted velocity vectors & fallback ring on `#map-canvas` | M | med |
| 10 | R1-10 | Add click-to-inspect threshold/process detail popover on `#state-reason` & procs | M | low |
