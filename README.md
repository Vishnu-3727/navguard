<img src="docs/logo.png" alt="NavGuard logo" width="128">

# NavGuard

NavGuard is an independent real-time safety island for autonomous UAVs, running on QNX Neutrino 8.0 on a Raspberry Pi 5. Untrusted navigation or AI planning software only proposes movement commands. NavGuard validates every proposal against telemetry freshness, worker health, a geofence and state-dependent safety envelopes in a 10 ms `SCHED_FIFO` loop, and decides what reaches the vehicle.

When something goes wrong, such as a planner crash, a hang, stale or corrupt telemetry, a NaN command or a geofence breach, NavGuard falls back to a safe action (hold, land or return), and recovers only after a continuous healthy hold. A self-healing QNX process tree (`guardian`, `supervisor`, `safety_rm`, unprivileged `estimator`) restarts failed components within a bounded restart budget.

[![tests](https://img.shields.io/github/actions/workflow/status/Vishnu-3727/navguard/ci.yml?branch=main&label=tests&style=flat-square&color=4a6b5a)](https://github.com/Vishnu-3727/navguard/actions/workflows/ci.yml)
[![QNX 8.0](https://img.shields.io/badge/QNX-8.0-3d3a4b?style=flat-square)](docs/BUILD_AND_RUN.md)
[![Target](https://img.shields.io/badge/target-Raspberry%20Pi%205%20%C2%B7%20aarch64le-3d3a4b?style=flat-square)](docs/BUILD_AND_RUN.md)
[![C11](https://img.shields.io/badge/core-C11-3d3a4b?style=flat-square)](qnx/)
[![Python](https://img.shields.io/badge/host-Python%203%20stdlib-3d3a4b?style=flat-square)](host/)
[![Fault suite](https://img.shields.io/badge/fault%20suite-22%2F22%20on%20target-4a6b5a?style=flat-square)](#fault-scenarios-f01-f22)
[![License: MIT](https://img.shields.io/badge/license-MIT-3d3a4b?style=flat-square)](LICENSE)

## Quick start for judges

The deliverables:
1. **Source code**: this repository (`https://github.com/Vishnu-3727/navguard`), MIT licence.
2. **Application**: QNX 8.0 `aarch64le` binaries built from `qnx/` with `qnx/build.sh`, plus the host ground control dashboard in `host/dashboard/` (Python 3 standard library only).
3. **Technical report**: [docs/SUBMISSION_REPORT.md](docs/SUBMISSION_REPORT.md).
4. **Demo video**: link to be added.
5. **Codelab**: [docs/CODELAB.md](docs/CODELAB.md), from a blank microSD card to a fault-injection run.

### Raspberry Pi 5 with QNX 8.0
1. Boot the Pi 5 from the QNX 8.0 image and connect it to the same LAN as your computer by Ethernet ([docs/CODELAB.md](docs/CODELAB.md) covers the image and first boot).
2. Build and deploy with QNX SDP 8.0:
   ```bash
   source ~/qnx800/qnxsdp-env.sh
   ./qnx/build.sh --deploy <target-host>
   ```
3. Start NavGuard on the target, as `root`:
   ```sh
   cd /tmp && sh run_target.sh start
   ```
4. Open the dashboard and run the fault suite from your computer:
   ```bash
   python -m host.dashboard.server --target <target-host>:47910   # then open http://127.0.0.1:8080
   python -m host.tests.fault_runner --target <target-host>:47910  # F01-F22, stop the dashboard first
   ```

### Without hardware
```bash
python -m host.dashboard.server --stand-in
```
This runs the dashboard against a Python stand-in target on your computer. It is clearly labelled `DEV STAND-IN · not QNX` and is for trying the interface only; every result in this README comes from the QNX target.

## Screenshots

| Overview | Faults |
|---|---|
| <img src="docs/images/dashboard-overview.png" alt="Overview: safety state, live process schematic, command gate, gauges"> | <img src="docs/images/dashboard-faults.png" alt="Fault bench and suite scorecard"> |
| Overview: pinned safety state with recovery conditions, live schematic of the QNX process tree, command gate (proposed versus accepted) and health gauges. | Faults: one-click injection of each scenario and a suite scorecard with detect, response and recovery times, here 20 of 20 passing on the Pi. |

| Real-time | Map |
|---|---|
| <img src="docs/images/dashboard-realtime.png" alt="Real-time loop statistics"> | <img src="docs/images/dashboard-map.png" alt="Flight path inside the geofence"> |
| Real-time: execution time, release lateness, deadline misses and a lateness histogram streamed from the 10 ms QNX loop, with a CPU-stress toggle. | Map: simulated flight path inside the 40 m geofence. |

| Log | |
|---|---|
| <img src="docs/images/dashboard-log.png" alt="Event log"> | |
| Log: every state transition, gate decision and injected fault, timestamped and filterable by severity, with record, replay and export. | |

Screenshots from the live dashboard connected to the Raspberry Pi 5 running QNX 8.0, 2026-12-15; the target address is masked.

## At a glance

Measured on a Raspberry Pi 5 running QNX 8.0 (Ethernet link, 2026-12-15):

| | |
|---|---|
| Fault-injection suite | **22 / 22** scenarios pass on target (`F01`-`F22`, [run 10](artifacts/target_tests/fault_run_qnx_pi5_run10.json)) |
| Safety loop | 10 ms `SCHED_FIFO` 50, **0** deadline misses, worst release lateness **6 µs** (2 µs under CPU stress) |
| Detection | worker crash **9 ms**, heartbeat loss **250 ms**, telemetry loss **504 ms**, geofence breach **63 ms** |
| Tests | **2264** C unit-test checks and **116** host tests, all passing |

> This is a software safety demonstrator. It is not a certified flight controller and has not been flown on a physical aircraft.

## Problem

An untrusted navigation or AI planning stack can hang, crash, consume stale sensor data, or output non-finite or extreme movement commands that would drive a UAV into unsafe states. Relying on the planner to police itself—or letting the safety loop block on the planner—couples vehicle safety to untrusted code.

## Solution

NavGuard places an independent safety island on QNX Neutrino 8.0 between the navigation planner and the vehicle:

- **Untrusted input everywhere:** UDP telemetry frames are CRC32-checked, sequence-checked (RFC 1982 serial arithmetic), timestamp-freshness-checked, and range-checked before entering the safety state.
- **Non-blocking periodic safety loop:** A `SCHED_FIFO` thread (pinned to `cpu 3` of 4 by default via `ThreadCtl` `_NTO_TCTL_RUNMASK_GET_AND_SET`, configurable with `-c` and reported in `STATUS` `cpu=`) runs every 10 ms using absolute monotonic time (`clock_nanosleep(TIMER_ABSTIME)`), reading lock-free seqlock snapshots without ever blocking on the planner, disk logging, or network I/O.
- **State-dependent command gate:** Proposals are checked for NaN/Inf, stale age (> 100 ms), attitude > 2x limit, and state-specific velocity/yaw/attitude envelopes (`NORMAL` vs `DEGRADED`).
- **Supervised unprivileged worker & safety monitor:** A `guardian` (`SCHED_FIFO` 22) spawns and monitors `supervisor` (respawn after 200 ms, cap 5 per 60 s, `SIGKILL` after 500 ms without heartbeat). `supervisor` (`SCHED_FIFO` 20) spawns or adopts `safety_rm` (respawn after 100 ms, cap 5 per 60 s, stall kill after 200 ms of unchanged `loop_seq`) and spawns the navigation estimator (which drops to UID/GID 1000 with restricted `procmgr_ability`), detects both process crashes and heartbeat hangs, enforces a bounded worker restart policy (3 restarts in 60 s -> `RECOVERY_LOCKOUT`), and requires explicit operator reset to leave lockout.

## Why QNX 8.0

NavGuard uses native QNX Neutrino 8.0 mechanisms rather than a generic POSIX port:

- **Resource Manager (`/dev/navguard/control`):** `dispatch_create` / `resmgr_attach` / `iofunc_*` expose status (`read`), binary proposals (`write`), and structured queries/updates (`devctl`) through the standard QNX pathname space.
- **Native Message Passing & Pulses:** `name_attach` / `name_open`, `MsgSend` with `TimerTimeout`, `MsgReceive` / `MsgReply`, and `MsgSendPulse` provide deterministic IPC between `telemetry_rx`, `estimator`, and `supervisor`.
- **Real-Time Scheduling & Absolute Timers:** `SCHED_FIFO` priority 50 with `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET)` CPU pinning (`cpu 3` of 4), `mlockall(MCL_CURRENT | MCL_FUTURE)`, and `clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME)` for the 10 ms safety loop (`sender_thread` at `SCHED_FIFO` 25), plus `timer_create(CLOCK_MONOTONIC)` with `SIGEV_PULSE_INIT` in `estimator` and `supervisor`.
- **Process Supervision & Least Privilege:** `posix_spawn`, `waitpid`, `kill`, and `procmgr_ability` (locking out `SPAWN`, `FORK`, `IO`, `MEM_LOCK`, `PRIORITY`, `REBOOT`, `POWER`, etc. for the unprivileged estimator).
- **Structured Logging:** `slog2_register` and `slog2f` across all five QNX processes.

## How it works

```mermaid
flowchart LR
    subgraph HOST["Host: Windows or Linux"]
        PL["Planner and UAV simulator<br/>(untrusted)"]
        UI["Ground control dashboard<br/>HTTP / SSE :8080"]
    end
    subgraph QNX["QNX 8.0 on Raspberry Pi 5"]
        RX["telemetry_rx<br/>FIFO 30"]
        RM["safety_rm<br/>/dev/navguard/control<br/>loop FIFO 50, cpu 3"]
        EST["estimator<br/>uid 1000, restricted"]
        SUP["supervisor<br/>FIFO 20"]
        GRD["guardian<br/>FIFO 22"]
    end
    PL -- "UDP 47910 telemetry" --> RX
    RX -- "devctl / write" --> RM
    EST -- "proposals + heartbeat" --> RM
    RM -- "UDP 47911 decisions + STATUS" --> UI
    SUP -- "spawn, waitpid, heartbeat" --> EST
    SUP -- "spawn, stall kill" --> RM
    GRD -- "spawn, heartbeat" --> SUP
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for process/thread priorities, seqlock slots, SPSC ring, and startup order.

## Features

- **Independent safety island:** every planner command passes a 10 ms `SCHED_FIFO` gate on QNX before it reaches the vehicle.
- **Five-state safety machine:** `NORMAL`, `DEGRADED`, `FAILSAFE`, `RECOVERY_LOCKOUT` and `INIT`, with a 1000 ms healthy hold before recovery and operator reset out of lockout.
- **Self-healing process tree:** `guardian` supervises `supervisor`, which supervises `safety_rm` and the unprivileged estimator. Crashes, hangs and stalls are detected and restarted within a bounded restart budget.
- **Hostile-input protocol:** CRC32, RFC 1982 sequence checks, freshness and range checks on every UDP frame.
- **Geofence:** 40 m radius and 30 m ceiling, with a 5 m re-entry margin before recovery.
- **Portable C11 core:** the same safety code compiles with `gcc` for host unit tests and with `qcc` for the target.
- **22-scenario fault suite:** scripted fault injection (`F01`-`F22`) and a target-clock measurement driver.
- **Ground control dashboard:** zero-build stdlib server with live schematic, command gate, flight map, real-time loop statistics, alarm banner and one-click fault bench.
- **PX4 SITL ready:** MAVLink v2 adapter for a closed loop with PX4 1.16.1 SIH.

## Safety State Machine Summary

| State | Meaning | Command Gate Behaviour |
|---|---|---|
| `INIT` | Startup; waiting for 1000 ms continuous healthy telemetry + worker | Rejects proposals (`HOLD` / `STATE`) |
| `NORMAL` | Telemetry fresh (<= 500 ms), worker alive & HB <= 250 ms, GPS >= 50, conf >= 60 | `PASS` or `CLAMP` to `10 m/s` H, `3 m/s` V, `1.5708 rad/s` yaw in `ng_decision_t` (`roll`/`pitch` > `2 * 0.5236 rad` rejected; checked/clamped internally in `ng_gate_check()`, not emitted in `ng_decision_t`) |
| `DEGRADED` | Healthy link/worker, but GPS < 50 or nav confidence < 60 (or recovering from `FAILSAFE`) | `PASS` or `CLAMP` to `2 m/s` H, `1 m/s` V, `0.7854 rad/s` yaw in `ng_decision_t` (`roll`/`pitch` > `2 * 0.2618 rad` rejected; checked/clamped internally in `ng_gate_check()`, not emitted in `ng_decision_t`) |
| `FAILSAFE` | Telemetry > 500 ms, HB > 250 ms, estimator `FAILED`, or worker dead | Rejects proposals; emits configured fallback (`HOLD`, `LAND`, `RTL` via `-f`) |
| `RECOVERY_LOCKOUT` | `>= 3` worker restarts within 60 s | Rejects proposals (`HOLD` / `LOCKOUT`); leaves only via operator reset to `FAILSAFE` |

`FAILSAFE` never transitions directly to `NORMAL`; it must hold healthy for 1000 ms to enter `DEGRADED`, and hold fully healthy for another 1000 ms to return to `NORMAL`. See [docs/SAFETY_MODEL.md](docs/SAFETY_MODEL.md).

## QNX-Specific Implementation

| QNX Feature | Component | API Calls |
|---|---|---|
| Resource Manager | `qnx/safety_rm/safety_rm.c` | `dispatch_create`, `resmgr_attach`, `iofunc_func_init`, `dispatch_block`, `dispatch_handler` |
| Native IPC & Pulses | `qnx/estimator/estimator.c`, `qnx/supervisor/supervisor.c`, `qnx/guardian/guardian.c`, `qnx/telemetry/telemetry_rx.c` | `name_attach`, `name_open`, `MsgReceive`, `MsgReply`, `MsgSend`, `MsgSendPulse`, `TimerTimeout` |
| Real-Time Loop & Timers | `qnx/safety_rm/safety_rm.c`, `estimator.c`, `supervisor.c`, `guardian.c` | `SCHED_FIFO`, `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET)`, `mlockall`, `clock_nanosleep(TIMER_ABSTIME)`, `timer_create(SIGEV_PULSE)` |
| Process Management | `qnx/supervisor/supervisor.c`, `qnx/guardian/guardian.c` | `posix_spawn`, `waitpid`, `kill` |
| Least Privilege | `qnx/estimator/estimator.c`, `qnx/supervisor/supervisor.c`, `qnx/guardian/guardian.c` | `procmgr_ability`, `setgid`, `setuid` |
| Structured Logging | All 5 QNX processes | `slog2_register`, `slog2f` |

Full source-to-artifact mapping is in [docs/QNX_EVIDENCE_MAP.md](docs/QNX_EVIDENCE_MAP.md).

## Repository layout

```
qnx/            QNX 8.0 target code (C11)
  common/         protocol, CRC32, shared types and limits
  telemetry/      telemetry_rx and packet validation
  safety_rm/      resource manager, 10 ms safety loop, command gate, state machine
  estimator/      unprivileged navigation estimator (uid 1000)
  supervisor/     process supervision and restart policy
  guardian/       top-level watchdog for supervisor
  tests/          host unit tests for the portable safety core
  build.sh        qcc build and one-call deploy
host/           host-side Python 3 (standard library only)
  dashboard/      ground control dashboard (HTTP + SSE)
  bridge/         UDP bridge to the target
  simulator/      deterministic UAV simulator
  sitl/           PX4 SITL MAVLink adapter
  tests/          fault runner, measurement driver, host tests
scripts/        run, demo, QEMU and PX4 helper scripts
artifacts/      on-target evidence: fault runs, traces, measurements
docs/           report, codelab, build guide, safety model, results
```

## Install & Build

### Host setup

```sh
./scripts/setup_host.sh
```

### QNX target build

Requires QNX SDP 8.0 (`qnxsdp-env.sh`). Builds all binaries for `aarch64le` and `x86_64` into `build/qnx/`:

```sh
./qnx/build.sh
# Or build and deploy aarch64le binaries + target scripts to /tmp on the Pi 5 (one ssh call):
./qnx/build.sh --deploy <target-host>
# Or deploy an existing build without recompiling:
./qnx/build.sh --deploy-only <target-host>
```

### Desktop app

Build the standalone Windows executable using `.venv\Scripts\python.exe`:

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

The single-file executable lands at `dist\NavGuard Ground Control.exe` (and can also be launched directly from source with `python app.py`, or `python app.py --headless` without a window).

On first launch, settings are written to `%APPDATA%\NavGuard\settings.json` with defaults:

- `target_host` (`"127.0.0.1"`): QNX target IP/hostname.
- `target_port` (`47910`): QNX target UDP port.
- `stand_in` (`true`): starts the in-process Python dev stand-in target; when `true`, the top bar displays the `DEV STAND-IN` chip (`DEV STAND-IN · not QNX`). Set to `false` when connecting to a real QNX target.
- `ui_port` (`8080`): local HTTP port for the dashboard UI.

When running as a frozen executable, recorded runs are saved under `Documents\NavGuard\runs`.

## Run

### Quick start (one command)

```sh
./scripts/demo.sh <target-host>
```

This builds and deploys the `aarch64le` binaries and target scripts in one SSH call, starts NavGuard on the target (you will be prompted for the `qnxuser` and `root` passwords), then launches the host dashboard at `http://127.0.0.1:8080/`. Use `--skip-build` to redeploy an existing build, `--host-planner` for PX4 SITL, or `--no-dashboard` to skip the dashboard.

### Manual steps

On the QNX target (as `root`, in `/tmp`):

```sh
./run_target.sh start
./run_target.sh status
```

On the host, start the dashboard pointing at the QNX target:

```sh
./scripts/run_demo.sh <target-host>
```

Then open `http://127.0.0.1:8080/`. To run closed-loop with PX4 SITL instead of the Python simulator, start the target with `./run_target.sh start-host-planner` and run `TARGET=<target-host>:47910 scripts/px4_sitl_run.sh` in WSL/Linux (then `./run_target.sh stop && ./run_target.sh start` to switch back). Full instructions are in [docs/BUILD_AND_RUN.md](docs/BUILD_AND_RUN.md) and [docs/CODELAB.md](docs/CODELAB.md).

## Testing

- **Host C unit tests (WSL `gcc`):** `make -C qnx/tests -f Makefile.host test`
- **Host Python tests:** `python -m unittest discover host/tests`
- **Target C unit tests (executed on QNX 8.0 Raspberry Pi 5):** recorded in [artifacts/target_tests/](artifacts/target_tests/):
  - [hello.txt](artifacts/target_tests/hello.txt): `EXIT=0`
  - [test_protocol.txt](artifacts/target_tests/test_protocol.txt): 58 checks, 0 failures
  - [test_validation.txt](artifacts/target_tests/test_validation.txt): 38 checks, 0 failures
  - [test_gate.txt](artifacts/target_tests/test_gate.txt): 53 checks, 0 failures
  - [test_state_machine.txt](artifacts/target_tests/test_state_machine.txt): 1140 checks, 0 failures
  - [test_safety_tick.txt](artifacts/target_tests/test_safety_tick.txt): 331 checks, 0 failures
  - [test_estimator.txt](artifacts/target_tests/test_estimator.txt): 46 checks, 0 failures
  - [test_restart_policy.txt](artifacts/target_tests/test_restart_policy.txt): 38 checks, 0 failures
- **Target access-control & CPU-affinity verification:** `scripts/target_authz_test.sh` recorded in [authz_and_affinity.txt](artifacts/target_tests/authz_and_affinity.txt) (6/6 `PASS`: `uid 1000` `EPERM` on `reset`, `timing-reset`, `telem`, `worker`, `hb`, and `root` reset accepted; `safety_rm` loop `50f` pinned to `cpu=3` of 4 and `sender_thread` `25f`).
- **Target `x86_64` verification (QEMU 6.2 TCG in WSL2, no KVM, 2 vCPU, 1 GB; `scripts/qemu_x86_64_run.sh` with `mkqnximage --type=qemu --arch=x86_64`):** recorded in [artifacts/target_tests/x86_64_qemu/](artifacts/target_tests/x86_64_qemu/):
  - All 7 target unit tests pass (1704 checks, 0 failures) in [unit_tests.txt](artifacts/target_tests/x86_64_qemu/unit_tests.txt).
  - Full 5-process tree runs with the same scheduling priorities as on the Pi 5 (`50f`/`25f` `safety_rm`, `30f` `telemetry_rx`, `22f` `guardian`, `20f` `supervisor`, `10r` `estimator`) in [target_info.txt](artifacts/target_tests/x86_64_qemu/target_info.txt).
  - Fault suite over QEMU UDP port forward (`127.0.0.1:47910`): `19/21` in [fault_run_qnx_x86_64_qemu.json](artifacts/target_tests/x86_64_qemu/fault_run_qnx_x86_64_qemu.json) and [fault_run.txt](artifacts/target_tests/x86_64_qemu/fault_run.txt). `F04` (`estimator_crash`) and `F14` (`worker_restart`) fail: the injected `estimator` `abort()` is delayed by `dumper` writing a core file under TCG emulation, so the 250 ms heartbeat check fires first and the island goes `FAILSAFE` with `HOLD` via `HB_STALE` instead of `WORKER_CRASH` (which those two scenarios require). Timing numbers under TCG emulation are not representative of real hardware.
- **Fault runner:**
  - Dev stand-in mode: `python -m host.tests.fault_runner`
  - Remote QNX mode: `python -m host.tests.fault_runner --target <target-host>:47910`
- **PX4 SITL closed-loop verification:** `PX4 Release 1.16.1 SIH quadx SITL` in WSL Ubuntu 22.04 <-> `host/sitl/px4_adapter.py` + `host/sitl/px4_demo.py` <-> QNX 8.0 Raspberry Pi 5 (`host-planner` mode) recorded **8/8 phases `PASS`** in [px4_sitl_run.txt](artifacts/target_tests/px4_sitl_run.txt) ([px4_sitl_run.json](artifacts/target_tests/px4_sitl_run.json)): arm + offboard, climb to `5.07 m`, `3 m/s` square (`751` `PASS`), `15 m/s` proposal clamped to `10.00 m/s` (`CLAMP(SPEED)`), `estimator_crash` -> `FAILSAFE` (`1.26 s`, `60` `HOLD` decisions) decelerating PX4 `3.09 -> 1.00 m/s` (first `0.5 m/s` drop after `0.401 s`), `DEGRADED` (`0.94 s`, decisions capped at `2.00 m/s`), automatic recovery to `NORMAL`, and land + auto-disarm.

## Fault Scenarios (F01-F22)

Latest on-target outcomes from [fault_run_qnx_pi5_run8.json](artifacts/target_tests/fault_run_qnx_pi5_run8.json) (`F01`-`F21`: 21/21 passed including `F19` `safety_rm_restart`, `F20` `worker_hang_restart`, and `F21` `safety_rm_stall`; historical runs in [run1](artifacts/target_tests/fault_run_qnx_pi5_run1.json), [run2](artifacts/target_tests/fault_run_qnx_pi5_run2.json), [run4](artifacts/target_tests/fault_run_qnx_pi5_run4.json), [run5](artifacts/target_tests/fault_run_qnx_pi5_run5.json), and [run7](artifacts/target_tests/fault_run_qnx_pi5_run7.json)). Full suite `F01`-`F22`: 22/22 passed in [fault_run_qnx_pi5_run9.json](artifacts/target_tests/fault_run_qnx_pi5_run9.json) (2026-12-12) and again in [fault_run_qnx_pi5_run10.json](artifacts/target_tests/fault_run_qnx_pi5_run10.json) (2026-12-15):

| ID | Scenario | Expected State / Action / Reason | On-Target Outcome |
|---|---|---|---|
| `F01` | `gps_degradation` | `DEGRADED` / `PASS\|CLAMP` / `GPS` | `pass` (`DEGRADED` / `CLAMP` / `GPS`) |
| `F02` | `telemetry_timeout` | `FAILSAFE` / `HOLD` / `TELEM_STALE` | `pass` |
| `F03` | `estimator_heartbeat_timeout` | `FAILSAFE` / `HOLD` / `HB_STALE` | `pass` |
| `F04` | `estimator_crash` | `FAILSAFE` / `HOLD` / `WORKER_CRASH` | `pass` |
| `F05` | `nan_command` | `NORMAL` / `HOLD` / `NONFINITE` | `pass` |
| `F06` | `infinity_command` | `NORMAL` / `HOLD` / `NONFINITE` | `pass` |
| `F07` | `extreme_velocity` | `NORMAL` / `CLAMP` / `SPEED` | `pass` |
| `F08` | `duplicate_telemetry` | `NORMAL` / `REJECT` / `DUPLICATE` | `pass` |
| `F09` | `out_of_order_telemetry` | `NORMAL` / `REJECT` / `OLD` | `pass` |
| `F10` | `stale_telemetry` | `NORMAL` / `REJECT` / `STALE` | `pass` |
| `F11` | `udp_link_interruption` | `FAILSAFE` / `HOLD` / `TELEM_STALE` | `pass` |
| `F12` | `repeated_worker_crashes` | `RECOVERY_LOCKOUT` / `HOLD` / `LOCKOUT` | `pass` |
| `F13` | `recovery_lockout` | `RECOVERY_LOCKOUT` / `HOLD` / `LOCKOUT` | `pass` |
| `F14` | `worker_restart` | `FAILSAFE` / `HOLD` / `WORKER_CRASH` | `pass` |
| `F15` | `invalid_protocol_version` | `ANY` / `REJECT` / `NG_E_VERSION` | `pass` |
| `F16` | `bad_crc` | `ANY` / `REJECT` / `NG_E_CRC` | `pass` |
| `F17` | `truncated_datagram` | `ANY` / `REJECT` / `NG_E_SHORT` | `pass` |
| `F18` | `duplicate_proposal` | `NORMAL` / `REJECT` / `DUPLICATE` | `pass` |
| `F19` | `safety_rm_restart` | `NORMAL` / `PASS\|CLAMP` / `NONE` | `pass` |
| `F20` | `worker_hang_restart` | `FAILSAFE` / `HOLD` / `HB_STALE` | `pass` |
| `F21` | `safety_rm_stall` | `NORMAL` / `PASS\|CLAMP` / `NONE` | `pass` |
| `F22` | `geofence_breach` | `FAILSAFE` / `HOLD` / `GEOFENCE` | `pass` |

## Results

Target-clock (`CLOCK_MONOTONIC`) loop timing and detection latency measurements are recorded in [docs/RESULTS.md](docs/RESULTS.md) (generated by `tools/make_results.py` from [artifacts/measurements/20261210T151910Z.json](artifacts/measurements/20261210T151910Z.json); 20 reps, 60 s windows):

- **Safety loop timing (`10 ms` nominal period):**
  - `baseline`: `6005` window ticks (`loop_seq` `37264` at end of window), `0` deadline misses, period `9999`–`10000 us`, max release lateness `872 us`, execution time `p99` `259 ns`, max `500 ns`.
  - `cpu_stress` (`cpu_hog` at `SCHED_RR` 10): `6005` window ticks (`loop_seq` `59597` at end of window), `0` deadline misses, period `9998`–`10001 us`, max release lateness `873 us`, execution time `p99` `260 ns`, max `870 ns`.
  - Execution time is reported in nanoseconds (and also in whole microseconds in `STATUS` for compatibility), making sub-microsecond execution visible. The `872-873 us` maximum release lateness in this recorded run was caused by timer wakeups aligned to the 1 ms system tick. The loop now uses a high-resolution POSIX timer (sub-tick `TIMER_TOLERANCE`, below the 1 ms tick; needs `PROCMGR_AID_HIGH_RESOLUTION_TIMER`, allowed for root by default) and waits on its signal so releases are not tick-aligned. Measured on the Pi 5 across five restarts and stress runs: worst-case release lateness `2-19 us` (latest 30 s runs on 2026-12-12: `6 us` baseline, `2 us` under CPU stress, `0` deadline misses); all observed wakeups were under `100 us`. Before (tick-aligned timer): a constant lateness between `141 us` and `895 us` depending on start phase. With the loop pinned to its own core, execution-time p99 fell from about 550 ns to about 260 ns and the max under `cpu_stress` from 2926 ns to 870 ns (previous measurement `20261210T144032Z`, unpinned).
- **Kernel trace (`tracelogger`, 2 s windows, ~200 activations each; [summary.txt](artifacts/target_tests/kernel_trace/summary.txt)):** activation period p50 `10000.0 us` (min `9997.9 us`, max `10001.3 us`), ready-to-running scheduling latency max `1.0 us` (`baseline`) and `1.1 us` (`cpu_stress`), loop body max `6.6 us` (`baseline`) and `3.0 us` (`cpu_stress`).
- **Detection latencies (`n = 20` per metric):**
  - `telemetry_loss`: `504.9 ms` p50 (`509.5 ms` max) in `baseline`; `504.2 ms` p50 (`508.3 ms` max) in `cpu_stress`.
  - `heartbeat_loss`: `251.0 ms` p50 (`260.0 ms` max) in `baseline`; `255.9 ms` p50 (`259.9 ms` max) in `cpu_stress`.
  - `worker_crash`: in `baseline`, `20/20` were detected via `WORKER_CRASH` (`9.5 ms` p50, `13.0 ms` max). Under equal-priority CPU load (`cpu_stress`), process teardown of the crashed worker runs at the worker's priority (`10`), so detection fell back to the heartbeat deadline (`HB_STALE` `20/20`, `245.3 ms` p50, `259.9 ms` max); the safety island still reached `FAILSAFE` in every repetition.
- **`safety_rm`, worker-hang, and `supervisor` crash/stall recovery:**
  - `F19` (`safety_rm_restart` in [fault_run_qnx_pi5_run8.json](artifacts/target_tests/fault_run_qnx_pi5_run8.json)): `supervisor` `SIGKILL`s `safety_rm`; new instance emitted `STATUS` after `226 ms` (target clock) and returned to `NORMAL` after `2233 ms` (historical `run7`: `218 ms` / `2259 ms`; `run5`: `252 ms` / `2231 ms`; manual external `SIGKILL` respawned `safety_rm` in `101 ms` and `estimator` reconnected `10 ms` later).
  - `F20` (`worker_hang_restart` in [fault_run_qnx_pi5_run8.json](artifacts/target_tests/fault_run_qnx_pi5_run8.json)): hung worker stops heartbeating (`estimator_startup_hang`), triggering `HB_STALE` in `253 ms`, `supervisor` `SIGKILL` + respawn (`restarts` `0 -> 1`, first healthy `STATUS` at `731.3 ms` target clock), and recovery to `NORMAL` after `2.5 s` (`2470 ms`; historical `run7`: `254 ms`, `794.2 ms`, `2480 ms`).
  - `F21` (`safety_rm_stall` in [fault_run_qnx_pi5_run8.json](artifacts/target_tests/fault_run_qnx_pi5_run8.json)): `supervisor` `SIGSTOP`s `safety_rm`, stall detection kills and respawns it; stall to new instance was `496 ms` (target clock, `status_gap` `378 ms`), returning to `NORMAL` after `2.5 s` (`2531 ms`).
- `F22` (`geofence_breach` in [fault_run_qnx_pi5_run9.json](artifacts/target_tests/fault_run_qnx_pi5_run9.json)): host sends telemetry 60 m north of home for ~2 s; `safety_rm` enters `FAILSAFE`/`HOLD`/`GEOFENCE` (detect `62 ms` in the suite run, `42 ms` in a single run), then recovers to `DEGRADED` after `3.0 s` and `NORMAL` after a further `1.0 s` (`4.0 s` total) once the vehicle is back inside the fence by the 5 m margin for the normal 1000 ms hold.
  - `guardian` supervisor kill ([guardian_supervisor_kill.txt](artifacts/target_tests/guardian_supervisor_kill.txt)): after `slay -s KILL supervisor`, `guardian` respawned `supervisor` in `249 ms`; the new `supervisor` adopted the running `safety_rm` and replaced the orphaned `estimator` with `restarts=0`.

## Limitations

- Software demonstrator verified against a deterministic Python UAV simulator and PX4 Release 1.16.1 SIH quadx SITL (using SIH physics, with a scripted host planner sequence in `host/sitl/px4_demo.py` rather than an ML model); not tested on a physical aircraft and not certified for flight.
- In the PX4 SITL closed-loop run, `HOLD` was executed by the PX4 flight stack in SITL; `LAND` and `RTL` are mapped to `MAV_CMD_NAV_LAND` and `MAV_CMD_NAV_RETURN_TO_LAUNCH` in `host/sitl/px4_adapter.py` but were not exercised as failsafe fallbacks in this run.
- Primary hardware verification is on a single Raspberry Pi 5 (8 GB, `aarch64le`) QNX 8.0 target; `x86_64` binaries were also executed on QNX 8.0 `x86_64` under QEMU 6.2 TCG (WSL2, no KVM, 2 vCPU, 1 GB), where 7/7 unit tests pass (1704 checks) and the full process tree runs with matching priorities, while the fault suite scores `19/21` (`F04` and `F14` fail because `dumper` core-file writing under emulation delays `estimator` `abort()`, so the 250 ms heartbeat check triggers `FAILSAFE` via `HB_STALE` before `WORKER_CRASH`; timing numbers under TCG emulation are not representative of real hardware).
- No QNX-vs-Linux performance comparison was conducted.
- Prebuilt Pi 5 IFS boots with a read-only root filesystem and RAM-backed `/tmp` (`/dev/shmem`).

## Documentation

- [docs/SUBMISSION_REPORT.md](docs/SUBMISSION_REPORT.md) — judge-facing report: block diagrams, flowcharts, state machine, QNX evidence and results.
- [docs/RELATED_WORK.md](docs/RELATED_WORK.md) — run-time assurance role mapping (Simplex, ASTM F3269) and failsafe timing defaults.
- [docs/VIDEO_SHOTLIST.md](docs/VIDEO_SHOTLIST.md) — demo video shot list and commands.

## Licence

MIT License — see [LICENSE](LICENSE).
