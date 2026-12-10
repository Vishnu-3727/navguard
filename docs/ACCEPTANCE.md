# NavGuard Acceptance Checklist

Status definitions: `PASS` (verified by execution with artifact cited), `PARTIAL`, `FAIL`, or `BLOCKED`. Source code existing alone is never `PASS`.

| Category | Requirement | Status | Evidence / Notes |
|---|---|---|---|
| **A. Environment** | QNX 8.0 identified | `PASS` | [ENVIRONMENT_AUDIT.md](ENVIRONMENT_AUDIT.md) (`QNX SDP 8.0.6`, Pi 5 BSP `0.5.0 build 738`) |
| **A. Environment** | Target booted | `PASS` | [hello.txt](../artifacts/target_tests/hello.txt) (`QNX localhost 8.0.0 2026/10/30-09:09:47EDT RaspberryPi5 aarch64le`) |
| **A. Environment** | Toolchain verified | `PASS` | `qcc` (`aarch64le`) verified by [hello.txt](../artifacts/target_tests/hello.txt); `x86_64` execution `NOT VERIFIED` (no QEMU) |
| **B. QNX** | Native executable compiled and runs on QNX 8.0 | `PASS` | [hello.txt](../artifacts/target_tests/hello.txt), [test_protocol.txt](../artifacts/target_tests/test_protocol.txt), [test_validation.txt](../artifacts/target_tests/test_validation.txt), [test_gate.txt](../artifacts/target_tests/test_gate.txt), [test_state_machine.txt](../artifacts/target_tests/test_state_machine.txt), [test_safety_tick.txt](../artifacts/target_tests/test_safety_tick.txt), [test_estimator.txt](../artifacts/target_tests/test_estimator.txt), [test_restart_policy.txt](../artifacts/target_tests/test_restart_policy.txt) |
| **B. QNX** | Resource manager operational (`/dev/navguard/control`) | `PASS` | [fault_run_qnx_pi5_run1.json](../artifacts/target_tests/fault_run_qnx_pi5_run1.json), [fault_run_qnx_pi5_run2.json](../artifacts/target_tests/fault_run_qnx_pi5_run2.json), [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) |
| **B. QNX** | Native IPC works (`name_attach`, `MsgSend`, pulses) | `PASS` | [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) (`F03`–`F07`, `F12`–`F14`), [slog2_navguard.txt](../artifacts/target_tests/slog2_navguard.txt) |
| **B. QNX** | State machine works | `PASS` | [test_state_machine.txt](../artifacts/target_tests/test_state_machine.txt) (1091 checks, 0 failures) & [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) |
| **B. QNX** | Safety loop operates | `PASS` | [test_safety_tick.txt](../artifacts/target_tests/test_safety_tick.txt) (307 checks, 0 failures), [pidin_priorities.txt](../artifacts/target_tests/pidin_priorities.txt) (`50f`), & [RESULTS.md](RESULTS.md) (`0` misses) |
| **B. QNX** | Kernel-trace evidence of 10 ms safety loop | `PASS` | [kernel_trace/summary.txt](../artifacts/target_tests/kernel_trace/summary.txt) (p50 period 10000.0 us, sched latency max 1.0 us baseline / 1.1 us `cpu_stress`, loop body max 6.6 / 3.0 us over ~200 activations in 2 s) |
| **B. QNX** | Supervisor detects failure | `PASS` | [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) (`F03`, `F04`, `F12`, `F13`, `F14`), [slog2_navguard.txt](../artifacts/target_tests/slog2_navguard.txt) |
| **B. QNX** | `safety_rm` crash/stall recovery | `PASS` | [fault_run_qnx_pi5_run5.json](../artifacts/target_tests/fault_run_qnx_pi5_run5.json) (`F19` `safety_rm_restart`: `STATUS` after `252 ms` target clock, `NORMAL` after `2231 ms`; manual `SIGKILL` respawned in `101 ms`, `estimator` reconnected `10 ms` later) |
| **C. Host** | Simulator operational | `PASS` | `host/simulator/drone_sim.py` exercised in [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) |
| **C. Host** | UDP link operational | `PASS` | [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) (`mode: "remote"`, `target: "qnx"`) |
| **C. Host** | Dashboard connects and shows actual QNX status | `PASS` | [dashboard_qnx.png](../artifacts/target_tests/dashboard_qnx.png) (`QNX 8.0 target`, `NORMAL`, `Raspberry Pi 5`) |
| **D. Faults** | All tests execute | `PASS` | `F01`–`F19` (19/19 pass) in [fault_run_qnx_pi5_run5.json](../artifacts/target_tests/fault_run_qnx_pi5_run5.json) (historical 18/18 runs in [run1](../artifacts/target_tests/fault_run_qnx_pi5_run1.json), [run2](../artifacts/target_tests/fault_run_qnx_pi5_run2.json), & [run4](../artifacts/target_tests/fault_run_qnx_pi5_run4.json)) |
| **D. Faults** | Unsafe commands rejected | `PASS` | `F05`, `F06`, `F07`, `F15`, `F16`, `F17`, `F18` in [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) |
| **D. Faults** | Untrusted estimator cannot write safety state | `PASS` | [privilege_checks.txt](../artifacts/target_tests/privilege_checks.txt) (uid 1000 `SET_TELEMETRY`, `SET_WORKER`, `OPERATOR_RESET`, `RESET_TIMING` and the supervisor reset command all refused with `EPERM`) |
| **D. Faults** | Failsafe works | `PASS` | `F02`, `F03`, `F04`, `F11`, `F14` in [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) |
| **D. Faults** | Lockout works | `PASS` | `F12`, `F13` in [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) |
| **D. Faults** | Reports generated | `PASS` | [RESULTS.md](RESULTS.md) (from `artifacts/measurements/*.json`) & [fault_run_qnx_pi5_run4.json](../artifacts/target_tests/fault_run_qnx_pi5_run4.json) |
| **E. Docs** | README | `PASS` | [README.md](../README.md) |
| **E. Docs** | Verified build and run instructions | `PASS` | [BUILD_AND_RUN.md](BUILD_AND_RUN.md) |
| **E. Docs** | Evidence map | `PASS` | [QNX_EVIDENCE_MAP.md](QNX_EVIDENCE_MAP.md) |
| **E. Docs** | Codelab | `PASS` | [CODELAB.md](CODELAB.md) |
| **E. Docs** | Devpost draft | `PASS` | [DEVPOST_SUBMISSION.md](DEVPOST_SUBMISSION.md) |
| **F. Reproducibility** | Clean build | `PASS` | [clean_clone_rebuild.txt](../artifacts/target_tests/clean_clone_rebuild.txt) (`build OK, 28 binaries`, all host C & Python tests pass) |
| **F. Reproducibility** | Fresh-start instructions | `PASS` | [CODELAB.md](CODELAB.md), [BUILD_AND_RUN.md](BUILD_AND_RUN.md) |
| **F. Reproducibility** | No undocumented deps | `PASS` | C stdlib + QNX libs; Python 3 stdlib only |
| **F. Reproducibility** | No fabricated evidence | `PASS` | All metrics and outcomes cited directly from `artifacts/target_tests/`, `docs/RESULTS.md`, and source files |
