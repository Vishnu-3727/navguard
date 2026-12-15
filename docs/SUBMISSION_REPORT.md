# NavGuard: QNX 8.0 Real-Time Safety Island for Autonomous UAVs

**QNX Global Hackathon 2026 submission report.** This document explains what NavGuard does, how it is built on QNX Neutrino 8.0, and where reviewers can verify each claim in this repository.

| Item | Value |
|---|---|
| Category | Robotics & Medical |
| Repository | https://github.com/Vishnu-3727/navguard |
| Demo video (under 3 min, public on YouTube) | `<video-url>` |
| Codelab (Best Codelab / Tutorial bonus) | [docs/CODELAB.md](CODELAB.md) |
| QNX version | QNX Neutrino 8.0 (SDP 8.0, verified with 8.0.6) |
| Primary target | Raspberry Pi 5, `aarch64le`, BSP `com.qnx.qnx800.bsp.hw.raspberrypi_bcm2712_rpi5` |
| Secondary target | QNX 8.0 `x86_64` under QEMU 6.2 |
| Toolchain | `qcc` (GCC 12.2.0), C11, `-Wall -Wextra -Werror -O2` |
| Host suite | Python 3 (stdlib only), HTML5/CSS/JS dashboard, PX4 SITL 1.16.1 adapter |
| Licence | MIT ([LICENSE](../LICENSE)) |

> NavGuard is a software safety demonstrator. It is not a certified flight controller and has not been flown on a physical aircraft.

---

## 1. Problem and solution

| | |
|---|---|
| **Problem** | Autonomy and AI planners on UAVs can hang, crash, read stale sensor data, or output `NaN`, `Inf` or extreme commands. If the safety checks run inside the same process or wait on the planner, one planner bug can take the aircraft into an unsafe state. |
| **Solution** | NavGuard puts an independent safety island on QNX 8.0 between the planner and the vehicle. The planner only *proposes* commands. A 10 ms `SCHED_FIFO` loop in a separate, privileged process decides what is allowed, based on telemetry freshness, planner health, geofence and a state-dependent speed envelope. The loop never blocks on the planner, the network or logging. |
| **Pattern** | Run-time assurance (Simplex style): untrusted complex controller, trusted simple monitor, verified fallback (`HOLD`, `LAND`, `RTL`). |
| **Why QNX** | Process isolation by the microkernel, strict priority preemption, a resource manager as the only write path into safety state, native message passing and pulses for supervision, `procmgr_ability` for least privilege, and kernel tracing to prove the timing. |

---

## 2. System block diagram

```mermaid
flowchart LR
    subgraph HOST["Host PC: Windows / WSL, Python 3 stdlib"]
        SIM["UAV simulator<br/>host/simulator/drone_sim.py"]
        PX4["PX4 SITL 1.16.1<br/>host/sitl/px4_adapter.py<br/>MAVLink v2 UDP 14540 / 14580"]
        FR["Fault runner F01 to F22<br/>host/tests/fault_runner.py"]
        BR["UDP bridge<br/>host/bridge/qnx_bridge.py"]
        GCS["Ground Control dashboard<br/>HTTP + SSE on :8080"]
    end

    subgraph TGT["QNX Neutrino 8.0 on Raspberry Pi 5 (aarch64le)"]
        RX["telemetry_rx<br/>SCHED_FIFO 30<br/>validates every frame"]
        RM["safety_rm<br/>resource manager /dev/navguard/control<br/>10 ms loop SCHED_FIFO 50 on CPU 3"]
        EST["estimator = untrusted planner<br/>uid 1000, SCHED_RR 10"]
        SUP["supervisor<br/>SCHED_FIFO 20"]
        GRD["guardian<br/>SCHED_FIFO 22"]
    end

    SIM --> BR
    FR --> BR
    PX4 --> BR
    BR -- "UDP 47910<br/>telemetry, proposals, fault commands" --> RX
    RX -- "devctl SET_TELEMETRY<br/>write proposal" --> RM
    EST -- "write proposal<br/>devctl HEARTBEAT" --> RM
    RM -- "UDP 47911<br/>DECISION + STATUS" --> BR
    BR --> GCS
    SUP -- "spawn, reap, kill" --> RM
    SUP -- "spawn, reap, kill" --> EST
    EST -- "pulse HEARTBEAT" --> SUP
    SUP -- "pulse GUARDIAN_HB" --> GRD
    GRD -- "spawn, reap, kill" --> SUP
    RX -- "MsgSend fault IPC" --> EST
```

| Block | Runs on | Role | Source |
|---|---|---|---|
| `telemetry_rx` | QNX | Owns UDP `47910`. Checks framing, CRC32, sequence, sender timestamp and ranges, then pushes data into `safety_rm`. | `qnx/telemetry/` |
| `safety_rm` | QNX | Resource manager `/dev/navguard/control`. Runs the state machine and command gate every 10 ms. Sends `DECISION` and `STATUS` on UDP `47911`. | `qnx/safety_rm/` |
| `estimator` | QNX | Stand-in for an untrusted AI/navigation planner. Proposes velocities, sends heartbeats. Runs unprivileged. | `qnx/estimator/` |
| `supervisor` | QNX | Starts and restarts `safety_rm` and `estimator`, detects crashes, hangs and stalls, enforces the restart budget and lockout. | `qnx/supervisor/` |
| `guardian` | QNX | Top-level watchdog: starts and restarts `supervisor`. No network input and no control authority. | `qnx/guardian/` |
| Simulator, bridge, dashboard, fault runner, PX4 adapter | Host | Drive the target, display state and inject faults. Never part of the safety decision. | `host/` |

---

## 3. Process tree, priorities and privileges

```mermaid
flowchart TD
    WDT["Board watchdog (wdtkick)<br/>last resort"] -.-> GRD
    GRD["guardian<br/>root, SCHED_FIFO 22"] --> SUP["supervisor<br/>root, SCHED_FIFO 20"]
    SUP --> RM["safety_rm<br/>root, mlockall"]
    SUP --> EST["estimator<br/>uid/gid 1000, SCHED_RR 10"]
    SUP -.-> HOG["cpu_hog (stress test only)<br/>4 threads, SCHED_RR 10"]
    RM --> T1["safety_loop_thread<br/>SCHED_FIFO 50, pinned to CPU 3"]
    RM --> T2["sender_thread<br/>SCHED_FIFO 25, every 20 ms"]
    RM --> T3["main: dispatch_block<br/>serves read / write / devctl"]
    RX["telemetry_rx<br/>root, rx_thread SCHED_FIFO 30<br/>started beside the tree"]
```

| Thread | Policy, priority | Why this priority |
|---|---|---|
| `safety_rm` `safety_loop_thread` | `SCHED_FIFO` 50, CPU 3 of 4 | Highest. Nothing in NavGuard can preempt the safety decision. |
| `telemetry_rx` `rx_thread` | `SCHED_FIFO` 30 | Fresh telemetry matters more than outputs or supervision. |
| `safety_rm` `sender_thread` | `SCHED_FIFO` 25 | Network I/O and `slog2` are moved out of the loop. |
| `guardian` | `SCHED_FIFO` 22 | Must run even if `supervisor` spins. |
| `supervisor` | `SCHED_FIFO` 20 (floats by QNX priority inheritance) | Above any planner load. |
| `estimator`, `cpu_hog` | `SCHED_RR` 10 | Untrusted or stress load, always lowest. |

Verified live on the Pi 5 with `pidin`: [pidin_priorities.txt](../artifacts/target_tests/pidin_priorities.txt), [authz_and_affinity.txt](../artifacts/target_tests/authz_and_affinity.txt).

---

## 4. What happens every 10 ms

```mermaid
flowchart TD
    A["Wait for high-resolution POSIX timer<br/>timer_create CLOCK_MONOTONIC + sigwaitinfo<br/>fallback: clock_nanosleep TIMER_ABSTIME"] --> B["Read lock-free seqlock snapshots<br/>telemetry, heartbeat, worker, proposal"]
    B --> C["Compute ages<br/>telemetry, heartbeat, proposal"]
    C --> D["ng_sm_step: update safety state"]
    D --> E{"Current state?"}
    E -- "INIT" --> H1["HOLD, reason STATE"]
    E -- "FAILSAFE" --> H2["Configured fallback<br/>HOLD, LAND or RTL"]
    E -- "RECOVERY_LOCKOUT" --> H3["HOLD, reason LOCKOUT"]
    E -- "NORMAL or DEGRADED" --> F{"Proposal present and<br/>younger than 100 ms?"}
    F -- "no" --> H4["HOLD, reason STALE_PROPOSAL"]
    F -- "yes" --> G["ng_gate_check<br/>PASS, CLAMP or HOLD"]
    H1 --> O
    H2 --> O
    H3 --> O
    H4 --> O
    G --> O["Publish decision to output slot<br/>push changes into SPSC ring"]
    O --> P["Record timing: period, lateness,<br/>execution time, deadline miss"]
    P --> A
    O -. "drained every 20 ms by sender_thread" .-> S["UDP 47911 DECISION / STATUS<br/>slog2f"]
```

Key design point: the loop only reads single-writer seqlock slots (`qnx/safety_rm/ng_seqlock.h`, at most 8 retries, then it keeps the previous snapshot). It takes no mutex, does no network I/O and does no logging, so it can never wait on the planner.

The decision logic (`state_machine.c`, `command_gate.c`, `safety_tick.c`) is portable C11 with no OS calls, so the same code is unit-tested on the host and on QNX.

---

## 5. Safety state machine

```mermaid
stateDiagram-v2
    [*] --> INIT
    state "Operating (any state except lockout)" as OP {
        INIT --> NORMAL: healthy for 1000 ms
        NORMAL --> DEGRADED: GPS below 50 or confidence below 60
        DEGRADED --> NORMAL: fully healthy for 1000 ms
        INIT --> FAILSAFE: hard fault
        NORMAL --> FAILSAFE: hard fault
        DEGRADED --> FAILSAFE: hard fault
        FAILSAFE --> DEGRADED: healthy for 1000 ms
    }
    OP --> RECOVERY_LOCKOUT: 3 worker restarts in 60 s
    RECOVERY_LOCKOUT --> FAILSAFE: operator reset with fresh health
```

**Hard faults**, checked on every tick in any state except lockout: telemetry older than 500 ms, heartbeat older than 250 ms, estimator reports `FAILED`, worker process dead, or geofence breach (over 40 m from home, over 30 m altitude, or non-finite position).

| State | Meaning | Output |
|---|---|---|
| `INIT` | Waiting for 1000 ms of continuous healthy input | `HOLD` |
| `NORMAL` | Everything healthy, GPS at least 50, confidence at least 60 | `PASS` or `CLAMP` to 10 m/s horizontal, 3 m/s vertical, 1.5708 rad/s yaw |
| `DEGRADED` | Link and worker healthy but GPS or confidence low, or recovering from `FAILSAFE` | `PASS` or `CLAMP` to 2 m/s, 1 m/s, 0.7854 rad/s |
| `FAILSAFE` | A hard fault is active | Configured fallback (`-f hold`, `land` or `rtl`) |
| `RECOVERY_LOCKOUT` | 3 worker restarts within 60 s | `HOLD` until an operator reset |

Rules that matter for safety:

- `FAILSAFE` never jumps straight to `NORMAL`. It must pass through `DEGRADED`, with a 1000 ms healthy hold at each step. One bad sample restarts the timer.
- After a geofence breach, recovery also needs the vehicle back inside by a 5 m margin (35 m radius, 25 m altitude).
- Operator reset leaves lockout only when telemetry and heartbeat are fresh and the worker is alive, and it goes to `FAILSAFE`, not `NORMAL`.

Thresholds: `qnx/common/ng_config.h`. Full transition table: [SAFETY_MODEL.md](SAFETY_MODEL.md).

---

## 6. Command gate

```mermaid
flowchart TD
    P["Proposal: vx, vy, vz, yaw_rate, roll, pitch"] --> N{"Any NaN or Inf?"}
    N -- "yes" --> R1["HOLD, reason NONFINITE"]
    N -- "no" --> S{"State is NORMAL or DEGRADED?"}
    S -- "no" --> R2["HOLD, reason STATE"]
    S -- "yes" --> A{"Roll or pitch over<br/>2 x attitude limit?"}
    A -- "yes" --> R3["HOLD, reason ATTITUDE"]
    A -- "no" --> L{"Any axis over the<br/>state limit?"}
    L -- "yes" --> C["CLAMP: scale horizontal speed keeping direction,<br/>clamp vz and yaw rate<br/>reason SPEED, YAW or ATTITUDE"]
    L -- "no" --> OK["PASS unchanged"]
```

| Limit | `NORMAL` | `DEGRADED` |
|---|---|---|
| Horizontal speed | 10.0 m/s | 2.0 m/s |
| Vertical speed | 3.0 m/s | 1.0 m/s |
| Yaw rate | 1.5708 rad/s | 0.7854 rad/s |
| Roll / pitch | 0.5236 rad | 0.2618 rad |

Source: `qnx/safety_rm/command_gate.c` (`ng_gate_check`). Proven on PX4 SITL: a 15 m/s proposal was clamped to 10.00 m/s ([px4_sitl_run.txt](../artifacts/target_tests/px4_sitl_run.txt)).

---

## 7. Telemetry validation pipeline

Every UDP frame from the host is treated as untrusted. A rejected frame never reaches the safety state.

```mermaid
flowchart LR
    U["UDP datagram<br/>port 47910"] --> D["ng_decode header<br/>length, magic, version,<br/>type, payload length, CRC32"]
    D -- "fail" --> X1["reject: SHORT, MAGIC,<br/>VERSION, TYPE, LEN, CRC"]
    D --> F["Sender timestamp freshness"]
    F -- "too old" --> X2["reject: STALE"]
    F --> Q["Sequence check<br/>RFC 1982 serial arithmetic"]
    Q -- "repeat / older" --> X3["reject: DUPLICATE / OLD"]
    Q --> R["Payload decode +<br/>finite and range checks"]
    R -- "fail" --> X4["reject: NONFINITE / RANGE"]
    R --> W["devctl SET_TELEMETRY<br/>safety_rm re-checks ranges, EINVAL if bad"]
    W --> SL["g_telem_slot<br/>read by the 10 ms loop"]
```

Source: `qnx/telemetry/telemetry_rx.c`, `qnx/telemetry/packet_validation.c`, `qnx/common/ng_protocol.c`. Wire format: [protocol/protocol.md](../protocol/protocol.md). Faults `F08` to `F10` and `F15` to `F18` exercise each reject path on the target.

---

## 8. Supervision and recovery

### 8.1 Who watches whom

```mermaid
flowchart LR
    GRD["guardian"] -- "no GUARDIAN_HB pulse for 500 ms: SIGKILL<br/>any exit: respawn after 200 ms<br/>cap 5 per 60 s" --> SUP["supervisor"]
    SUP -- "loop_seq frozen 200 ms: SIGKILL<br/>any exit: respawn after 100 ms<br/>cap 5 per 60 s" --> RM["safety_rm"]
    SUP -- "no heartbeat 400 ms: SIGKILL<br/>crash: respawn<br/>3 restarts in 60 s: lockout" --> EST["estimator"]
    RM -- "heartbeat older than 250 ms<br/>or worker dead: FAILSAFE" --> EST
```

| Failure | Detected by | Mechanism | Measured on Pi 5 |
|---|---|---|---|
| Planner crashes | `supervisor` reaper + `safety_rm` | `waitpid`, pulse `CHILD_EXIT`, `devctl SET_WORKER` | `WORKER_CRASH` in 9.5 ms p50, 13.0 ms max (n = 20) |
| Planner hangs | `safety_rm`, then `supervisor` | Heartbeat age, then `SIGKILL` and respawn | `HB_STALE` in 251.0 ms p50, 260.0 ms max |
| Telemetry link lost | `safety_rm` | Telemetry age over 500 ms | 504.9 ms p50, 509.5 ms max |
| `safety_rm` killed | `supervisor` | `waitpid`, respawn after 100 ms | `F19`: new `STATUS` in 226 ms |
| `safety_rm` frozen | `supervisor` | `NG_DCMD_GET_STATUS` poll, frozen `loop_seq` | `F21`: replaced in 496 ms |
| `supervisor` killed | `guardian` | `waitpid`, respawn, adopt running `safety_rm` | Respawned in 249 ms, `safety_rm` kept running |

### 8.2 Example: planner crash, end to end

```mermaid
sequenceDiagram
    participant EST as estimator (planner)
    participant SUP as supervisor
    participant RM as safety_rm loop
    participant HOST as Host / PX4
    EST->>RM: proposals + heartbeat every 20 ms
    RM->>HOST: DECISION PASS or CLAMP (NORMAL)
    Note over EST: crash (abort)
    SUP->>SUP: reaper waitpid, pulse CHILD_EXIT
    SUP->>RM: devctl SET_WORKER alive=0
    RM->>RM: next tick: FAILSAFE, WORKER_CRASH
    RM->>HOST: DECISION HOLD (fallback)
    SUP->>EST: posix_spawn new estimator
    EST->>RM: fresh heartbeat
    RM->>RM: 1000 ms healthy: DEGRADED (2 m/s cap)
    RM->>RM: 1000 ms fully healthy: NORMAL
    RM->>HOST: DECISION PASS or CLAMP
```

On real PX4 SITL this sequence held the vehicle in `FAILSAFE` for 1.26 s with `HOLD`, slowing it from 3.09 to 1.00 m/s, then capped it at 2.00 m/s in `DEGRADED` for 0.94 s before returning to `NORMAL` ([px4_sitl_run.txt](../artifacts/target_tests/px4_sitl_run.txt)).

---

## 9. Trust boundaries and least privilege

```mermaid
flowchart LR
    subgraph UNTRUSTED["Untrusted"]
        H["Host UDP packets"]
        E["estimator<br/>uid 1000"]
    end
    subgraph TRUSTED["Trusted, root"]
        RX["telemetry_rx"]
        RM["safety_rm"]
        SUP["supervisor"]
        GRD["guardian"]
    end
    H -- "frame validation" --> RX
    RX -- "devctl, euid 0 checked" --> RM
    E -- "write proposal: always gated<br/>heartbeat: registered pid only" --> RM
    E -. "state-changing devctl:<br/>EPERM" .-x RM
    SUP -- "devctl SET_WORKER, euid 0" --> RM
    GRD -- "spawns and watches" --> SUP
```

| Control | QNX mechanism | Evidence |
|---|---|---|
| Planner runs unprivileged | `procmgr_ability` then `setgid(1000)`, `setuid(1000)`. Keeps only `PUBLIC_CHANNEL` and locked `CONNECTION`. | `estimator` at uid 1000 in [pidin_priorities.txt](../artifacts/target_tests/pidin_priorities.txt) |
| Only root can change safety state | `ConnectClientInfo` on every `devctl` and IPC command, `euid != 0` returns `EPERM` | 6/6 PASS in [authz_and_affinity.txt](../artifacts/target_tests/authz_and_affinity.txt) |
| Heartbeat cannot be spoofed | `NG_DCMD_HEARTBEAT` accepted only from the registered worker pid | Same file, `uid1000_hb_eperm` |
| Supervisors cannot be misused | `guardian` and `supervisor` deny and lock `FORK`, `IO`, `CHROOT`, `REBOOT`, `POWER` | `drop_privileges` in `qnx/guardian/guardian.c`, `qnx/supervisor/supervisor.c` |
| Device node | `/dev/navguard/control` is `root:1000`, mode `0660` | [ARCHITECTURE.md](ARCHITECTURE.md) |

---

## 10. QNX technologies used and where to verify them

| QNX feature | Where in code | On-target evidence (`artifacts/target_tests/`) |
|---|---|---|
| Resource manager `/dev/navguard/control` (`read`, `write`, `devctl`) | `qnx/safety_rm/safety_rm.c`: `io_read`, `io_write`, `io_devctl` | All 22 faults in `fault_run_qnx_pi5_run9.json` go through it |
| Native message passing and pulses | `name_attach`, `MsgSend` + `TimerTimeout`, `MsgSendPulse` in `estimator.c`, `supervisor.c`, `guardian.c`, `telemetry_rx.c` | `guardian_supervisor_kill.txt`, `slog2_navguard.txt` |
| High-resolution POSIX timer, absolute periodic wake | `safety_rm.c`: `safety_loop_thread` (`TIMER_TOLERANCE`, `sigwaitinfo`) | Worst-case lateness 2 to 19 µs, 0 misses ([RESULTS.md](RESULTS.md)) |
| `SCHED_FIFO` / `SCHED_RR` priorities, `mlockall` | All five processes | `pidin_priorities.txt` |
| CPU affinity | `ThreadCtl(_NTO_TCTL_RUNMASK_GET_AND_SET)` | Loop on `cpu=3` of 4 in `authz_and_affinity.txt` |
| Process management | `posix_spawn`, `waitpid`, `kill` in `supervisor.c`, `guardian.c` | Faults `F03`, `F04`, `F12` to `F14`, `F19` to `F21` |
| Least privilege | `procmgr_ability`, `setuid`, `ConnectClientInfo` | `privilege_checks.txt`, `authz_and_affinity.txt` |
| Kernel event tracing | `tracelogger`, `traceprinter`, `tools/trace_summary.py` | `kernel_trace/summary.txt` |
| Structured logging | `slog2_register`, `slog2f` in all five processes | `slog2_navguard.txt` |
| QNX 8.0 on hardware | `uname`: `QNX localhost 8.0.0 ... RaspberryPi5 aarch64le` | `hello.txt` |

Function-level map: [QNX_EVIDENCE_MAP.md](QNX_EVIDENCE_MAP.md).

---

## 11. Verified results

All timing is measured on the target's `CLOCK_MONOTONIC`. Host and target clocks are never compared.

### 11.1 Real-time behaviour

| Metric | Baseline | Under CPU stress |
|---|---|---|
| Loop period (nominal 10 ms) | 9999 to 10000 µs | 9998 to 10001 µs |
| Deadline misses | 0 | 0 |
| Worst-case release lateness (high-resolution timer) | 2 to 19 µs across five restarts and stress runs | same |
| Loop execution time, p99 / max | 259 ns / 500 ns | 260 ns / 870 ns |
| Kernel trace: scheduling latency max | 1.0 µs | 1.1 µs |
| Kernel trace: loop body max | 6.6 µs | 3.0 µs |

### 11.2 Fault suite on the Raspberry Pi 5: 22 of 22 pass

| ID | Fault | Expected result | ID | Fault | Expected result |
|---|---|---|---|---|---|
| F01 | GPS degradation | `DEGRADED` / `GPS` | F12 | Repeated worker crashes | `RECOVERY_LOCKOUT` |
| F02 | Telemetry timeout | `FAILSAFE` / `TELEM_STALE` | F13 | Recovery lockout | `RECOVERY_LOCKOUT` |
| F03 | Heartbeat timeout | `FAILSAFE` / `HB_STALE` | F14 | Worker restart | `FAILSAFE` / `WORKER_CRASH` |
| F04 | Estimator crash | `FAILSAFE` / `WORKER_CRASH` | F15 | Wrong protocol version | reject `VERSION` |
| F05 | `NaN` command | `HOLD` / `NONFINITE` | F16 | Bad CRC | reject `CRC` |
| F06 | `Inf` command | `HOLD` / `NONFINITE` | F17 | Truncated datagram | reject `SHORT` |
| F07 | Extreme velocity | `CLAMP` / `SPEED` | F18 | Duplicate proposal | reject `DUPLICATE` |
| F08 | Duplicate telemetry | reject `DUPLICATE` | F19 | `safety_rm` killed | respawn, back to `NORMAL` |
| F09 | Out-of-order telemetry | reject `OLD` | F20 | Worker hang | `FAILSAFE` / `HB_STALE`, respawn |
| F10 | Stale telemetry | reject `STALE` | F21 | `safety_rm` frozen | stall kill, respawn |
| F11 | UDP link loss | `FAILSAFE` / `TELEM_STALE` | F22 | Geofence breach | `FAILSAFE` / `GEOFENCE`, detected in 42 to 62 ms, `NORMAL` after 4.0 s |

Record: [fault_run_qnx_pi5_run9.json](../artifacts/target_tests/fault_run_qnx_pi5_run9.json).

### 11.3 Other verification

| Check | Result | Record |
|---|---|---|
| PX4 SITL 1.16.1 closed loop against the Pi 5 | 8 of 8 phases pass | `px4_sitl_run.txt` |
| C unit tests on QNX Pi 5 | 7 binaries, 1704 checks, 0 failures | `test_*.txt` |
| C unit tests on QNX `x86_64` (QEMU) | 7 binaries, 1704 checks, 0 failures | `x86_64_qemu/unit_tests.txt` |
| C unit tests on host (`gcc`) | 8 binaries, 2264 checks, 0 failures | `make -C qnx/tests -f Makefile.host test` |
| Python host tests | 116 pass (1 skipped) | `python -m unittest discover host/tests` |
| Access-control suite on target | 6 of 6 pass | `authz_and_affinity.txt` |
| Clean-clone rebuild | 30 binaries (15 per architecture) | `clean_clone_rebuild.txt` |

---

## 12. Build and run

```mermaid
flowchart LR
    A["Source SDP 8.0 env<br/>source ~/qnx800/qnxsdp-env.sh"] --> B["./qnx/build.sh<br/>qcc, -Werror<br/>aarch64le + x86_64"]
    B --> C["./qnx/build.sh --deploy target-host<br/>copies binaries and scripts to /tmp"]
    C --> D["On target: ./run_target.sh start<br/>guardian, supervisor,<br/>safety_rm, estimator, telemetry_rx"]
    D --> E["Host dashboard<br/>./scripts/run_demo.sh target-host"]
    E --> F["Inject faults from dashboard<br/>or host.tests.fault_runner"]
```

| Step | Command | Details |
|---|---|---|
| One-command demo | `./scripts/demo.sh <target-host>` | Builds, deploys, starts the target and opens the dashboard |
| Build | `source ~/qnx800/qnxsdp-env.sh && ./qnx/build.sh` | [BUILD_AND_RUN.md](BUILD_AND_RUN.md) §2 |
| Deploy | `./qnx/build.sh --deploy <target-host>` | §2 |
| Run on target | `./run_target.sh start` (in `/tmp` on the Pi 5) | §3 |
| Dashboard | `python -m host.dashboard.server --target <target-host>:47910 --port 8080` | §4 |
| Fault suite | `python -m host.tests.fault_runner --target <target-host>:47910` | §5 |
| PX4 SITL | `scripts/px4_sitl_run.sh` | §6 |
| QEMU `x86_64` | `scripts/qemu_x86_64_run.sh` | §7 |

Step-by-step tutorial from flashing the Pi 5 to fault injection: [CODELAB.md](CODELAB.md).

---

## 13. How NavGuard meets the judging criteria

| Criterion | What NavGuard offers | Proof |
|---|---|---|
| Technological implementation | Five cooperating QNX processes using a resource manager, native IPC, pulses, high-resolution timers, CPU pinning, `procmgr_ability` and kernel tracing. Builds with `-Werror` for two architectures. | Sections 2 to 10, [QNX_EVIDENCE_MAP.md](QNX_EVIDENCE_MAP.md) |
| Design | Complete loop: QNX safety island, Ground Control dashboard with live state, alarms and 13 fault buttons, simulator and real PX4 flight stack, one-command demo. | Sections 2, 12, `host/dashboard/` |
| Potential impact | Lets teams update fast-moving autonomy or ML planners while fallback authority stays in a small, testable C11 core. Fits BVLOS delivery, inspection and mapping drones. | Sections 1, 8 |
| Innovation | Three-level supervision (`guardian`, `supervisor`, `safety_rm`) where a restarted supervisor adopts the running safety island. Zero-blocking loop with seqlocks and an SPSC ring. Quarantine respawn in lockout so health is fresh before an operator reset. | Sections 4, 5, 8 |

---

## 14. Submission requirements checklist

| Devpost requirement | Where it is met |
|---|---|
| Public repository with source, assets and build/run instructions | https://github.com/Vishnu-3727/navguard: `qnx/`, `host/`, `scripts/`, `docs/` |
| Shows it really builds for and runs on QNX 8.0 | Section 10 and `artifacts/target_tests/` |
| Open-source licence in the About section | MIT, [LICENSE](../LICENSE) |
| Text description of features | This report and [DEVPOST_SUBMISSION.md](DEVPOST_SUBMISSION.md) |
| Demo video under 3 minutes on the device | `<video-url>` |
| QNX version, target and toolchain | Header table and [BUILD_AND_RUN.md](BUILD_AND_RUN.md) |
| One category | Robotics & Medical |
| Codelab URL (bonus) | https://github.com/Vishnu-3727/navguard/blob/main/docs/CODELAB.md |

---

## 15. Limitations

- Verified against a Python simulator and PX4 SITL with SIH physics. Not flown on a real aircraft and not certified.
- In PX4 SITL only the `HOLD` fallback was exercised. `LAND` and `RTL` are mapped to MAVLink commands in `host/sitl/px4_adapter.py` but were not triggered as fallbacks in the recorded run.
- The PX4 run uses a scripted host planner (`host/sitl/px4_demo.py`), not an ML model.
- One Raspberry Pi 5 target. Under QEMU `x86_64` (software emulation) the fault suite scored 19 of 21: `F04` and `F14` hit the heartbeat timeout first because core-dump writing slows the crash. Emulated timing is not representative of hardware.
- `guardian` is the last software single point of failure. The board watchdog is the backstop. QNX HAM is not used.
- Measured maxima are empirical, not proven worst-case bounds. No QNX versus Linux comparison was made.
