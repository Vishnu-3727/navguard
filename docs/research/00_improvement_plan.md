# Dashboard improvement plan (from R1–R6)

Date: 2026-12-08. Sources: `R1_prior_art.md`, `R2_code_audit.md`, `R3_judging_fit.md`,
`R4_reference_dashboards.md`, `R5_realtime_viz.md`, `R6_alarm_ux.md`.

Manager spot-checks (confirmed in code): F08/F10 have no branch in
`FlightLoop._has_detected` so they always time out (R2-1); telemetry/heartbeat age come
from host transmit times, not the target (R2-2); `send_fault` is defined twice in
`qnx_bridge.py` (R2-6); stand-in STATUS carries no frame counters or ages (R2-1, R2-2).

Source caveat: R1, R4 and R6 cite no URLs (the worker had no live web access for those);
R5 cites 11. Standards-based items from R1/R6 are treated as design guidance, not as
quoted requirements.

## Target STATUS fields (contract for the stand-in now and safety_rm in Phase B)

The dashboard shows a value only when the target reports it. Keys, space-separated `k=v`:

| Key | Meaning |
|---|---|
| `target` | `qnx-<board>` on QNX, `dev-stand-in` on the stand-in. Green QNX chip only for `qnx-*` |
| `telem_age_ms`, `hb_age_ms` | target-measured age of last telemetry / estimator heartbeat |
| `hold_ms` | target healthy-hold progress, 0..1000 |
| `rx_ok`, `dup_rej`, `old_rej`, `crc_rej` | frame counters |
| `loop_p50_us`, `loop_p95_us`, `loop_p99_us`, `loop_max_us`, `loop_miss` | safety loop timing, QNX only |
| `stress` | `0`/`1`, CPU stress hog running (QNX only) |
| `procs` | `name:pid:policy:prio:cpu%` items joined by `,` (QNX only) |

The stand-in reports the first four rows and never the loop, stress or procs keys.

## Batch 1: correctness and honesty
- F08/F10 detected from `dup_rej` / `old_rej` deltas; response = frame rejected, state unchanged (R2-1).
- Ages and hold from STATUS; `—` when absent; host transmit times never shown as target health (R2-2).
- QNX chip only for `target=qnx-*`; anything else neutral (R2-3).
- Fallback shown only in FAILSAFE/LOCKOUT; stop the sticky `apply_fallback` (R2-4).
- Bridge: bounded decision/status history with an absolute index, one `send_fault`, `None` guards, reject count covers LAND/RTL/DISARM once per decision (R2-6).
- Host loop timing removed from the snapshot (it is Python, not QNX) (R2-5, R5-2).
- Human wording for reason codes in reason line, gate and events (R2-8).
- Rendering: escape all interpolated text, ResizeObserver for the canvas, redraw only on change (R2-7).

## Batch 2: judge evidence
- REAL-TIME panel: p50/p95/p99/max µs against the 10 000 µs budget, deadline-miss counter (0 neutral, ≥1 failsafe), `—` plus "QNX loop timing unavailable on stand-in" when absent (R3-1, R5-1/2/5/9).
- CPU STRESS toggle + PIN BASELINE with Δp99/Δmax; disabled with the reason on the stand-in (R3-2, R5-4).
- RUN SUITE: runs every bench fault in order, then a pinned scorecard (fault, detect ms, respond ms, recover ms, pass/fail) (R3-4).
- LOCKOUT drill: three worker restarts inside 60 s, then operator reset (R3-5).
- Gate reframed: planner (untrusted) → QNX safety island → actuators, with a BLOCKED/CLAMPED badge (R3-6).
- Active-fault pill under the reason line with elapsed timer (R1-7, R4-3); fault ticks on the state timeline (R1-2).
- Minimum text 13 px, muted contrast raised; whole page fits 1440×900 (R3-8, R2-9).

## Batch 3: alarm and operator UX
- Dark cockpit: nominal rows, gauges and PASS neutral; colour only on breach or non-NORMAL (R6-1, R6-10).
- OPERATOR RESET neutral until RECOVERY_LOCKOUT, then the one lit action (R6-5, R1-6).
- Shape + text redundancy for every state colour (state glyph, dashed timeline for DEGRADED, hatched for FAILSAFE) (R6-4).
- Event log: severity badge, plain cause → action wording, active alerts pinned on top, kind filter (R6-7, R1-5, R4-8).
- DEV STAND-IN chip in a separate advisory token, not the DEGRADED amber (R6-9).
- Per-stream link pill: TELEM / DECISION / STATUS rate and age (R4-1).
- Fault bench legend; reached pips neutral ink, failed failsafe (R6-8).
- `?` help overlay listing keys; buttons blur after click (R4-5).

## Batch 4: evidence capture
- Run recording to `artifacts/runs/<stamp>.jsonl` and replay with scrub and speed (R4-2).
- Snapshot export: JSON + map PNG (R4-6).
- QNX processes: OK/STALE badge per row and cpu % from `procs` (R1-4, R5-7).
- 10 s sparklines on the four health gauges (R1-1).
- Pre-run readiness checklist: link up, STATUS fresh, target label, state NORMAL (R4-7).

## Not doing (and why)
- Audio alarms (R4-4): noise in the video, no second operator to alert.
- ISA-18.2 acknowledge flow (R6-3, R6-6): single-operator demo; revisit if time remains.
- Full-width stand-in banner (R3-9): conflicts with R6-9; the advisory chip stays.
- Map zoom/pan, click popovers (R4-10, R1-10): low impact.
- Latency histogram buckets in STATUS (R5-3, R5-6): needs Phase B; percentiles first.
