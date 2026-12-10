# R4 — Reference Dashboards (NIDAR AirMouse GCS & CAC 2027 Rover)

> Note: The reference sources under `docs/research/sources/` (`nidar/` and `cac/`) were removed from the repo; the evidence line numbers below refer to the earlier copy.

Audit of the user's reference ground-control dashboards in `docs/research/sources/nidar/` and `docs/research/sources/cac/` against NavGuard (`host/dashboard/`), tailored for QNX Global Hackathon judges (3-minute video) and the fault-test operator.

---

### R4-1: Per-stream link health line instead of a single `link_ms` dot
- **Finding:** NIDAR shows both a top-bar `linkPill` (`Waiting` / `Live · <sender> · <Hz>` / `Signal lost N s`) and a `health-strip` of per-topic Hz chips (`scan`, `map`, `odom`, `camera`, `flow`, `range`, `Pi temp`) coloured by expected rate. CAC `R1_prior_art.md` recommends per-stream rate/age/loss/kbps, while `R7_operator_ux.md` warns to collapse them into a fixed-width summary chip (e.g. `STREAMS 5/5`) so adjacent UI never shifts during faults. NavGuard already has a single `link` dot + `ms` in `.topbar-meta` (`host/dashboard/index.html:20`, `app.js:422-423`) and `telemetry age` / `heartbeat` gauges (`index.html:94-103`), but no per-stream Hz, drop/loss count, or distinction between "never connected" and "lost N s ago".
- **Evidence:** `docs/research/sources/nidar/index.html:26,92-100`; `docs/research/sources/nidar/app.js:758-811,1123-1147`; `docs/research/sources/cac/R1_prior_art.md:107-122`; `docs/research/sources/cac/R7_operator_ux.md:7-15`; `host/dashboard/index.html:18-22,94-103`; `host/dashboard/app.js:422-423`.
- **Concrete dashboard change:** Upgrade `top-link` in `index.html:20` / `app.js:422-423` to a fixed-width state string (`awaiting` / `<ms> ms · <Hz> Hz` / `lost <N> s`) using `muted` before first packet, and add a compact 1-line stream-health row (`TELEM`, `PROP`, `DECISION`, `STATUS` Hz/age) in `panel-telemetry`.
- **Effort:** S
- **Impact:** high

### R4-2: Automatic run recording & time-accurate replay with seek lookback
- **Finding:** NIDAR automatically records every flight to `.amgs`, shows a blinking `REC <mm:ss>` pill in the header, and replays runs inside the same Live view via `#replayBanner` (Play/Pause, `0.5×–4×` speed, scrub bar, `ArrowLeft`/`Right` frame step, `Shift` for 10 frames, and `lastAtOrBefore()` lookback). CAC `R1_prior_art.md` stresses wiring recording early and driving replay by recorded timestamps rather than fixed tick intervals. NavGuard has **no** recording or replay (`host/dashboard/server.py:72-110`, `flight_loop.py`, `app.js`).
- **Evidence:** `docs/research/sources/nidar/README.md:155-162`; `docs/research/sources/nidar/index.html:27,34-47`; `docs/research/sources/nidar/app.js:1211-1313,1590-1620`; `docs/research/sources/cac/R1_prior_art.md:38-55,172-186`; `host/dashboard/server.py:72-110`.
- **Concrete dashboard change:** Log timestamped `snapshot()` frames (or fault-test sessions) to JSONL in `server.py` with a `REC 00:00` chip in `.topbar`, and add a minimal replay bar in `index.html`/`app.js` that feeds recorded snapshots into `render(snap)` with `Space` play/pause and speed controls for deterministic judge demos.
- **Effort:** M
- **Impact:** high

### R4-3: Run & fault-recovery timers with target SLA markers
- **Finding:** NIDAR's `Mission time` tile tracks elapsed time against a `30:00` limit with a progress bar and a `15:00 fast-completion bonus` tick mark. NavGuard already has `uptime` (`host/dashboard/index.html:21`), state `since_s` (`app.js:435-436`), a `healthy hold 1000 ms` bar (`index.html:54-55`, `app.js:476-494`), and per-stage `reached_ms` in Fault Bench (`app.js:558-561`), but lacks an active fault elapsed timer and has no visual budget/target tick on the recovery or latency readouts.
- **Evidence:** `docs/research/sources/nidar/index.html:52-57`; `docs/research/sources/nidar/style.css:184-188`; `docs/research/sources/nidar/app.js:864-870`; `host/dashboard/index.html:21,54-55`; `host/dashboard/app.js:435-436,476-494,558-561`.
- **Concrete dashboard change:** Show a live `T+<ms> ms` elapsed timer in the `FAULT BENCH` header while any fault is `active`, and add a subtle budget tick/label on `hold-track` and fault stage cells (e.g., highlighting detect/respond speed vs. threshold) so judges see real-time margins at a glance.
- **Effort:** S
- **Impact:** med

### R4-4: Alert handling — audio cues, non-blocking toasts, and safe reset confirmation
- **Finding:** CAC `alerts.py` synthesizes distinct WAV cues (`link_lost`, `kill`, `critical`, `stall`) with mute support, and `R7_operator_ux.md` notes to escalate critical faults audibly while avoiding startup/reconnect false alarms. NIDAR uses a non-blocking `#toast` banner for feedback (`Flight saved` → `Replay it`) and a two-step `#confirmModal` for destructive actions. NavGuard has **no** audio alerts, **no** toasts, and `OPERATOR RESET` (`host/dashboard/index.html:23`, `app.js:190-198`) fires `POST /reset` on a single click without confirmation or ack feedback.
- **Evidence:** `docs/research/sources/cac/alerts.py:28-53,115-170`; `docs/research/sources/cac/R7_operator_ux.md:61-68`; `docs/research/sources/nidar/index.html:399-408,434`; `docs/research/sources/nidar/app.js:106-121,1731-1780`; `host/dashboard/index.html:23`; `host/dashboard/app.js:190-198`.
- **Concrete dashboard change:** Add a Web Audio API tone generator (zero external files) with a `Mute / Audio` toggle in `.topbar` for `FAILSAFE`, `RECOVERY_LOCKOUT`, and `LINK LOST`; add a small bottom-right toast for command ACKs and fault errors; and add a 3-second two-step inline confirm on `OPERATOR RESET` when not in `RECOVERY_LOCKOUT`.
- **Effort:** S
- **Impact:** med

### R4-5: Keyboard help overlay & focus-safe shortcuts
- **Finding:** CAC `README.md` documents all hotkeys cleanly and `R7_operator_ux.md` flags button-focus stealing (clicking a button leaves focus on it so `Enter`/`Space` re-triggers it) and recommends `?`/`F1` global help. NIDAR guards `INPUT`/`TEXTAREA`/`SELECT`/`BUTTON` in its `keydown` handler and binds `Escape` to close modals. NavGuard already supports `1`–`0` fault triggers with an input-tag guard (`host/dashboard/app.js:200-210`) and hints `keys 1–0` (`index.html:120`), but has **no** `?`/`F1` help overlay, no `R` reset shortcut, no `Esc` close, and fault buttons retain focus after click.
- **Evidence:** `docs/research/sources/cac/README.md:29-44`; `docs/research/sources/cac/R7_operator_ux.md:25-33`; `docs/research/sources/nidar/app.js:1607-1620`; `host/dashboard/index.html:120`; `host/dashboard/app.js:148,200-210`.
- **Concrete dashboard change:** Add a `?` button in `.topbar` and `?`/`F1` keybinding opening a compact keyboard-help modal (`1–0` faults, `R` reset, `S` snapshot, `Space` replay, `Esc` close); call `btn.blur()` after fault/reset clicks so keyboard shortcuts never collide with focused buttons.
- **Effort:** S
- **Impact:** med

### R4-6: One-click state & canvas snapshots
- **Finding:** NIDAR provides a `Snapshot` button that downloads a timestamped JPEG (`airmouse_snap_02m15s.jpg`) and shows a toast. CAC `R1_prior_art.md` also recommends an end-of-run summary export (duration, fault counts, states, events). NavGuard has **no** snapshot or export feature (`host/dashboard/index.html`, `app.js`, `server.py`).
- **Evidence:** `docs/research/sources/nidar/index.html:133`; `docs/research/sources/nidar/app.js:1945-1963`; `docs/research/sources/cac/R1_prior_art.md:269-278`; `host/dashboard/app.js:1-618`.
- **Concrete dashboard change:** Add a `Snapshot` button (`S` shortcut) in `.topbar` or `panel-ops` that downloads a timestamped JSON bundle of the current `snapshot()` (metrics `p50/p95/p99/max`, fault stage latencies, events) alongside a PNG export of `map-canvas` (`navguard_snap_00m12s.png`) purely client-side.
- **Effort:** S
- **Impact:** med

### R4-7: Pre-run readiness checklist & connection diagnostics sheet
- **Finding:** NIDAR's `Setup` sheet verifies receiver listening, firewall, local IPs, target SSH reachability, and packet Rx/loss counts, while its `Waiting` overlay guides setup and offers `Play demo flight`. CAC `R1_prior_art.md` & `R7_operator_ux.md` recommend an ordered, auto-evaluating `PRE-RUN` gate with failing items shown inline. NavGuard already has a `RECOVERY CONDITIONS` list (`host/dashboard/index.html:49-56`) and a `DEV STAND-IN · not QNX` chip (`index.html:16`, `app.js:408-419`), plus `awaiting QNX target` on QNX processes (`index.html:146`), but **no** pre-run checklist or connection diagnostics sheet.
- **Evidence:** `docs/research/sources/nidar/index.html:107-120,411-432`; `docs/research/sources/nidar/app.js:1466-1532`; `docs/research/sources/cac/R1_prior_art.md:74-92,294-300`; `docs/research/sources/cac/R7_operator_ux.md:52-60`; `host/dashboard/index.html:16,49-56,146`; `host/dashboard/app.js:408-419`.
- **Concrete dashboard change:** Make the `target` / `link` area in `.topbar` clickable to open a `Pre-run / Link` popover checking: UDP bridge listening, target IP:port reachable, source = QNX 8.0 (not stand-in), all 4 QNX processes alive, and `uptime`/packets flowing—showing a single `READY` / `NOT READY (<reason>)` summary.
- **Effort:** M
- **Impact:** high

### R4-8: Event log design — severity/source badges, filter, and DOM-stable updates
- **Finding:** NIDAR's event log colour-codes `.ev-<kind>` dots, checks `atBottom` before auto-scrolling, and uses `htmlIfChanged` (`app.js:99-104`) to avoid resetting hover/selection/scroll on 10–20 Hz updates. CAC `R1_prior_art.md` & `R7_operator_ux.md` add severity levels, source badges (`ROVER`/`OP`), and filtering. NavGuard's `flight_loop.py:852` already sends `ev.kind`, yet `host/dashboard/app.js:599-607` ignores `kind`, rewrites `el.eventLog.innerHTML` on every 10 Hz SSE frame, has no filter, and clips text with `text-overflow: ellipsis` (`style.css:541`) without a tooltip.
- **Evidence:** `docs/research/sources/nidar/app.js:99-104,966-985`; `docs/research/sources/cac/R1_prior_art.md:243-256`; `docs/research/sources/cac/R7_operator_ux.md:88-96`; `host/dashboard/flight_loop.py:851-854`; `host/dashboard/app.js:599-607`; `host/dashboard/style.css:528-542`.
- **Concrete dashboard change:** Add `htmlIfChanged` (or string-equality guard) in `app.js:600`, render `ev.kind` as a semantic colour pip + source tag (`QNX` / `FAULT` / `OP`), add `title="${text}"` for clipped lines, and add a compact `All | Faults | State` filter in the `EVENTS` header.
- **Effort:** S
- **Impact:** high

### R4-9: Visual style choices — preserve austere instrument panel, adopt layout stability & empty state
- **Finding:** NIDAR uses rounded cards (`--r: 12px`), shadows, and light/dark themes (`nidar/style.css:1-84`) plus a clear `Waiting` overlay (`nidar/index.html:107-120`). CAC `R7_operator_ux.md` highlights keeping dark map grounds high-contrast (`MAP_FREE` dark) and avoiding layout-shifting conditional chips. NavGuard's design brief (`docs/DASHBOARD_DESIGN.md:28`) explicitly specifies 0-radius hairlines, no shadows, and OKLCH dark instrument tokens (`host/dashboard/style.css:1-45`), and already uses dark `--color-paper-2` for the map (`style.css:4`).
- **Evidence:** `docs/research/sources/nidar/style.css:1-84`; `docs/research/sources/nidar/index.html:107-120`; `docs/research/sources/cac/R7_operator_ux.md:7-15,43-51,97-105`; `docs/DASHBOARD_DESIGN.md:1-29`; `host/dashboard/style.css:1-45`.
- **Concrete dashboard change:** Keep NavGuard's 0-radius OKLCH instrument aesthetic intact; borrow only (a) a crisp `awaiting telemetry` inline empty state inside `map-wrap` when `snap.drone` is null, and (b) fixed-width/reserved slots for conditional badges (`source-chip`, `procs-note`) so nothing shifts horizontally on video.
- **Effort:** S
- **Impact:** low

### R4-10: Interactive flight-path map (zoom, pan, double-click reset, cursor coords)
- **Finding:** NIDAR's 2D map (`nidar/app.js:176-212, 500-509, 1371-1415`) supports wheel zoom around cursor, pointer-drag pan, double-click to reset fit, and live cursor `(x, y)` coordinates in the footer. NavGuard's `drawMap` (`host/dashboard/app.js:212-322`) auto-fits bounds every frame and shows drone `N · E · ALT` (`app.js:590-594`), with no zoom/pan or hover coordinates.
- **Evidence:** `docs/research/sources/nidar/app.js:176-212,500-509,1371-1415`; `host/dashboard/app.js:212-322,590-594`.
- **Concrete dashboard change:** Add optional wheel-zoom and drag-pan to `map-canvas` with double-click returning to auto-fit mode (defaulting to auto-fit for hands-free video recording), and display cursor `N, E` coordinates in `#map-coords` on hover.
- **Effort:** S
- **Impact:** low

---

## Top-10 Ranked List

1. **R4-8 — Event log severity/source badges, filter, and `htmlIfChanged` DOM stability** (Effort: S, Impact: high) — Immediate readability and selection/scroll stability using `ev.kind` already sent by `flight_loop.py`.
2. **R4-1 — Per-stream link health line & 3-state fixed-width link pill** (Effort: S, Impact: high) — Makes UDP link degradation and stream drops unmistakable without layout shift.
3. **R4-2 — Automatic run recording & client-side replay with scrub/speed** (Effort: M, Impact: high) — Enables repeatable fault-demo playback for judges and post-test debugging.
4. **R4-7 — Pre-run readiness checklist & connection diagnostics popover** (Effort: M, Impact: high) — Replaces guesswork before fault runs with an explicit `READY / NOT READY` gate.
5. **R4-3 — Active fault elapsed timer & recovery/latency budget markers** (Effort: S, Impact: med) — Highlights QNX real-time detection/response speed against thresholds on video.
6. **R4-4 — Audio alert cues (Web Audio), toasts, and safe reset confirm** (Effort: S, Impact: med) — Audible `FAILSAFE`/`LOCKOUT` cues and protection against accidental `OPERATOR RESET`.
7. **R4-6 — One-click JSON + map PNG snapshot export** (Effort: S, Impact: med) — Fast evidence capture during fault tests for hackathon documentation.
8. **R4-5 — `?`/`F1` keyboard help overlay & button-blur after click** (Effort: S, Impact: med) — Discoverable shortcuts for the operator and zero focus-stealing accidents.
9. **R4-10 — Interactive map zoom/pan with double-click back to auto-fit** (Effort: S, Impact: low) — Helpful for inspecting tight path deviations without breaking auto-fit demos.
10. **R4-9 — Austere style preservation + empty-state & reserved chip slots** (Effort: S, Impact: low) — Keeps `DASHBOARD_DESIGN.md` discipline while eliminating startup ambiguity and horizontal jitter.
