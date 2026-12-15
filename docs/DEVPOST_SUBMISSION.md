# NavGuard — Devpost Submission Draft

## Title

NavGuard — QNX 8.0 Real-Time Safety Island for Autonomous UAVs

## Tagline

QNX 8.0 real-time safety island for autonomous UAVs

## Category

Robotics & Medical

## Built With

QNX Neutrino 8.0, QNX SDP 8.0 (`qcc` / GCC 12.2.0), C11, Raspberry Pi 5 (`aarch64le`), Python 3 (stdlib), HTML5, CSS, JavaScript, Server-Sent Events (SSE)

## Links

- **Repository:** `<repo-url>`
- **Demo Video (< 3 minutes, genuine QNX execution):** `<video-url>`

## Short Description

An independent QNX 8.0 real-time safety island that validates untrusted UAV navigation commands, monitors worker health, and enforces safe fallbacks.

## Long Description

Autonomous UAVs increasingly rely on complex navigation, perception, and AI planning software. Those planners can hang, crash, consume stale sensor data, or emit non-finite or extreme movement commands. NavGuard isolates an untrusted navigation planner behind an independent QNX Neutrino 8.0 safety island running on a Raspberry Pi 5. Every proposed velocity and attitude command passes through a strict validation pipeline and a 10 ms `SCHED_FIFO` safety loop before any decision reaches the vehicle simulator or PX4 SITL flight stack.

---

## Technological Implementation

### 5-Process QNX 8.0 Architecture

1. **`telemetry_rx` (`SCHED_FIFO` 30):** Receives UDP telemetry on port `47910`, validates framing, CRC32, RFC 1982 sequence numbers, sender timestamp freshness, and numeric ranges before updating `safety_rm`.
2. **`safety_rm` (`SCHED_FIFO` 50 loop pinned to `cpu 3` of 4, `SCHED_FIFO` 25 sender):** Exposes `/dev/navguard/control`, pins `safety_loop_thread` via `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET)` (configurable via `-c`, reported in `STATUS` `cpu=`), runs a 10 ms periodic safety loop using `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME)` and lock-free seqlock snapshots, enforces the 5-state safety state machine and command gate, and emits `DECISION` and `STATUS` frames on UDP `47911`.
3. **`estimator` (unprivileged `uid 1000`):** Reads telemetry, computes deterministic waypoint proposals, writes them to `/dev/navguard/control`, and sends periodic heartbeats.
4. **`supervisor` (`SCHED_FIFO` 20):** Spawns or adopts `safety_rm` (respawn after 100 ms, cap 5 per 60 s, stall kill after 200 ms of unchanged `loop_seq`) and spawns `estimator` via `posix_spawn`, monitors heartbeats and child exits (`waitpid` + `NG_PULSE_CHILD_EXIT`), enforces a bounded worker restart policy (3 restarts in 60 s -> `RECOVERY_LOCKOUT`), and requires explicit operator reset to recover from lockout.
5. **`guardian` (`SCHED_FIFO` 22):** Root-level watchdog above `supervisor` (`guardian > supervisor > safety_rm + estimator`); spawns `supervisor`, checks `NG_PULSE_GUARDIAN_HB` on a 50 ms tick (`SIGKILL` after 500 ms stale / 1500 ms startup grace), and respawns `supervisor` 200 ms after any exit (capped at 5 per 60 s, re-arming when the window drains).

### QNX Technologies Used

- **QNX Resource Manager:** `dispatch_create`, `resmgr_attach`, `iofunc_func_init`, `dispatch_block`, `dispatch_handler` exposing `/dev/navguard/control` (`read`, `write`, `devctl`).
- **Native Message Passing & Pulses:** `name_attach`, `name_open`, `MsgReceive`, `MsgReply`, `MsgSend`, `MsgSendPulse`, `TimerTimeout`.
- **Real-Time Scheduling & Timers:** `SCHED_FIFO`, `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET)`, `mlockall(MCL_CURRENT | MCL_FUTURE)`, `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME)`, `timer_create(CLOCK_MONOTONIC)` with `SIGEV_PULSE_INIT`.
- **Process Management & Least Privilege:** `posix_spawn`, `waitpid`, `kill`, `procmgr_ability`, `setgid`, `setuid`.
- **Structured Logging:** `slog2_register`, `slog2f`.

### Portable Core, Host Tooling, and Verification

- **Portable C11 safety core:** Protocol codec, CRC32, packet validation, command gate, state machine, safety tick, and restart policy compiled with `-std=c11 -Wall -Wextra -Werror` on both host (`gcc`) and QNX (`qcc`).
- **Host tooling (Python 3 stdlib):** Deterministic UAV simulator (`square_mission`, `gps_dropout`, `estimator_drift`), UDP bridge, dark-mode Ground Control dashboard (HTML5/CSS/JS + SSE), 22-scenario fault runner (`F01`-`F22`), and PX4 SITL MAVLink v2 adapter (`host/sitl/px4_adapter.py`, `host/sitl/px4_demo.py`).
- **Target C unit tests on QNX 8.0 (`QNX localhost 8.0.0 ... RaspberryPi5 aarch64le`, `../artifacts/target_tests/*.txt`):**
  - `test_protocol`: 58 checks, 0 failures
  - `test_validation`: 38 checks, 0 failures
  - `test_gate`: 53 checks, 0 failures
  - `test_state_machine`: 1140 checks, 0 failures
  - `test_safety_tick`: 331 checks, 0 failures
  - `test_estimator`: 46 checks, 0 failures
  - `test_restart_policy`: 38 checks, 0 failures
- **End-to-end fault suite on QNX Pi 5:** 22/22 scenarios (`F01`-`F22`) passed in [fault_run_qnx_pi5_run9.json](../artifacts/target_tests/fault_run_qnx_pi5_run9.json) (2026-12-12, including `F22` geofence: detect `62 ms` suite / `42 ms` single run, recovery `4.0 s`, `DEGRADED` after `3.0 s`, `NORMAL` after a further `1.0 s`, reason `GEOFENCE`, action `HOLD`; historical `F01`-`F21` runs in [run1](../artifacts/target_tests/fault_run_qnx_pi5_run1.json), [run2](../artifacts/target_tests/fault_run_qnx_pi5_run2.json), [run4](../artifacts/target_tests/fault_run_qnx_pi5_run4.json), [run5](../artifacts/target_tests/fault_run_qnx_pi5_run5.json), [run7](../artifacts/target_tests/fault_run_qnx_pi5_run7.json), and [run8](../artifacts/target_tests/fault_run_qnx_pi5_run8.json)).
- **Target runtime, affinity, authz & reproducibility evidence:** Access-control suite (`scripts/target_authz_test.sh`: 6/6 `PASS`), `safety_loop` CPU pinning (`cpu=3` of `4`), and `sender_thread` `25f` ([authz_and_affinity.txt](../artifacts/target_tests/authz_and_affinity.txt)), live thread priorities and `uid 1000` drop ([pidin_priorities.txt](../artifacts/target_tests/pidin_priorities.txt)), `guardian` supervisor-kill respawn ([guardian_supervisor_kill.txt](../artifacts/target_tests/guardian_supervisor_kill.txt)), `slog2info` log capture ([slog2_navguard.txt](../artifacts/target_tests/slog2_navguard.txt)), live QNX Ground Control dashboard ([dashboard_qnx.png](../artifacts/target_tests/dashboard_qnx.png)), and clean-clone rebuild ([clean_clone_rebuild.txt](../artifacts/target_tests/clean_clone_rebuild.txt): `build OK, 30 binaries`, 15 per architecture; all host C tests and 98 Python tests pass).
- **`x86_64` QEMU 6.2 TCG verification (WSL2, no KVM, 2 vCPU, 1 GB; `mkqnximage --type=qemu --arch=x86_64`):** 7/7 target C unit tests pass (`1704` checks, `0` failures in [x86_64_qemu/unit_tests.txt](../artifacts/target_tests/x86_64_qemu/unit_tests.txt)); the full 5-process tree runs with the same priorities as on the Pi 5 ([x86_64_qemu/target_info.txt](../artifacts/target_tests/x86_64_qemu/target_info.txt)); the fault suite over QEMU UDP port forward scores `19/21` ([x86_64_qemu/fault_run_qnx_x86_64_qemu.json](../artifacts/target_tests/x86_64_qemu/fault_run_qnx_x86_64_qemu.json), [x86_64_qemu/fault_run.txt](../artifacts/target_tests/x86_64_qemu/fault_run.txt)) — `F04` and `F14` fail because `dumper` writing a core file under TCG emulation delays the injected `estimator` `abort()`, so the 250 ms heartbeat check fires first and the island enters `FAILSAFE` with `HOLD` via `HB_STALE` rather than `WORKER_CRASH`. Timing numbers under TCG emulation are not representative of real hardware.
- **Timing and latency measurements ([RESULTS.md](RESULTS.md)):**
  - `baseline` (`6005` window ticks, period `9999`-`10000 us`, max release lateness `872 us`, execution time `p99` `259 ns`, max `500 ns`) and `cpu_stress` (`6005` window ticks, period `9998`-`10001 us`, max release lateness `873 us`, execution time `p99` `260 ns`, max `870 ns`) both recorded `0` deadline misses; execution time is reported in nanoseconds (and whole microseconds in `STATUS`). The `872-873 us` maximum release lateness in this recorded run was caused by timer wakeups aligned to the 1 ms system tick. The loop now uses a high-resolution POSIX timer (sub-tick `TIMER_TOLERANCE`), so releases are not tick-aligned. Measured on the Pi 5 across five restarts and stress runs: worst-case release lateness `2-19 us` (latest 30 s runs on 2026-12-12: `6 us` baseline, `2 us` under CPU stress, `0` deadline misses); all observed wakeups were under `100 us`. Before (tick-aligned timer): a constant lateness between `141 us` and `895 us` depending on start phase. With the loop pinned to its own core, execution-time p99 fell from about 550 ns to about 260 ns and the max under `cpu_stress` from 2926 ns to 870 ns (previous measurement `20261210T144032Z`, unpinned).
  - In `baseline`, `worker_crash` (`n=20`) was detected via `WORKER_CRASH` (`9.5 ms` p50, `13.0 ms` max). Under equal-priority CPU load (`cpu_stress`), crashed-worker teardown runs at the worker's priority (`10`), so detection fell back to the heartbeat deadline (`HB_STALE` `20/20`, `245.3 ms` p50, `259.9 ms` max) and the safety island still reached `FAILSAFE`.
  - **Kernel trace (`tracelogger`, 2 s windows, ~200 activations each; [summary.txt](../artifacts/target_tests/kernel_trace/summary.txt)):** activation period p50 `10000.0 us` (min `9997.9 us`, max `10001.3 us`), ready-to-running scheduling latency max `1.0 us` (`baseline`) and `1.1 us` (`cpu_stress`), loop body max `6.6 us` (`baseline`) and `3.0 us` (`cpu_stress`).
  - **`safety_rm`, worker-hang, and `supervisor` crash/stall recovery:** In [fault_run_qnx_pi5_run8.json](../artifacts/target_tests/fault_run_qnx_pi5_run8.json), `F19` (`safety_rm_restart`) emitted `STATUS` after `226 ms` (target clock) and returned to `NORMAL` after `2233 ms` (historical `run7`: `218 ms` / `2259 ms`; `run5`: `252 ms` / `2231 ms`; manual `SIGKILL` `101 ms`), `F20` (`worker_hang_restart`) entered `FAILSAFE / HB_STALE` in `253 ms`, respawned the hung worker (`restarts` `0 -> 1`, first healthy `STATUS` at `731.3 ms`), and returned to `NORMAL` after `2.5 s` (`2470 ms`; historical `run7`: `254 ms`, `794.2 ms`), and `F21` (`safety_rm_stall`, `supervisor` `SIGSTOP`s `safety_rm` and stall detection kills and respawns it) reached the new instance in `496 ms` (target clock, `status_gap` `378 ms`) and returned to `NORMAL` after `2.5 s` (`2531 ms`). In [guardian_supervisor_kill.txt](../artifacts/target_tests/guardian_supervisor_kill.txt), killing `supervisor` with `SIGKILL` triggered a `guardian` respawn in `249 ms`, adopting the running `safety_rm` and replacing the orphaned `estimator` with `restarts=0`.
- **PX4 SITL closed-loop verification on QNX Pi 5 ([px4_sitl_run.txt](../artifacts/target_tests/px4_sitl_run.txt), [px4_sitl_run.json](../artifacts/target_tests/px4_sitl_run.json)):**
  - Coupled `PX4 Release 1.16.1 SIH quadx SITL` (running in WSL Ubuntu 22.04) <-> `host/sitl/px4_adapter.py` + `host/sitl/px4_demo.py` (MAVLink v2 offboard velocity setpoints) <-> the QNX 8.0 safety island on Raspberry Pi 5 started in `host-planner` mode (`./run_target.sh start-host-planner`, setting `NG_HOST_PLANNER=1` so `estimator` keeps heartbeats while the host planner is the sole proposal source).
  - **8/8 phases `PASS`:** wait for `LOCAL_POSITION_NED` + setpoint stream (`20` proposals), arm + offboard (`COMMAND_ACK` `result=0`), climb to `5.07 m`, `3 m/s` square (`751/751` `PASS`, leg max speeds `2.31`–`2.39 m/s`), `15 m/s` over-limit proposal clamped to `10.00 m/s` (`CLAMP(SPEED)=190`, PX4 max `7.76 m/s`), `estimator_crash` -> `FAILSAFE` (`1.26 s`, `60` `HOLD` decisions) executed by the real PX4 flight stack (decelerating PX4 `3.09 -> 1.00 m/s`, `2.09 m/s` drop, first `0.5 m/s` drop after `0.401 s`), `DEGRADED` (`0.94 s`, decisions capped at `2.00 m/s`, PX4 max `2.04 m/s`), automatic recovery to `NORMAL`, and land + auto-disarm (`prior_max_alt=5.53 m`, `final_alt=-0.50 m`).
  - **Fallback behaviour scope:** `HOLD` was executed by a real PX4 flight stack in SITL; `LAND` and `RTL` are mapped to `MAV_CMD_NAV_LAND` and `MAV_CMD_NAV_RETURN_TO_LAUNCH` in `host/sitl/px4_adapter.py` (`handle_decision`) but were not exercised as failsafe fallbacks in this run.

---

## Design

### Problem & Trust Isolation

When a navigation planner runs in the same trust domain as vehicle control, a single planner hang, memory bug, or numerical fault (`NaN`, `+Inf`, extreme velocity) can drive an aircraft into an unsafe state. Safety checks must be decoupled from planner execution so the safety layer never blocks on untrusted code.

NavGuard enforces this separation through:

- **Process & privilege boundaries:** `estimator` drops to `uid 1000` / `gid 1000` with `procmgr_ability` denying `SPAWN`, `FORK`, `IO`, `MEM_LOCK`, `PRIORITY`, `CHROOT`, `REBOOT`, `POWER`, `SETUID`, and `SETGID`, while `safety_rm` and `estimator`/`supervisor` check `ConnectClientInfo()` `euid == 0` on all privileged `devctl` and IPC paths.
- **State-machine hysteresis:** `FAILSAFE` never jumps straight to `NORMAL`; recovery requires 1000 ms of continuous healthy input to reach `DEGRADED` (tighter speed/attitude limits) and another 1000 ms of full health to return to `NORMAL`.
- **Operator visibility:** The Ground Control dashboard (`host/dashboard/`) displays live telemetry, safety state, fault transitions, release lateness histograms, and 13 fault-injection controls driven directly by QNX `STATUS` and `DECISION` frames.

---

## Potential Impact

In beyond-visual-line-of-sight (BVLOS) delivery, powerline inspection, and infrastructure-mapping drones, operators increasingly want to deploy fast-moving autonomy stacks or learned ML planners without re-certifying the entire flight-software stack on every planner update. NavGuard demonstrates a reusable run-time assurance pattern for bounding those untrusted planners: the planner proposes velocities and attitudes, while an independent safety island enforces freshness, worker health, and state-dependent envelopes (`NORMAL` vs `DEGRADED` vs `FAILSAFE`).

A microkernel RTOS with strict preemptive priority scheduling fits this role naturally. QNX isolates each process in its own address space, pins `safety_loop_thread` to `cpu 3` of `4`, and schedules `safety_loop_thread` at `SCHED_FIFO` priority 50 above `telemetry_rx` (30), `safety_rm` `sender_thread` (25), `guardian` (22), `supervisor` (20), and `estimator`/`cpu_hog` (10); in the recorded runs a crashing or CPU-hogging planner did not cause a deadline miss (0 misses in `baseline` and `cpu_stress`), and the planner has no write access to safety state (verified 6/6 `PASS` by `scripts/target_authz_test.sh` in [authz_and_affinity.txt](../artifacts/target_tests/authz_and_affinity.txt) and [privilege_checks.txt](../artifacts/target_tests/privilege_checks.txt)). Combined with bounded recovery hysteresis (`FAILSAFE -> DEGRADED -> NORMAL` with 1000 ms holds), this architecture lets teams iterate on high-level autonomy while keeping fallback authority in a small, auditable C11 core.

---

## Innovation

- **Untrusted AI/ML planner stand-in & host-planner mode:** The on-target `estimator` process serves as a deterministic, fault-injectable stand-in for an untrusted AI or ML navigation planner, and `NG_HOST_PLANNER=1` (`./run_target.sh start-host-planner`) lets an external host planner serve as the sole proposal source while `estimator` continues sending heartbeats (in the PX4 SITL run, `host/sitl/px4_demo.py` runs a scripted velocity sequence rather than an ML model). Even if the planner emits `NaN`/`+Inf`, commands `50 m/s` or `15 m/s`, freezes, or crashes, the command gate and supervisor contain the failure without ever blocking `safety_loop_thread`.
- **Zero-blocking safety path:** Lock-free seqlocks and an SPSC decision ring ensure `safety_loop_thread` never blocks on `estimator`, UDP I/O, or `slog2`.
- **Quarantine respawn in lockout:** After 3 crashes in 60 s trigger `RECOVERY_LOCKOUT`, `supervisor` permits a single quarantine worker respawn so health telemetry/heartbeats can become fresh before an operator reset is accepted.

---

## Repository Instructions

See `<repo-url>`, [README.md](../README.md), [BUILD_AND_RUN.md](BUILD_AND_RUN.md), and [CODELAB.md](CODELAB.md).

## Demo Video Outline (< 3 minutes, genuine QNX execution)

- **0:00–0:20:** Problem statement (untrusted planner vs safety island).
- **0:20–0:45:** QNX 8.0 Raspberry Pi 5 target (`uname -a`, `pidin`, `/dev/navguard/control`).
- **0:45–1:15:** Normal operation on the Ground Control dashboard (`NORMAL` state, square mission).
- **1:15–1:50:** Estimator freeze injection, supervisor `SIGKILL`, `FAILSAFE` transition, and recovery.
- **1:50–2:20:** Invalid commands (`NaN`/`+Inf`/extreme speed) and UDP link loss.
- **2:20–2:40:** `RECOVERY_LOCKOUT`, operator reset, and logs.
- **2:40–2:55:** Architecture summary and repository overview.

## Challenges & What We Learned

- The safety monitor itself was a single point of failure; `supervisor` now restarts it and detects stalls, and `guardian` (`SCHED_FIFO` 22) watches `supervisor` (`supervisor` respawned in `249 ms` after `SIGKILL` in [guardian_supervisor_kill.txt](../artifacts/target_tests/guardian_supervisor_kill.txt), adopting `safety_rm`); the worker could not reconnect after a restart until the device node group was set to the worker group (found on target).

## Limitations

- Software safety demonstrator verified against a deterministic Python UAV simulator and PX4 Release 1.16.1 SIH quadx SITL (using SIH physics, with a scripted host planner sequence in `host/sitl/px4_demo.py` rather than an ML model); not flown on a physical drone and not certified for flight.
- In the PX4 SITL closed-loop run, `HOLD` was executed by the PX4 flight stack in SITL; `LAND` and `RTL` are mapped to `MAV_CMD_NAV_LAND` and `MAV_CMD_NAV_RETURN_TO_LAUNCH` in `host/sitl/px4_adapter.py` but were not exercised as failsafe fallbacks in this run.
- Verified on a single Raspberry Pi 5 QNX 8.0 target (`aarch64le`, 22/22 fault suite), with secondary `x86_64` verification under QEMU 6.2 TCG emulation (1704/1704 unit checks pass, 19/21 fault suite due to `F04`/`F14` `dumper` core-dump delay under TCG; TCG timing is not representative of real hardware); no QNX-vs-Linux performance comparison was made.
