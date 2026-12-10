# QNX Hackathon Judge Review (`A6`)

Strict judge assessment of NavGuard based on [README.md](../../README.md), [docs/DEVPOST_SUBMISSION.md](../DEVPOST_SUBMISSION.md), [docs/RESULTS.md](../RESULTS.md), [docs/ACCEPTANCE.md](../ACCEPTANCE.md), [docs/QNX_EVIDENCE_MAP.md](../QNX_EVIDENCE_MAP.md), [docs/CODELAB.md](../CODELAB.md), [docs/RELATED_WORK.md](../RELATED_WORK.md), and the directly cited specification and target-test artifacts.

---

## Scorecard (1–10)

| Criterion | Score | Judge Reason |
|---|---:|---|
| **Innovation** | **6 / 10** | Solid application of the Simplex / ASTM F3269 run-time assurance pattern ([docs/RELATED_WORK.md:7-14](../RELATED_WORK.md#L7-L14)) on QNX 8.0, including quarantine worker respawn inside `RECOVERY_LOCKOUT` before operator reset ([docs/DEVPOST_SUBMISSION.md:99](../DEVPOST_SUBMISSION.md#L99)). Deducted heavily because there is no actual AI/ML planner running ([docs/DEVPOST_SUBMISSION.md:97](../DEVPOST_SUBMISSION.md#L97)), fallback behaviors (`HOLD`/`LAND`/`RTL`) execute only in the Python simulator ([docs/SAFETY_MODEL.md:62](../SAFETY_MODEL.md#L62)), the advertised PX4 SITL adapter ([README.md:61](../../README.md#L61)) has no target-verified run, and `supervisor` remains a single point of failure ([docs/SAFETY_MODEL.md:88](../SAFETY_MODEL.md#L88)). |
| **Technical Implementation** | **8 / 10** | Clean C11 safety core (`-std=c11 -Wall -Wextra -Werror`) shared identically between host and QNX ([docs/DEVPOST_SUBMISSION.md:53](../DEVPOST_SUBMISSION.md#L53)), lock-free seqlocks and SPSC ring keeping `safety_loop_thread` non-blocking ([docs/ARCHITECTURE.md:44-50](../ARCHITECTURE.md#L44-L50)), 1,628 on-target C checks + 87 Python tests ([artifacts/target_tests/clean_clone_rebuild.txt:4-11](../../artifacts/target_tests/clean_clone_rebuild.txt#L4-L11)), 19/19 fault scenarios passing on Pi 5 ([artifacts/target_tests/fault_run_qnx_pi5_run5.json:5-6](../../artifacts/target_tests/fault_run_qnx_pi5_run5.json#L5-L6)), and `tracelogger` verification (`0` misses, `1.0–1.1 us` max scheduling latency in [docs/RESULTS.md:95-106](../RESULTS.md#L95-L106)). Deducted for `worker_crash` degrading ~28x under `cpu_stress` (`8.8 ms` to `247.6 ms` via `HB_STALE` in [docs/RESULTS.md:44-50](../RESULTS.md#L44-L50)), `sender_thread` running at priority `10r` alongside `cpu_hog` ([artifacts/target_tests/pidin_priorities.txt:6](../../artifacts/target_tests/pidin_priorities.txt#L6)), truncated `0 us` loop execution readings ([docs/RESULTS.md:32-35](../RESULTS.md#L32-L35)), and untested `NG_WORKER_STARTUP_GRACE_MS` ([docs/QNX_EVIDENCE_MAP.md:13](../QNX_EVIDENCE_MAP.md#L13)). |
| **Use of QNX** | **8 / 10** | Genuine native QNX Neutrino 8.0 engineering on real Raspberry Pi 5 hardware: `/dev/navguard/control` resource manager (`dispatch_create`, `resmgr_attach`, `io_devctl`), `name_attach`/`name_open`/`MsgSendPulse`/`TimerTimeout`, `SCHED_FIFO` 50 + `mlockall` + `clock_nanosleep(TIMER_ABSTIME)`, `posix_spawn` scheduling attributes, `procmgr_ability` + `uid 1000` drop + `ConnectClientInfo()` `euid == 0` enforcement, `slog2`, and `procnto-smp-instr` `tracelogger` traces ([docs/QNX_EVIDENCE_MAP.md:7-18](../QNX_EVIDENCE_MAP.md#L7-L18)). Deducted because no QNX-vs-Linux determinism comparison exists ([docs/RESULTS.md:83](../RESULTS.md#L83)), [docs/RELATED_WORK.md:18-32](../RELATED_WORK.md#L18-L32) only compares hardcoded timeouts against PX4/ArduPilot configuration defaults, and QNX HAM / watchdog / APS are absent for the `supervisor` SPOF ([docs/SAFETY_MODEL.md:88](../SAFETY_MODEL.md#L88)). |
| **Completeness** | **7 / 10** | Reproducible Pi 5 build/deploy scripts, 19/19 automated fault tests, 20-rep measurement suite, privilege-check logs ([artifacts/target_tests/privilege_checks.txt:1-28](../../artifacts/target_tests/privilege_checks.txt#L1-L28)), clean-clone rebuild log, and a no-hardware stand-in + 90-minute codelab ([docs/CODELAB.md:9-38](../CODELAB.md#L9-L38)). Deducted for unfilled `<repo-url>` and `<video-url>` submission placeholders ([docs/DEVPOST_SUBMISSION.md:21-22](../DEVPOST_SUBMISSION.md#L21-L22)), unverified `host/sitl/px4_adapter.py`, unverified `x86_64` execution ([docs/ACCEPTANCE.md:9](../ACCEPTANCE.md#L9)), untested startup grace ([docs/QNX_EVIDENCE_MAP.md:13](../QNX_EVIDENCE_MAP.md#L13)), and `0.0 ms` remote detect times in [docs/RESULTS.md:56-75](../RESULTS.md#L56-L75). |
| **Presentation** | **7 / 10** | Clear architecture diagram ([README.md:32-53](../../README.md#L32-L53)), honest limitation disclosures ([docs/RESULTS.md:78-85](../RESULTS.md#L78-L85)), and polished Ground Control dashboard ([host/dashboard/index.html](../../host/dashboard/index.html)). Deducted for submission placeholders (`<repo-url>`, `<video-url>`), cross-doc counts drifting between 10 and 11 dashboard fault controls and 18 vs 19 fault scenarios, stale `run4` citations in [docs/QNX_EVIDENCE_MAP.md:7-16](../QNX_EVIDENCE_MAP.md#L7-L16) and [docs/ACCEPTANCE.md:11-26](../ACCEPTANCE.md#L11-L26), conflicting `run_target.sh` output examples, and confusing `1104326` cumulative `loop_seq` / `0 us` execution / `0.0 ms` detection numbers in [docs/RESULTS.md](../RESULTS.md). |

**Overall Weighted Impression:** **36 / 50 (7.2 / 10)** — Strong QNX systems engineering on real hardware, held back from a podium finish by unfinished Devpost submission links/video, lack of an empirical QNX-vs-Linux jitter comparison, priority contention under `cpu_stress`, and cross-document/reporting polish issues.

---

## Top 10 Changes to Raise the Score (Most Valuable First, Each < 3 Hours)

### 1. Replace `<repo-url>` and `<video-url>` placeholders and record the `< 3 min` live Pi 5 demo video
- **Location:** `docs/DEVPOST_SUBMISSION.md:21-22` (also `docs/DEVPOST_SUBMISSION.md:105`)
- **Severity:** `must-fix`
- **Reason:** Leaving literal `<repo-url>` and `<video-url>` placeholders in the Devpost submission prevents judges from verifying the public repository or watching genuine QNX 8.0 execution, directly blocking **Completeness** and **Presentation** points.
- **Smallest fix (~2 hours):** Publish the repository, record the `< 3 min` unedited Pi 5 + Ground Control demo following `docs/VIDEO_SHOTLIST.md` (with `--target-label` so no LAN addresses appear), and fill in both URLs in `docs/DEVPOST_SUBMISSION.md:21-22` and `:105`.

### 2. Run and publish an empirical QNX-vs-Linux scheduling jitter comparison under `cpu_stress`
- **Location:** `docs/RESULTS.md:83` (also `README.md:206`, `docs/DEVPOST_SUBMISSION.md:124`, `docs/RELATED_WORK.md:16-32`)
- **Severity:** `must-fix`
- **Reason:** **Use of QNX** is capped when all four primary docs admit no QNX-vs-Linux comparison was made, while `docs/RELATED_WORK.md:20-31` only contrasts NavGuard's `500 ms` / `250 ms` constants against configurable PX4/ArduPilot defaults (`10 s` / `5 s`). Judges want proof that QNX `SCHED_FIFO` beats standard Linux scheduling under identical load, not just faster timeout constants.
- **Smallest fix (~1.5 hours):** Run the portable 10 ms C loop + 4-thread `cpu_hog` workload on Linux (`SCHED_OTHER` on WSL/Pi Linux) for a 60 s window and add a side-by-side QNX 8.0 vs Linux max release lateness, period jitter, and deadline miss table to `docs/RESULTS.md` and `docs/RELATED_WORK.md`.

### 3. Fix priority-10 contention for `estimator` teardown and `safety_rm` UDP `sender_thread` under `cpu_stress`
- **Location:** `docs/RESULTS.md:44-50` (also `docs/ARCHITECTURE.md:10-16`, `artifacts/target_tests/pidin_priorities.txt:4-11`)
- **Severity:** `must-fix`
- **Reason:** Under `cpu_stress` (`SCHED_RR 10`), `worker_crash` detection slows ~28x (`8.8 ms` `WORKER_CRASH` -> `247.6 ms` `HB_STALE` 20/20) because `estimator` shares priority `10` with `cpu_hog`, starving kernel teardown. Simultaneously, `safety_rm`'s `sender_thread` (`10r` in `artifacts/target_tests/pidin_priorities.txt:6`) competes with `cpu_hog` at priority `10`, leaving UDP `DECISION`/`STATUS` emission unprotected and unmeasured under CPU load.
- **Smallest fix (~1.5 hours):** Set `sender_thread` in `qnx/safety_rm/safety_rm.c` to `SCHED_FIFO 25` (below `telemetry_rx` `30` and `safety_loop_thread` `50`) and separate `estimator` vs `cpu_hog` priorities in `qnx/supervisor/supervisor.c` (or run `cpu_hog` below `estimator` / use APS partitions), then re-run `measure.py` and update `docs/RESULTS.md`.

### 4. Report sub-microsecond loop execution time and per-window tick count in `RESULTS.md`
- **Location:** `docs/RESULTS.md:27,32-35` (also `tools/make_results.py:16-22,114-118`, `qnx/safety_rm/safety_rm.c:888-890`)
- **Severity:** `should-fix`
- **Reason:** `docs/RESULTS.md:32-33` prints `0` for `max_exec_us` and `p99_exec_us` (despite `RESULTS.md:18` defining deadline misses using `exec_us` and `tracelogger` showing `1.5–6.6 us`), while `Loop ticks (loop_seq)` prints cumulative uptime ticks (`1104326` / `1126654`) under a `60.0 s` window (`~6,000` ticks). To a strict judge, `0 us` execution and `1.1M` ticks in 60 s look like broken instrumentation.
- **Smallest fix (~2 hours):** Track `window_ticks` (zeroed on `NG_DCMD_RESET_TIMING`) and nanosecond `max_exec_ns` / `p99_exec_ns` in `ng_rm_timing_t`, and update `tools/make_results.py:16-22,104-118` to render windowed ticks and decimal-microsecond execution times.

### 5. Fix `0.0 ms` remote `host-observed detect (ms)` entries in `RESULTS.md` and distinguish counter-only checks
- **Location:** `docs/RESULTS.md:56-75` (also `artifacts/target_tests/fault_run_qnx_pi5_run5.json:26,124,157,215,273,525`)
- **Severity:** `should-fix`
- **Reason:** Six scenarios (`F01`, `F04`, `F05`, `F07`, `F09`, `F17`) show `0.0 ms` in the `host-observed detect (ms)` column over a remote LAN link, and seven counter checks (`F08`–`F10`, `F15`–`F18`) measure counter poll deltas rather than safety transitions. Physically impossible `0.0 ms` remote latencies erode judge confidence in the benchmark suite.
- **Smallest fix (~1.5 hours):** Record the pre-injection monotonic timestamp before sending the trigger in `host/tests/fault_runner.py` (or surface target-clock detection latency for state/gate faults and mark stateless packet drops `N/A (counter)` in `tools/make_results.py:161-179`), then regenerate `docs/RESULTS.md`.

### 6. Reconcile cross-document drift (`run4` vs `run5`, 18 vs 19 faults, 10 vs 11 UI controls, and `run_target.sh` output)
- **Location:** `docs/QNX_EVIDENCE_MAP.md:7-16` (also `docs/ACCEPTANCE.md:11-26`, `docs/BUILD_AND_RUN.md:81,129`, `docs/DEVPOST_SUBMISSION.md:83`, `host/dashboard/index.html:200,351`)
- **Severity:** `should-fix`
- **Reason:** `QNX_EVIDENCE_MAP.md` and `ACCEPTANCE.md` still point most rows to `fault_run_qnx_pi5_run4.json` (`F01`–`F18`) instead of `run5` (`F01`–`F19`), `BUILD_AND_RUN.md:129` says "18-scenario fault suite (`F01`–`F18`)", `BUILD_AND_RUN.md:81` prints a `safety_rm=...` token that `scripts/run_target.sh:44` does not emit (whereas `CODELAB.md:192` is accurate), and `DEVPOST_SUBMISSION.md:83` says "10 fault-injection controls" while `README.md:62` and `host/dashboard/app.js:21-33` have 11 (and `host/dashboard/index.html:200,351` only documents `keys 1–0` / `F01–F14`). Consistent evidence maps boost **Presentation** and **Completeness** immediately.
- **Smallest fix (~30 minutes):** Update `run4` references to `fault_run_qnx_pi5_run5.json` (`F01`–`F19`) in `docs/QNX_EVIDENCE_MAP.md` and `docs/ACCEPTANCE.md`, update `docs/BUILD_AND_RUN.md:81,129`, update `docs/DEVPOST_SUBMISSION.md:83` to `11` controls, and document the 11th fault control (`F19` `safety_rm_crash`) in `host/dashboard/index.html:200,351`.

### 7. Produce target execution evidence for `host/sitl/px4_adapter.py`
- **Location:** `README.md:61` (also `docs/DEVPOST_SUBMISSION.md:54,97`, `host/sitl/px4_adapter.py:44-58`)
- **Severity:** `should-fix`
- **Reason:** The submission highlights MAVLink v2 PX4 SITL integration (`README.md:61`, `DEVPOST_SUBMISSION.md:54`) as a bridge to real UAV autonomy, yet zero artifacts in `docs/ACCEPTANCE.md` or `docs/RESULTS.md` prove `px4_adapter.py` ever drove the QNX Pi 5 target. Demonstrating real MAVLink telemetry/offboard setpoints gated by QNX directly lifts **Innovation** and **Completeness**.
- **Smallest fix (~2 hours):** Replay a deterministic MAVLink v2 capture through `host/sitl/px4_adapter.py` (`replay()`) against the live Pi 5 target (or run a brief PX4 SITL session), save the resulting QNX `STATUS`/`DECISION` log under `artifacts/target_tests/`, and add an evidence row to `docs/ACCEPTANCE.md`.

### 8. Add target fault scenario `F20` covering `NG_WORKER_STARTUP_GRACE_MS` (`1000 ms`)
- **Location:** `docs/QNX_EVIDENCE_MAP.md:13` (also `docs/SAFETY_MODEL.md:25`)
- **Severity:** `should-fix`
- **Reason:** `docs/QNX_EVIDENCE_MAP.md:13` explicitly admits that `NG_WORKER_STARTUP_GRACE_MS` (`1000 ms` kill-on-silent-startup in `supervisor.c`) is "not covered by a fault scenario." Judges penalize documented safety guarantees that lack an end-to-end fault test.
- **Smallest fix (~2 hours):** Add a startup-hang fault flag to `estimator` and a `F20` (`worker_startup_hang`) scenario to `host/tests/fault_runner.py`, verify it passes on the Pi 5, and update `docs/QNX_EVIDENCE_MAP.md:13` and `README.md:161-185`.

### 9. Cover the `supervisor` single point of failure with QNX HAM or a hardware/peer watchdog
- **Location:** `docs/SAFETY_MODEL.md:88` (also `docs/DEVPOST_SUBMISSION.md:41,119`)
- **Severity:** `should-fix`
- **Reason:** `docs/SAFETY_MODEL.md:88` flags `supervisor` itself as the remaining single point of failure, noting QNX High Availability Manager (HAM) or `wdtkick` is not implemented. Closing this loop with an actual QNX HA mechanism significantly elevates **Use of QNX** and **Technical Implementation**.
- **Smallest fix (~2.5 hours):** Register `supervisor` with QNX `ham` (or attach a lightweight guardian / hardware watchdog tick if `ham`/`wdtkick` is present in the Pi 5 IFS) so `slay -s KILL supervisor` respawns `supervisor` without dropping `safety_rm` or `estimator`, and log the `slog2` recovery trace.

### 10. Verify `x86_64` QNX execution on QEMU (or clarify scope in `ACCEPTANCE.md`)
- **Location:** `docs/ACCEPTANCE.md:9` (also `README.md:205`, `docs/QNX_EVIDENCE_MAP.md:18`)
- **Severity:** `nit`
- **Reason:** `qnx/build.sh` builds 14 `x86_64` binaries (`28` total), yet `docs/ACCEPTANCE.md:9` and `README.md:205` leave `x86_64` execution `NOT VERIFIED`. Verifying `x86_64` in QEMU eliminates an explicit `NOT VERIFIED` gap in the acceptance checklist and lets judges without a Pi 5 run the QNX binaries locally.
- **Smallest fix (~2 hours):** Boot a QNX 8.0 `x86_64` QEMU image via SDP 8.0, run `hello` and the 7 `test_*_x86_64` binaries, save outputs under `artifacts/target_tests/`, and update `docs/ACCEPTANCE.md:9` and `README.md:205`.

---

## What Was Not Checked

- No commands, compilers, unit tests, fault runners, or servers were executed (read-only file-inspection audit).
- Source code outside the inspected sections was not read in full: `qnx/telemetry/telemetry_rx.c`, `qnx/supervisor/supervisor.c`, `qnx/estimator/estimator.c`, `qnx/common/*`, `qnx/tests/*`, `host/simulator/*`, `host/bridge/*`, `host/tests/fault_runner.py`, `host/tests/measure.py`, `app.py`, `build.ps1`, `qnx/build.sh`, and `protocol/*`.
- Binary/image artifacts (`artifacts/target_tests/dashboard_qnx.png`, `.kev` trace binaries, and historical `run1`–`run4` JSONs) and `artifacts/target_tests/test_*.txt` files were not opened directly.
- `host/dashboard/server.py`, `host/dashboard/style.css`, and lines `121–2161` of `host/dashboard/app.js` were not read.
- Network behavior, live Raspberry Pi 5 hardware, and QNX SDP 8.0 toolchain installation were not inspected.
