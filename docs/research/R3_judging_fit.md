# R3 — QNX Global Hackathon Judging Fit & Video Demo Readiness

## Judging Criteria Mapping

From `docs/research/sources/qnx_hackathon_ps.txt` and `https://qnx.devpost.com` (4 equal-weight pillars + $3,500 *Best use of QNX-specific Technologies* bonus; past QNX Global Hackathon winners are **unverified** as the inaugural 2026 deadline is Dec 15, 2026):

| Criterion | What judges look for | What the dashboard must show on screen |
|---|---|---|
| **Technological Implementation** + **QNX-specific Bonus** | Non-trivial QNX 8.0 build; QNX APIs, resmgr, priorities, pulses, restart (`qnx_hackathon_ps.txt:156-160,211,245-247`) | Live `/dev/navguard/control` status, `SCHED_FIFO` priority column, pulse loop `p50/p95/p99/max` µs & misses, `posix_spawn` PID changes, `slog2` count, CPU-stress toggle proving RTOS isolation |
| **Design** | Complete, coherent product experience, not a raw PoC (`qnx_hackathon_ps.txt:248-249`) | One-viewport dark instrument layout legible at 720p/1080p, one-click `RUN SUITE` + results summary card, unambiguous `QNX 8.0` vs `DEV STAND-IN` indicator |
| **Potential Impact** | Real problem in a QNX market; why an RTOS is required (`qnx_hackathon_ps.txt:250-252`) | Untrusted planner issuing `NaN`/extreme commands clamped/rejected in ms; `FAILSAFE` → `HOLD/LAND/RTL` on flight map; `3× crash → RECOVERY_LOCKOUT` |
| **Innovation & AI Creativity** | Creative, non-obvious use of QNX (`qnx_hackathon_ps.txt:253-254`) | Clear framing of an **untrusted AI/nav planner** isolated behind an independent **QNX 8.0 safety island** |
| **Demo Clarity (< 3 min)** | Functioning on target hardware/QEMU in `< 3:00` (`qnx_hackathon_ps.txt:147-149`) | Scripted demo bar (`STEP 1–5`), automated fault suite, zero-scroll 1080p readability |

---

## Findings

### R3-1 — Render real-time determinism metrics (`p50/p95/p99/max`, `misses`, `rejects`)
- **Finding:** `FlightLoop.snapshot()` computes `p50_us`, `p95_us`, `p99_us`, `max_us`, `misses`, `restarts`, and `rejects`, but the HTML/JS never renders them. Without live µs latency percentiles and deadline-miss counters, real-time determinism is invisible on video.
- **Evidence:** `host/dashboard/flight_loop.py:842-850` (computes `metrics`); `host/dashboard/index.html:144-160` and `host/dashboard/app.js:589-608` (omits `snap.metrics`); `docs/DASHBOARD_DESIGN.md:47-49` (specifies `METRICS p50 p95 p99 max` + `misses · restarts · rejects`).
- **Concrete dashboard change:** Restore the `METRICS` strip in `index.html` and `app.js` showing `p50`, `p95`, `p99`, `max` (in `µs`, tabular mono) and `misses`, `restarts`, `rejects` counters, highlighting `misses > 0` in `--state-failsafe`.
- **Effort:** S | **Impact:** high

### R3-2 — Add QNX CPU-stress toggle and priority-isolation proof
- **Finding:** The design spec highlights a low-priority CPU hog on QNX to prove `SCHED_FIFO` keeps safety-loop jitter flat while CPU is saturated, yet the dashboard has no stress control or CPU-load readout.
- **Evidence:** `docs/superpowers/specs/2026-12-08-navguard-design.md:20`; `host/dashboard/server.py:86-109` (only `/reset` and `/fault/<name>`); `host/dashboard/index.html:148-157`.
- **Concrete dashboard change:** Add a `CPU STRESS` toggle button (`POST /stress`) in the `QNX PROCESSES` header, a `cpu_hog` row (`SCHED_OTHER` / lower prio) with live CPU %, and a side-by-side `p99` delta badge (`baseline vs stressed`) so judges see `safety_rm` hold sub-ms jitter under 100% load.
- **Effort:** M | **Impact:** high

### R3-3 — Surface QNX-specific primitives (`/dev/navguard/control`, pulses, `posix_spawn`, `slog2`)
- **Finding:** The `QNX PROCESSES` grid only shows `process`, `pid`, `prio`, `loop p99`. Judges evaluating *Best use of QNX-specific Technologies* cannot see resource manager I/O, pulse-driven scheduling, `posix_spawn` PID transitions, or `slog2` logging on screen.
- **Evidence:** `qnx_hackathon_ps.txt:156-160,211`; `host/dashboard/index.html:148-157`; `host/dashboard/app.js:378-404`.
- **Concrete dashboard change:** Extend the `QNX PROCESSES` panel with a compact 1-line QNX primitive bar: `/dev/navguard/control` (msg/s), `10 ms pulse` (count / misses), `slog2` (last event code), and flash a `PID X → Y (posix_spawn)` badge on the `estimator` row whenever `restarts` increments.
- **Effort:** M | **Impact:** high

### R3-4 — Add one-click `RUN SUITE` and Results Summary panel for the 3-minute video
- **Finding:** Faults can only be triggered one at a time via individual clicks/keys, and there is no aggregate pass/fail summary. In a `< 3:00` video, manually triggering 10+ faults and explaining each exceeds the time budget.
- **Evidence:** `qnx_hackathon_ps.txt:147-149`; `host/dashboard/app.js:133-167,200-210`; `docs/superpowers/specs/2026-12-08-navguard-design.md:16` (automated fault runner + JSON results).
- **Concrete dashboard change:** Add a `RUN SUITE` button (`POST /suite/run`) in the `FAULT BENCH` header that steps through the demo fault set sequentially, plus a compact `SUITE SUMMARY` bar (`PASS X/Y`, max detect ms, max respond ms, total rejects) that stays pinned once complete.
- **Effort:** M | **Impact:** high

### R3-5 — Add a `3× Crash → RECOVERY_LOCKOUT` demo trigger
- **Finding:** Bounded restart (`restarts / 60 s` max 3) escalating to `RECOVERY_LOCKOUT` until `OPERATOR RESET` is a core safety claim, but `FAULT_ORDER` only has a single `estimator_crash` (`F04`), requiring 3 manual timed clicks.
- **Evidence:** `docs/superpowers/specs/2026-12-08-navguard-design.md:9,14`; `host/dashboard/index.html:44-46`; `host/dashboard/app.js:6-30`.
- **Concrete dashboard change:** Add a `LOCKOUT (3× F04)` quick-action button next to `OPERATOR RESET` (or in `FAULT BENCH`) that injects 3 rapid crashes so judges watch `restarts: 1 → 2 → 3 of 3` → `RECOVERY_LOCKOUT` (magenta) → `OPERATOR RESET` → `NORMAL` in ~8 seconds.
- **Effort:** S | **Impact:** high

### R3-6 — Frame Command Gate as "Untrusted AI/Planner → QNX Safety Island"
- **Finding:** `COMMAND GATE` labels proposed commands `from estimator`, which reads like a routine internal module rather than an untrusted AI/navigation planner being policed by an independent QNX safety island.
- **Evidence:** `qnx_hackathon_ps.txt:253-254` (Innovation & AI Creativity); `host/dashboard/index.html:67-89` (`from estimator` at line 82).
- **Concrete dashboard change:** Rename the gate subtitle to `untrusted planner → QNX safety island → vehicle`, highlight rejected/clamped cells (`NaN`, `vx 99.0 → 0.0`) with a brief `BLOCKED` badge, and show a running `rejected cmds` count right in the gate header.
- **Effort:** S | **Impact:** med

### R3-7 — Expose all 15 spec faults (`F01–F15`) or clear suite coverage
- **Finding:** The design spec commits to all 15 faults `F01–F15`, whereas `FAULT_SPECS` only exposes 10 (`F01–F05, F07, F08, F10, F11, F14`). Omitting 5 faults risks judges noticing a gap between README/spec claims and the live UI.
- **Evidence:** `docs/superpowers/specs/2026-12-08-navguard-design.md:13,16`; `host/dashboard/flight_loop.py:36-47`; `host/dashboard/app.js:6-30`.
- **Concrete dashboard change:** Add the remaining 5 faults (`F06`, `F09`, `F12`, `F13`, `F15`) to `FAULT_SPECS` and `FAULT_ORDER` (keeping `1–0` hotkeys on the primary 10 and compact two-column or scrollable bench rows for all 15).
- **Effort:** M | **Impact:** med

### R3-8 — Improve 1080p/720p video legibility (font floor and contrast)
- **Finding:** Key telemetry (`section-label`, `topbar-meta`, `fault-stage`, `procs-grid`, `event-log`) uses `12px` text inside a `1440px` 12-column grid. On YouTube at 720p or embedded Devpost playback, 12 px muted text blurs.
- **Evidence:** `qnx_hackathon_ps.txt:147-149`; `host/dashboard/style.css:42,132,180,195`.
- **Concrete dashboard change:** Add a `VIDEO MODE` toggle (or raise minimum body/table mono size to `13px–14px`, bump `--color-muted` lightness from `68%` to `74%`, and cap `event-log` to the 8 newest high-signal state/fault events).
- **Effort:** S | **Impact:** high

### R3-9 — Make QNX 8.0 target proof unmistakable and restore `DEV STAND-IN` banner
- **Finding:** `app.js` renders `sourceChip` as a small topbar chip for both QNX and stand-in, rather than the full-width `DEV STAND-IN (not QNX)` banner specified in `DASHBOARD_DESIGN.md`. Also, target board/arch (`Pi 5` / `QEMU x86_64`) isn't explicitly separated from IP.
- **Evidence:** `qnx_hackathon_ps.txt:144,147-148`; `docs/superpowers/specs/2026-12-08-navguard-design.md:31`; `docs/DASHBOARD_DESIGN.md:59`; `host/dashboard/app.js:408-419`.
- **Concrete dashboard change:** Restore a full-width warning strip when `isStandIn` is true; when running on QNX, display a crisp green `QNX 8.0 · aarch64 Pi 5` (or `x86_64 QEMU`) badge with `/dev/navguard/control` status in the topbar.
- **Effort:** S | **Impact:** med

### R3-10 — Add a Demo Step Cue strip for scripted recording
- **Finding:** Without on-screen chapter/step cues, viewers of a fast-paced 3-minute demo can miss which judging claim is currently being proven.
- **Evidence:** `qnx_hackathon_ps.txt:147-149,248-249`.
- **Concrete dashboard change:** Add an optional collapsible `DEMO SCRIPT` strip under the topbar (`1 Nominal` → `2 Bad AI Cmd` → `3 Link/Telem Loss` → `4 Crash & Lockout` → `5 CPU Stress`) that advances automatically during `RUN SUITE` or via `N` key.
- **Effort:** S | **Impact:** med

---

## Proposed Video-Friendly Layout (1440×900 / 1080p)

```text
┌ navguard [QNX 8.0 · Pi 5 aarch64] ── /dev/navguard/control ● ── link ● 12 ms ── [CPU STRESS] [OPERATOR RESET] ┐
├─────────────────────────────────────────────────┬───────────────────────────────────────────────────────────────┤
│ SAFETY STATE                                    │ STATE TIMELINE (last 10 s)                                    │
│ NORMAL / FAILSAFE / RECOVERY_LOCKOUT            │ ████████████▓▓▓▓▓██████                                       │
│ fallback: HOLD   next: —   restarts: 0 of 3     │ COMMAND GATE (untrusted planner → QNX safety island)          │
│ RECOVERY CONDITIONS (telem / worker / hb / hold)│ proposed vs accepted · action CLAMP/HOLD · rejects: 14        │
├─────────────────────────────────────────────────┼───────────────────────────────────────────────────────────────┤
│ FAULT BENCH [RUN SUITE] [3× LOCKOUT]            │ FLIGHT PATH (canvas) + HEALTH GAUGES                          │
│ F01..F15   req  inj  det  resp  rec             │                                                               │
│ SUITE SUMMARY: PASS 15/15 · max det 18 ms       │ QNX PROCESSES & DETERMINISM                                   │
│                                                 │ safety_rm  pid  FIFO 60  p50/p95/p99/max µs  misses: 0        │
│                                                 │ estimator  pid (restarted!)  slog2: 4  pulses: 10 ms          │
│                                                 │ cpu_hog    pid  OTHER 10  99% CPU (when stress ON)            │
│                                                 │ EVENTS (top 8 state/fault transitions)                        │
└─────────────────────────────────────────────────┴───────────────────────────────────────────────────────────────┘
```

---

## Scripted 3-Minute Demo Sequence

| Time | Action (Operator / Dashboard) | What Judges See on Screen | Criterion Evidenced |
|---|---|---|---|
| **0:00–0:25** | Open dashboard on real QNX 8.0 target (`Pi 5` / `QEMU`) | `QNX 8.0` green badge, `NORMAL`, drone flying square mission, `p99` µs & `0 misses` | Technological Implementation, Clarity |
| **0:25–0:55** | Trigger `F05 invalid cmd` + `F07 extreme cmd` | `COMMAND GATE` catches `NaN` / overspeed, outputs `CLAMP` / `HOLD`, `rejects` increments | Innovation (AI safety cage), Impact |
| **0:55–1:25** | Trigger `F02 telem loss` (`0.85 s`), watch auto-recovery | `NORMAL → FAILSAFE (HOLD)` → recovery checklist ticks green → `1000 ms` hold → `NORMAL` | Safety, Design |
| **1:25–1:55** | Click `3× LOCKOUT` (`F04` ×3), then `OPERATOR RESET` | `estimator` PID changes (`posix_spawn`), `3 of 3` → `RECOVERY_LOCKOUT` (magenta) → manual reset | QNX `posix_spawn`, Bounded Safety |
| **1:55–2:25** | Toggle `CPU STRESS` ON while running `F01`/`F10` | `cpu_hog` saturates CPU, `safety_rm` `FIFO` `p99` stays flat, `misses: 0` | Real-Time Determinism (RTOS proof) |
| **2:25–2:50** | Click `RUN SUITE` (or show completed `SUITE SUMMARY`) | `PASS 15/15`, max detection/response latency in ms, closing `QNX 8.0` target terminal/board shot | Completeness, Verification |

---

## Top-10 Ranked Improvements

1. **R3-1** — Render `p50/p95/p99/max` µs, `misses`, and `rejects` from `snap.metrics` (Impact: high, Effort: S)
2. **R3-2** — Add `CPU STRESS` toggle + `cpu_hog` row proving `SCHED_FIFO` jitter isolation (Impact: high, Effort: M)
3. **R3-4** — Add one-click `RUN SUITE` + pinned `SUITE SUMMARY` pass/fail scorecard (Impact: high, Effort: M)
4. **R3-3** — Surface `/dev/navguard/control`, `10 ms` pulse stats, `slog2`, and `posix_spawn` PID delta (Impact: high, Effort: M)
5. **R3-5** — Add `3× LOCKOUT` quick-trigger for bounded restart → `RECOVERY_LOCKOUT` → reset (Impact: high, Effort: S)
6. **R3-8** — Bump minimum text to `13–14px` and muted contrast for 720p/1080p YouTube clarity (Impact: high, Effort: S)
7. **R3-6** — Reframe Command Gate as `untrusted planner → QNX safety island` + `BLOCKED` badge (Impact: med, Effort: S)
8. **R3-9** — Restore full-width `DEV STAND-IN` banner and crisp `QNX 8.0 · arch/board` topbar badge (Impact: med, Effort: S)
9. **R3-7** — Expose all 15 spec faults (`F01–F15`) in `FAULT_SPECS` / `FAULT_ORDER` (Impact: med, Effort: M)
10. **R3-10** — Add collapsible `DEMO SCRIPT` step-cue bar synced to `RUN SUITE` (Impact: med, Effort: S)
