# R2 Code Audit — `host/dashboard/` & `host/bridge/qnx_bridge.py`

Audit of the NavGuard ground-control dashboard (`host/dashboard/index.html`, `style.css`, `app.js`, `flight_loop.py`, `server.py`) and UDP bridge (`host/bridge/qnx_bridge.py`) against `docs/DASHBOARD_DESIGN.md` and `docs/superpowers/specs/2026-12-08-navguard-design.md`, for both the 3-minute hackathon video and real QNX 8.0 target operation.

---

## Findings

### R2-1 — `F08` (`packet_duplicate`) and `F10` (`packet_delay`) always time out and fail
- **Finding:** Correctness bug. Triggering `packet_duplicate` or `packet_delay` injects the packet, but `FlightLoop._has_detected()` and `FlightLoop._find_response()` have no branches for either fault name and unconditionally return `False` / `None`. Both faults always fail at `detected` after 2.5 s with `"no target detection within timeout"`.
- **Evidence:** `host/dashboard/flight_loop.py:564-604`, `host/dashboard/flight_loop.py:606-623`, `host/dashboard/flight_loop.py:252-261`.
- **Concrete dashboard change:** Either (a) add `STATUS` counter/event matching for `duplicate_rejected` / `stale_rejected` (and display a `REJECTED` / `IGNORED` response badge rather than expecting a `FAILSAFE` state transition), or (b) label `F08`/`F10` as protocol-hygiene checks whose `detected`+`response` stage verifies `accepted_frames` / `duplicate_rejected` deltas from target `STATUS`.
- **Effort:** M | **Impact:** high

### R2-2 — Telemetry age, heartbeat age, and recovery hold are host-computed, not target-reported
- **Finding:** Honesty violation & real-target breakage. `telem_age_ms`, `hb_age_ms`, `telem_ok`, `hb_ok`, and `hold_ms` are computed on the host from `now - self._last_telem_tx` and `now - self._last_prop_tx` (host transmit timestamps), and `hold_ms` is hardcoded to `1000` when `ST_NORMAL`. If packets are dropped/delayed on the wire, or if the QNX target's own estimator heartbeat stalls, the dashboard still displays `met · 20 ms` while the target is in `FAILSAFE`.
- **Evidence:** `host/dashboard/flight_loop.py:413-460`, `host/dashboard/flight_loop.py:678-687`, `host/dashboard/flight_loop.py:758-767`, `host/dashboard/flight_loop.py:807-825`.
- **Concrete dashboard change:** Report `telem_age_ms`, `hb_age_ms`, and `hold_ms` from target `STATUS` fields when present; when the target does not report them, render `— (host tx)` or `—` instead of presenting host TX intervals as target health.
- **Effort:** M | **Impact:** high

### R2-3 — Real QNX target assumptions break `source` badge and proposal/heartbeat flow
- **Finding:** Real-target breakage. (1) `read_target_label()` returns `"unknown-target"` if `STATUS` omits `target=...`, which `app.js` renders with green `.is-qnx` styling as `QNX 8.0 · unknown-target`. (2) `FlightLoop._step_once()` assumes the host sends `MSG_PROPOSAL` every 20 ms (`_last_prop_tx`), whereas on the real QNX target the on-target navigation worker generates proposals internally; host `_last_prop_tx` is meaningless there.
- **Evidence:** `host/dashboard/flight_loop.py:78-87`, `host/dashboard/app.js:408-419`, `host/dashboard/flight_loop.py:371-409`, `docs/superpowers/specs/2026-12-08-navguard-design.md:14`.
- **Concrete dashboard change:** Require an explicit `target=qnx...` (or `QNX` banner) in `STATUS` before showing `.is-qnx` green; otherwise show `awaiting target` / `unknown target` in neutral `--state-init`. Allow `FlightLoop` to suppress host `MSG_PROPOSAL` transmission when running against a QNX target with an on-board estimator.
- **Effort:** M | **Impact:** high

### R2-4 — `fallback` displays `HOLD` while `NORMAL`, and `apply_fallback()` sticks permanently
- **Finding:** Confusing text & correctness bug. `state.fallback` always reads `self.sim.fallback_action` (initialized to `ACT_HOLD`), so the Safety State strip displays `fallback: HOLD` even while the drone is `NORMAL` and `PASS`ing commands. Additionally, `_step_once()` calls `self.sim.apply_fallback(latest_decision.action)` on any `HOLD`/`LAND`/`RTL`/`DISARM` decision, permanently overwriting `fallback_action` even after returning to `NORMAL`.
- **Evidence:** `host/dashboard/flight_loop.py:323-329`, `host/dashboard/flight_loop.py:794`, `host/simulator/drone_sim.py:60`, `host/dashboard/app.js:438`.
- **Concrete dashboard change:** Display `fallback` as `none (armed: HOLD)` or `—` while `NORMAL`/`DEGRADED`, and highlight `HOLD`/`LAND`/`RTL`/`DISARM` only when `state` is `FAILSAFE` or `RECOVERY_LOCKOUT` (or `gate.action` is actively overriding). Stop mutating `sim.fallback_action` on transient decisions; pass the fallback action explicitly only when `cmd is None`.
- **Effort:** S | **Impact:** high

### R2-5 — Computed `metrics`, `loop_ms`, `estimator_health`, and `flight_mode` are never displayed
- **Finding:** Data computed but never displayed (plus potential honesty trap). `FlightLoop.snapshot()` sorts 250 `_loop_us` samples 10 times/sec to compute `loop_ms`, `p50_us`, `p95_us`, `p99_us`, `max_us`, `misses`, and `rejects`, plus `health.estimator_health` and `health.flight_mode`—none of which appear anywhere in `index.html` or `app.js` (even though `docs/DASHBOARD_DESIGN.md:47-49` specifies a `METRICS` panel). Note that `_loop_us` currently measures the host Python `FlightLoop` sleep period (~20,000 µs), not QNX loop latency.
- **Evidence:** `host/dashboard/flight_loop.py:301-306`, `host/dashboard/flight_loop.py:694-695`, `host/dashboard/flight_loop.py:802`, `host/dashboard/flight_loop.py:826-850`, `host/dashboard/index.html:1-166`.
- **Concrete dashboard change:** Add the `METRICS` block (`rejects`, `misses`, and target-reported `p50`/`p95`/`p99`/`max` µs when present in `STATUS`, `—` otherwise) and show `estimator_health` / `flight_mode` in the health/map header; stop sorting `_loop_us` on every snapshot if host loop jitter is not shown.
- **Effort:** M | **Impact:** med

### R2-6 — Unbounded `QnxBridge` lists, duplicate `send_fault`, and `None` crash in fault helpers
- **Finding:** Correctness & memory/CPU bug. (1) `QnxBridge.decisions` and `QnxBridge.statuses` grow without bound (~100 decisions/sec), and `FlightLoop._evaluate_faults()` copies the entire `decisions` list at 50 Hz while any fault is active. (2) `QnxBridge.send_fault` is defined twice identically (lines 159 and 196). (3) `inject_bad_version()` and `inject_bad_crc()` raise `TypeError` if `last_proposal_frame` is `None`. (4) `_rejects` only counts `ACT_HOLD`/`ACT_CLAMP` (missing `LAND`/`RTL`/`DISARM`) and double-counts 2x per tick during `FAILSAFE`.
- **Evidence:** `host/bridge/qnx_bridge.py:36-37`, `host/bridge/qnx_bridge.py:159-218`, `host/bridge/qnx_bridge.py:322-337`, `host/dashboard/flight_loop.py:500-511`.
- **Concrete dashboard change:** Remove the duplicate `send_fault`, guard `frame is None` in `inject_bad_version`/`inject_bad_crc`, and bound or ring-buffer `decisions`/`statuses` (or slice only from `ctx["d_start"]` under `bridge._cv` instead of copying the full list at 50 Hz).
- **Effort:** S | **Impact:** med

### R2-7 — Unconditional 10 Hz full-snapshot SSE, canvas reflows, and `innerHTML` thrashing
- **Finding:** Performance & UX bug. `_serve_sse()` serializes the full snapshot (including up to 400 `path` points) every 100 ms per client even when idle. In `app.js`, `render()` runs `canvas.getBoundingClientRect()` (forcing layout reflow), redraws all 400 path segments, and replaces `innerHTML` on `timelineBar`, `procsGrid`, and `eventLog` 10 times/sec—resetting event-log scroll/selection and risking HTML injection if `STATUS` or events contain `<`/`&`.
- **Evidence:** `host/dashboard/server.py:122-127`, `host/dashboard/app.js:212-322`, `host/dashboard/app.js:335-404`, `host/dashboard/app.js:599-606`.
- **Concrete dashboard change:** Cache `ResizeObserver` dimensions for `#map-canvas`, only redraw canvas/timeline/processes/events when their state or sequence changes, escape interpolated text with `textContent`, and optionally send `path` deltas or throttle idle SSE updates.
- **Effort:** M | **Impact:** med

### R2-8 — Raw enum codes and misleading `link` / `next state` labels
- **Finding:** Confusing displayed text. (1) `state-reason`, `ga-dec`, and `event-log` show raw C enum names (`WORKER_CRASH`, `TELEM_STALE`, `NONFINITE`, `CLAMP · SPEED`, `NORMAL->FAILSAFE TELEM_STALE`). (2) `top-link` displays `link_ms` (time since last RX from target, not RTT) next to `link ●`. (3) `next state` displays `DEGRADED` during `FAILSAFE` and `FAILSAFE` during `RECOVERY_LOCKOUT` without explaining that it is the recovery step, and `RECOVERY CONDITIONS` stays visible and green (`met · 1000 / 1000 ms`) while `NORMAL`.
- **Evidence:** `host/dashboard/app.js:422-423`, `host/dashboard/app.js:433-441`, `host/dashboard/app.js:476-494`, `host/dashboard/app.js:525-526`, `host/dashboard/app.js:603`, `host/dashboard/flight_loop.py:688-692`, `host/dashboard/flight_loop.py:769-777`.
- **Concrete dashboard change:** Map `reason` codes to plain-English phrases (`telemetry stale`, `worker crashed`, `speed clamped`, `NaN/Inf rejected`), label `top-link` as `rx age` (or measure RTT), label `next state` as `recovery step` (`—` in `NORMAL`, `reset → FAILSAFE` in `RECOVERY_LOCKOUT`), and collapse/dim `RECOVERY CONDITIONS` when `NORMAL`.
- **Effort:** S | **Impact:** high

### R2-9 — Wasted `QNX PROCESSES` space and vertical overflow on 1440×900
- **Finding:** Wasted screen space & layout overflow. `QNX PROCESSES` occupies a prominent 4-row grid permanently showing `awaiting QNX target` and `—` whenever `STATUS` lacks `processes=[...]` (including all `FakeTarget` runs). Meanwhile, 10 fault rows (`44px` each) + `panel-state` + `topbar` exceed the 900px height of the 1440×900 single-viewport target (`docs/DASHBOARD_DESIGN.md:30`), forcing vertical scroll.
- **Evidence:** `host/dashboard/index.html:144-157`, `host/dashboard/style.css:437`, `host/dashboard/style.css:500`, `host/dashboard/style.css:534`, `host/dev/fake_target.py:594-601`.
- **Concrete dashboard change:** Compact fault rows (`34px`–`36px` height, keeping `44px` hit target only on touch/mobile media query) and map/event heights so the full dashboard fits within `1440×900` without vertical scroll; collapse `QNX PROCESSES` to a single-line summary when `processes` is `null` and use the freed space for `METRICS`.
- **Effort:** M | **Impact:** med

### R2-10 — Accessibility gaps in tables, canvas, gauges, live errors, and focus management
- **Finding:** Accessibility gaps. (1) `gate-table` and `fault-list` use `<div>`/`<span>` CSS grids without `<table>`/`<th>` or ARIA grid roles, so screen readers cannot associate cells with column headers. (2) `#map-canvas` has no `role="img"` or `aria-label`. (3) Gauge/hold bars lack `role="progressbar"` and `aria-valuenow`/`aria-valuemax`. (4) `.fault-err` has no `role="alert"` / `aria-live`, and `ui.btn.disabled = anyActive` drops keyboard focus when a user triggers a fault via keyboard. (5) Fault buttons lack `aria-keyshortcuts`.
- **Evidence:** `host/dashboard/index.html:55`, `host/dashboard/index.html:69-90`, `host/dashboard/index.html:97-113`, `host/dashboard/index.html:123-131`, `host/dashboard/index.html:141`, `host/dashboard/app.js:143-163`, `host/dashboard/app.js:544`.
- **Concrete dashboard change:** Add `role="img"` + dynamic `aria-label` on `#map-canvas`, `role="progressbar"` + `aria-valuenow` on `.gauge-track`/`.hold-track`, `role="alert"` on `.fault-err`, `aria-keyshortcuts` on fault buttons, semantic table/ARIA grid roles on `gate-table`/`fault-list`, and `aria-disabled="true"` (preventing click in JS) instead of `disabled` so focus is preserved.
- **Effort:** M | **Impact:** low

---

## Top-10 Ranked List (by judge & operator impact)

1. **R2-1** (`high` / `M`) — Fix `F08` (`packet_duplicate`) and `F10` (`packet_delay`) always failing with timeout.
2. **R2-2** (`high` / `M`) — Stop faking target `telem_age_ms` / `hb_age_ms` / `hold_ms` from host TX timestamps.
3. **R2-4** (`high` / `S`) — Fix `fallback: HOLD` shown while `NORMAL` and `sim.apply_fallback()` sticking.
4. **R2-3** (`high` / `M`) — Fix `source` chip (`unknown-target` shown as green QNX) and host-proposal assumption for real QNX target.
5. **R2-8** (`high` / `S`) — Humanize raw enum codes (`WORKER_CRASH`, `TELEM_STALE`, `NONFINITE`), clarify `rx age` and `recovery step`.
6. **R2-5** (`med` / `M`) — Surface computed `METRICS` (`rejects`, `misses`, target-reported latencies) and `estimator_health` / `flight_mode`.
7. **R2-9** (`med` / `M`) — Fit layout into `1440×900` without vertical scroll; collapse empty `QNX PROCESSES` table.
8. **R2-7** (`med` / `M`) — Eliminate 10 Hz canvas reflow, `innerHTML` thrashing, and unescaped HTML interpolation.
9. **R2-6** (`med` / `S`) — Bound `QnxBridge.decisions`/`statuses`, remove duplicate `send_fault`, guard `None` in fault helpers.
10. **R2-10** (`low` / `M`) — Add ARIA table/progressbar/alert/canvas roles, `aria-keyshortcuts`, and focus-preserving `aria-disabled`.
