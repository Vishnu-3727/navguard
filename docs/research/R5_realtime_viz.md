# R5: Visualizing Real-Time Determinism on the NavGuard Dashboard

NavGuard's core hackathon claim is that its QNX 8.0 `safety_rm` loop runs deterministically every **10 ms (10,000 µs)** under `SCHED_FIFO` even under CPU load and fault injection ([2026-12-08-navguard-design.md](../superpowers/specs/2026-12-08-navguard-design.md#L14-L20)). Real-time teams prove determinism not with averages, but with tail percentiles, log-scale histograms, deadline-miss counters, and idle-vs-stress comparisons.

---

### R5-1: Measure QNX `SCHED_FIFO` 10 ms loop timing from `STATUS`, not host Python
- **Finding:** `FlightLoop` currently populates `metrics` (`p50_us`, `p95_us`, `p99_us`, `max_us`, `misses`) from its own 50 Hz host Python loop (`tick_start - prev_start`) and checks misses against `1.5 * 20 ms`, while `index.html` / `app.js` do not render `metrics` at all. Real-time benchmarks (`cyclictest`, ROS 2 `performance_test`, QNX `ClockCycles()`) measure the actual RT thread's wakeup/execution jitter on target.
- **Evidence:** [flight_loop.py:138,301-306,842-850](../../host/dashboard/flight_loop.py#L301-L306); [index.html:144-157](../../host/dashboard/index.html#L144-L157); QNX `ClockCycles()`/`SCHED_FIFO` pattern ([qnx.com](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQE2twE8RgoZVu1_njbq9hsi05SctyFOV6URLb3qThhZMB24wyLgu5XijyATXOhtjvZsIuaaR8kV15HjoGcTZRsNBGpE9rSYBMyVims-3j9m0tlMrxDJjhpCe5yluXeGMKLBOLzGDmyLoKSLg0HgENN4MYjfwq7uDuutMCANYBcQuT0hPFA6e0tmA9_ANJ-WvJp1Yxk=)).
- **Concrete dashboard change:** Extend `STATUS` self-report with target-measured `loop_p50_us`, `loop_p95_us`, `loop_p99_us`, `loop_max_us`, `loop_misses`, `loop_period_us=10000`, `loop_samples`. Parse them in `flight_loop.py` into `snap.target_metrics` and restore the `METRICS` block from [DASHBOARD_DESIGN.md:47-49](../DASHBOARD_DESIGN.md#L47-L49) in `index.html` / `app.js`.
- **Effort:** M | **Impact:** high

### R5-2: Show `—` and explicit stand-in state when target timing is absent
- **Finding:** Presenting host simulation numbers as QNX determinism violates NavGuard's anti-goals ([2026-12-08-navguard-design.md:31-33](../superpowers/specs/2026-12-08-navguard-design.md#L31-L33)). `fake_target.py` emits `DEV STAND-IN (not QNX)` without loop timing fields, and [DASHBOARD_DESIGN.md:59-60](../DASHBOARD_DESIGN.md#L59-L60) requires `—` for missing data.
- **Evidence:** [fake_target.py:594-608](../../host/dev/fake_target.py#L594-L608); [app.js:408-418](../../host/dashboard/app.js#L408-L418); [DASHBOARD_DESIGN.md:59-60](../DASHBOARD_DESIGN.md#L59-L60).
- **Concrete dashboard change:** When `snap.source` includes `stand-in` or `snap.target_metrics` is null, render `p50 / p95 / p99 / max` and `misses` as `—`, replace the histogram canvas with a muted `DEV STAND-IN · QNX loop timing unavailable` hairline placeholder, and never substitute `self._loop_us`.
- **Effort:** S | **Impact:** high

### R5-3: Plot a `cyclictest`/OSADL-style log-scale Y histogram of loop jitter
- **Finding:** `cyclictest` and PREEMPT_RT QA farms (OSADL) plot latency (µs) on X and sample counts on a **logarithmic Y-axis** (`set yrange [0.8:*]`, `histeps`), because rare tail spikes become invisible on a linear Y-axis. A sharp drop-off near low µs proves RT determinism; a fat tail reveals non-RT preemption.
- **Evidence:** OSADL `cyclictest` histogram plotting ([osadl.org](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQEsjPWlXm5s1P5UqVCZCsBH-MWom61UoacNQAp2gkPjmHWOSCsri9-jwlfoFn3NGkgkA9BUsBZGh1jNKqtRPQwRtw1F58-FlEtpxAeuc_E5lk_OJNp-b3A59UY9wxyCEEaCFp11sLWFGoe2HNE2fA==)); PREEMPT_RT vs standard kernel curves ([techveda.live](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQF2wBipyXz37V7weIm6e5u9OxNbYnyneMJmCDLK2903vh_eRYgEQYRKr_SpTiYndZxw_kBFXImUVEgQ58TpdMCh_LFpT_O4xPgQ20jqBaOvejY12bNl5F1yl3SR3xrK3vvx9gODVwQh0o2ye8bPi2lzinE1VM8Ws7ra6IjLjeK6MQ==)).
- **Concrete dashboard change:** Add a compact `<canvas>` (`~110px` tall) under `METRICS` drawing stair-step µs jitter bins (`|actual - 10,000 µs|` or execution duration) on a log10 Y-axis (`0.8` floor) with a vertical dashed `10 000 µs` deadline marker on the right.
- **Effort:** M | **Impact:** high

### R5-4: Add a `CPU STRESS: OFF vs ON` comparison to prove isolation on video
- **Finding:** PREEMPT_RT and QNX benchmarks prove scheduler isolation by overlaying **idle/baseline** vs **`stress-ng` / low-priority CPU hog** latency histograms and comparing `p99` / `max`. On video, judges need to see CPU stress turn on while `safety_rm` (`SCHED_FIFO`) holds its tight distribution.
- **Evidence:** Idle vs `stress-ng` comparison ([thegoodpenguin.co.uk](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHq9mrvRrn2IGYVs0_9QVT2uZz1Onl8cSoVzxpF1IuyPEEAwxthvHeLF9ViNvG-lQQnaBOD2WtgsVLjknoSId7_1YU9oajVqITrBlH2fLPk9ew_BY_gmqlv-cYfuc1Rdiij0soAZqfl-dI6xkreyfiC_ByzB2QOwTHLpamkJtuWU5YY90F4URysFJcySVeqLzj7pchsUbBcBj7OxxlGq280jnKOJVxrVQ==)); [2026-12-08-navguard-design.md:20](../superpowers/specs/2026-12-08-navguard-design.md#L20).
- **Concrete dashboard change:** Accept `stress=0|1` and `stress_cpu_pct` in `STATUS`. Add a `PIN BASELINE` button in `METRICS` that snapshots the current idle histogram + `p50/p99/max` as a muted ghost outline (`--color-muted`), and when `stress=1`, show a `CPU STRESS ON` badge, overlay the live stressed histogram in `--state-normal` (or `--state-failsafe` if misses > 0), and print `Δp99` and `Δmax`.
- **Effort:** M | **Impact:** high

### R5-5: Make the deadline-miss counter a first-class invariant indicator
- **Finding:** In ROS 2 real-time benchmarks and hard/firm RT control loops, even a single **deadline miss** (iteration exceeding the 10 ms period) is a primary pass/fail signal. Currently `self._misses` in `flight_loop.py:847` is unrendered and tracks the host loop.
- **Evidence:** ROS 2 deadline miss definition ([ros2.org](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQE-U29xoWAnCYQ_bOyeyE2j-uQGlvBVhGFPrJcwhQ7M9WBhBsFhdqzvL41zfyqHNcGXCbU66nSc8ywj82US3cxUE4hF1reSPblkiuxHZV3Z7MMdKwRoukoAmPDhhv7nEFSy1GF5uYDMMQlr98_u)); [flight_loop.py:847](../../host/dashboard/flight_loop.py#L847).
- **Concrete dashboard change:** Display `misses` from `STATUS` (`loop_misses`) in `METRICS` alongside `period 10 000 µs`: `0` styled in `--state-normal`, `≥1` styled in `--state-failsafe` with `DEADLINE MISS` tag.
- **Effort:** S | **Impact:** high

### R5-6: Transmit mergeable HDR-style logarithmic buckets in `STATUS`
- **Finding:** HdrHistogram best practice forbids averaging percentiles across time windows; instead, underlying histogram buckets are **mergeable** so rolling `10 s`, `60 s`, or stress-window `p50`/`p99`/`max` remain mathematically exact without sending raw per-tick samples over UDP.
- **Evidence:** HdrHistogram mergeable buckets & percentile accuracy ([daily.dev](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHsELVVCaBCdVDZ-mKoNcTLabULP19Rzob-hP0UFokXCTPHLzncD8F1ulLQq36gytCDUslbp8PwXjSp3GOBDAzWEmEvy8Kqk55xWc5sCVOin5wCI0cmEiRNp-Fgpnl-1WfMpB2JmHQ4_EYwyPLxt9MortA9hWI-bsTJwbey97VgTU3iqgd9VT9H8pI72upG6Q==)); [github.io](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFDYbpEHUE9FGB3nzVs3D1qVwdwMNdfJr1fOmxg8HS1r02d9hA7Unni-C4DE295fdJOvgB2WhpwYfhbzI9c_unAuk1PRLr9CwNn017RNo_u0ZjnjanrxLQMX7dpz2wCPVr8rY4Em8R4R3pX3X4lAHAL).
- **Concrete dashboard change:** Have the QNX target emit compact log-bucketed counts (e.g. `loop_hist=[...]` across 24–32 exponential µs edges from `10 µs` to `20 000 µs`) in `STATUS` every 250–500 ms; `flight_loop.py` merges bucket deltas over the active window to compute exact window percentiles and feed the histogram canvas.
- **Effort:** M | **Impact:** med

### R5-7: Show `SCHED_FIFO` priority vs stress-hog CPU share in `QNX PROCESSES`
- **Finding:** QNX Momentics System Profiler's **CPU Usage** pane correlates per-thread CPU consumption over time so engineers see which threads consume cycles during spikes. `QNX PROCESSES` ([index.html:148-157](../../host/dashboard/index.html#L148-L157)) already lists `process / pid / prio / loop p99`, but omits CPU % and any low-priority `cpu_hog` row.
- **Evidence:** QNX System Profiler CPU Usage pane ([qnx.com](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQGyba7jE-NYV17_z1ubDhtS2VmsGNLF2EiOecgM29BeHHnE1pmeI0rtgLLBXxjpNEVBXEtb_y-7ifliuiPUDsECTlup-eEKuYW9eV3s-T9_YpmrughZN8BdCayietfDlcggnwR5dGfM8_Ki_S3vPhUMDIYIKLzGNh9d77G2UibeXT8hnbihXziapbNqbmNZ6JrM7IpyLrA=)); [app.js:378-404](../../host/dashboard/app.js#L378-L404).
- **Concrete dashboard change:** Add a `cpu` column to `procs-grid` (e.g., `94%` for a `RR 10` `cpu_hog` process vs `2%` for `FIFO 60` `safety_rm`), proving visually that the hog saturates spare CPU without starving `safety_rm`.
- **Effort:** S | **Impact:** med

### R5-8: Pair `p99` and `max` sparkline with the 10 s State Timeline
- **Finding:** HdrHistogram `HistogramLogAnalyzer` and ROS 2 dashboards plot `p50`, `p99`, and `max` as **time-series lines** so operators spot whether a fault injection or stress toggle shifts the tail. A flat `p99` line during `FAILSAFE` transitions proves deterministic timing under fault load.
- **Evidence:** HdrHistogram time-series charts ([github.com](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQHna7KendF2TmFNTqkLq9ygHB2wuijVSbzXec4bEk_6u0fEHaZ5bp4KLopbU7NGA9DJ5wmAdSHDqd8kjTwwyut47l6l1JiTwPaH55RIhfFJZtCNOD03C4TR9WwtQ18X1bBKg7XHX4ilusCd)); [index.html:60-65](../../host/dashboard/index.html#L60-L65).
- **Concrete dashboard change:** Render a `28px`-high 10 s synchronized sparkline (`p99` solid `--state-normal`, `max` thin `--color-muted`) directly under `timeline-bar` so judges see loop latency stay flat across state transitions.
- **Effort:** M | **Impact:** med

### R5-9: Separate `p50`, `p99`, and `max` semantics with explicit 10 ms budget context
- **Finding:** `p50` shows typical cost, `p99` is the stable SLO tail, and `max` is a volatile single-sample ceiling; without a reference budget (`10 000 µs`), raw `µs` numbers lack scale for hackathon judges.
- **Evidence:** HdrHistogram `p99` vs `max` interpretation ([qaskills.sh](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQG2nfGf1sojTXq_SUAf1eJT15K4SvIUrHvhRy5C-YDFv2pquRCzBx2GHze5KyWm0Q3IIij1nu60YGGx8FmwSpnJPczB_ZyT57dhsQkMxx0DANzYfJZQGWRevgosvPvmyJePO0vy4ImR5ZDvuEjYD9SoluD2wCPBEZg=)); [DASHBOARD_DESIGN.md:47-49](../DASHBOARD_DESIGN.md#L47-L49).
- **Concrete dashboard change:** In `METRICS`, label the header `LOOP TIMING · 10 000 µs budget (SCHED_FIFO)`, render `p50 / p95 / p99 / max` in `tabular-nums` mono, and colour only `p99`/`max` if they approach the budget (e.g. `> 5000 µs` `--state-degraded`, `> 10000 µs` `--state-failsafe`).
- **Effort:** S | **Impact:** med

### R5-10: Reference `tracelogger` (`.kev`) & Momentics "Why Running?" for offline proof
- **Finding:** Live UDP telemetry cannot show microsecond-level kernel Ready→Running preemption chains; QNX teams capture `.kev` traces with `tracelogger` and inspect **Timeline** and **Why Running?** in Momentics System Profiler.
- **Evidence:** QNX `tracelogger` & "Why Running?" ([qnx.com](https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQF5gEHl1NhXOrAgINBREDY9QwQRtn76sb9WQCKRpE2M-gCO-108Xf6GM8RpP5KIROzy-oNk_P4J_wYsHcMsHnr5LM-UxhIhabIhQJ1edaXNTGRPTqA0oco0SeoyosxSQawr0yWVgn7wffFYShwI0ujeIvaT5knYDyiED7nYpSGUD0KZkLkirz17UPJd6r7PoXerhE_n18o=)).
- **Concrete dashboard change:** Keep Momentics views out of the live UI; add a subtle `kev_active=0|1` indicator in `QNX PROCESSES` header when `tracelogger` is recording on target, linking offline `.kev` screenshots in `RESULTS.md` / `QNX_EVIDENCE_MAP.md`.
- **Effort:** S | **Impact:** low

---

## Top-10 Ranked Recommendations

1. **R5-1** — Report real QNX `SCHED_FIFO` 10 ms loop metrics (`p50/p95/p99/max`, `misses`) via `STATUS` instead of host Python `FlightLoop` timing. *(M, high)*
2. **R5-2** — Enforce `—` and `DEV STAND-IN · QNX loop timing unavailable` whenever `source` is stand-in or target metrics are absent. *(S, high)*
3. **R5-4** — Add `PIN BASELINE` + live `CPU STRESS ON` overlay (`Δp99`, `Δmax`) to prove `SCHED_FIFO` isolation in the 3-minute video. *(M, high)*
4. **R5-3** — Render an OSADL/`cyclictest`-style log-scale Y-axis jitter histogram with a `10 000 µs` deadline line. *(M, high)*
5. **R5-5** — Elevate `misses` to a semantic pass/fail counter (`0` green, `≥1` red `DEADLINE MISS`). *(S, high)*
6. **R5-7** — Add per-process `cpu %` to `QNX PROCESSES` so a `RR 10` stress hog vs `FIFO 60` `safety_rm` is immediately legible. *(S, med)*
7. **R5-6** — Emit compact mergeable log-µs histogram buckets in `STATUS` for exact window aggregation. *(M, med)*
8. **R5-9** — Add `10 000 µs budget (SCHED_FIFO)` context and threshold colouring to `p99`/`max`. *(S, med)*
9. **R5-8** — Sync a `p99`/`max` sparkline beneath the 10 s State Timeline. *(M, med)*
10. **R5-10** — Show an optional `tracelogger` active indicator and keep `.kev` / "Why Running?" analysis in offline docs. *(S, low)*
