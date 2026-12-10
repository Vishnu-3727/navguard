# NavGuard — Devpost Submission Draft

## Title

NavGuard — QNX 8.0 Real-Time Safety Island for Autonomous UAVs

## Short Description

An independent QNX 8.0 real-time safety island that validates untrusted UAV navigation commands, monitors worker health, and enforces safe fallbacks.

## Long Description

Autonomous UAVs increasingly rely on complex navigation, perception, and AI planning software. Those planners can hang, crash, consume stale sensor data, or emit non-finite or extreme movement commands. NavGuard isolates an untrusted navigation planner behind an independent QNX Neutrino 8.0 safety island running on a Raspberry Pi 5. Every proposed velocity and attitude command passes through a strict validation pipeline and a 10 ms `SCHED_FIFO` safety loop before any decision reaches the vehicle simulator.

## Problem

When a navigation planner runs in the same trust domain as vehicle control, a single planner hang, memory bug, or numerical fault (`NaN`, `+Inf`, extreme velocity) can drive an aircraft into an unsafe state. Safety checks must be decoupled from planner execution so the safety layer never blocks on untrusted code.

## Solution

NavGuard implements a 4-process QNX 8.0 safety architecture:

1. **`telemetry_rx` (`SCHED_FIFO` 30):** Receives UDP telemetry on port `47910`, validates framing, CRC32, RFC 1982 sequence numbers, sender timestamp freshness, and numeric ranges before updating `safety_rm`.
2. **`safety_rm` (`SCHED_FIFO` 50):** Exposes `/dev/navguard/control`, runs a 10 ms periodic safety loop using `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME)` and lock-free seqlock snapshots, enforces the 5-state safety state machine and command gate, and emits `DECISION` and `STATUS` frames on UDP `47911`.
3. **`estimator` (unprivileged `uid 1000`):** Reads telemetry, computes deterministic waypoint proposals, writes them to `/dev/navguard/control`, and sends periodic heartbeats.
4. **`supervisor`:** Spawns `estimator` via `posix_spawn`, monitors heartbeats and child exits (`waitpid` + `NG_PULSE_CHILD_EXIT`), enforces a bounded restart policy (3 restarts in 60 s -> `RECOVERY_LOCKOUT`), and requires explicit operator reset to recover from lockout.

## QNX Technologies Used

- **QNX Resource Manager:** `dispatch_create`, `resmgr_attach`, `iofunc_func_init`, `dispatch_block`, `dispatch_handler` exposing `/dev/navguard/control` (`read`, `write`, `devctl`).
- **Native Message Passing & Pulses:** `name_attach`, `name_open`, `MsgReceive`, `MsgReply`, `MsgSend`, `MsgSendPulse`, `TimerTimeout`.
- **Real-Time Scheduling & Timers:** `SCHED_FIFO`, `mlockall(MCL_CURRENT | MCL_FUTURE)`, `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME)`, `timer_create(CLOCK_MONOTONIC)` with `SIGEV_PULSE_INIT`.
- **Process Management & Least Privilege:** `posix_spawn`, `waitpid`, `kill`, `procmgr_ability`, `setgid`, `setuid`.
- **Structured Logging:** `slog2_register`, `slog2f`.

## Implementation

- **Portable C11 safety core:** Protocol codec, CRC32, packet validation, command gate, state machine, safety tick, and restart policy compiled with `-std=c11 -Wall -Wextra -Werror` on both host (`gcc`) and QNX (`qcc`).
- **Host tooling (Python 3 stdlib):** Deterministic UAV simulator (`square_mission`, `gps_dropout`, `estimator_drift`), UDP bridge, dark-mode Ground Control dashboard (HTML5/CSS/JS + SSE), 18-scenario fault runner (`F01`–`F18`), and optional PX4 SITL MAVLink v2 adapter.

## Impact

NavGuard demonstrates a reusable architectural pattern for isolating untrusted autonomy stacks on QNX 8.0: bounded non-blocking data exchange, strict input validation, least-privilege worker confinement, and verifiable recovery hysteresis (`FAILSAFE -> DEGRADED -> NORMAL` with 1000 ms holds).

## Innovation

- **Zero-blocking safety path:** Lock-free seqlocks and an SPSC decision ring ensure `safety_loop_thread` never blocks on `estimator`, UDP I/O, or `slog2`.
- **Quarantine respawn in lockout:** After 3 crashes in 60 s trigger `RECOVERY_LOCKOUT`, `supervisor` permits a single quarantine worker respawn so health telemetry/heartbeats can become fresh before an operator reset is accepted.

## Testing Evidence

Executed on QNX 8.0 (`QNX localhost 8.0.0 ... RaspberryPi5 aarch64le`):

- **Target C unit tests (`../artifacts/target_tests/*.txt`):**
  - `test_protocol`: 58 checks, 0 failures
  - `test_validation`: 38 checks, 0 failures
  - `test_gate`: 50 checks, 0 failures
  - `test_state_machine`: 1091 checks, 0 failures
  - `test_safety_tick`: 87 checks, 0 failures
  - `test_estimator`: 46 checks, 0 failures
  - `test_restart_policy`: 38 checks, 0 failures
- **End-to-end fault suite on QNX Pi 5:** 18/18 scenarios (`F01`–`F18`) passed across three runs ([fault_run_qnx_pi5_run1.json](../artifacts/target_tests/fault_run_qnx_pi5_run1.json), [fault_run_qnx_pi5_run2.json](../artifacts/target_tests/fault_run_qnx_pi5_run2.json), and [fault_run_qnx_pi5_run3.json](../artifacts/target_tests/fault_run_qnx_pi5_run3.json) after supervisor scheduling/spawn updates).
- **Target runtime & reproducibility evidence:** Live thread priorities and `uid 1000` drop ([pidin_priorities.txt](../artifacts/target_tests/pidin_priorities.txt)), `slog2info` log capture ([slog2_navguard.txt](../artifacts/target_tests/slog2_navguard.txt)), live QNX Ground Control dashboard ([dashboard_qnx.png](../artifacts/target_tests/dashboard_qnx.png)), and clean-clone rebuild ([clean_clone_rebuild.txt](../artifacts/target_tests/clean_clone_rebuild.txt): 28 binaries, all host C and Python tests pass).
- **Timing and latency measurements ([RESULTS.md](RESULTS.md)):**
  - `baseline` (`82281` ticks) and `cpu_stress` (`104573` ticks) both recorded `0` deadline misses; max release lateness (`352 us` baseline, `335 us` `cpu_stress`) is bounded by the `1 ms` system tick (`ClockPeriod`, [pidin_priorities.txt](../artifacts/target_tests/pidin_priorities.txt)).
  - In `baseline`, `worker_crash` (`n=20`) was detected via `WORKER_CRASH` (`6.3 ms` p50, `11.7 ms` max). Under equal-priority CPU load (`cpu_stress`), crashed-worker teardown runs at the worker's priority (`10`), so detection fell back to the heartbeat deadline (`HB_STALE` `20/20`, `250.8 ms` p50, `257.3 ms` max) and the safety island still reached `FAILSAFE`.

## Repository Instructions

See [README.md](../README.md), [BUILD_AND_RUN.md](BUILD_AND_RUN.md), and [CODELAB.md](CODELAB.md).

## Demo Video Outline (< 3 minutes, genuine QNX execution)

- **0:00–0:20:** Problem statement (untrusted planner vs safety island).
- **0:20–0:45:** QNX 8.0 Raspberry Pi 5 target (`uname -a`, `pidin`, `/dev/navguard/control`).
- **0:45–1:15:** Normal operation on the Ground Control dashboard (`NORMAL` state, square mission).
- **1:15–1:50:** Estimator freeze injection, supervisor `SIGKILL`, `FAILSAFE` transition, and recovery.
- **1:50–2:20:** Invalid commands (`NaN`/`+Inf`/extreme speed) and UDP link loss.
- **2:20–2:40:** `RECOVERY_LOCKOUT`, operator reset, and logs.
- **2:40–2:55:** Architecture summary and repository overview.

## Limitations

- Software safety demonstrator using a simulated UAV; not flown on a physical drone and not certified for flight.
- Verified on a single Raspberry Pi 5 QNX 8.0 target; no QNX-vs-Linux performance comparison was made.
