# NavGuard Test Plan

## 1. Host & Target Unit Tests

All portable C11 safety-core modules are compiled with strict warnings (`-std=c11 -Wall -Wextra -Werror`) on both host (`gcc` with `-Wconversion`) and QNX 8.0 (`qcc -Vgcc_ntoaarch64le`).

| Binary | Source | What It Covers | Host | QNX Pi 5 Target Evidence |
|---|---|---|---|---|
| `test_protocol` | `qnx/tests/test_protocol.c` | CRC32 vector (`0xCBF43926`), telemetry/proposal/decision encode & decode, short/magic/version/type/len/CRC errors | `Makefile.host` | [test_protocol.txt](../artifacts/target_tests/test_protocol.txt) (58 checks, 0 failures) |
| `test_validation` | `qnx/tests/test_validation.c` | RFC 1982 sequence wrap (`0xFFFFFFFF -> 0`), duplicate/old/stale rejection, telemetry range & non-finite checks | `Makefile.host` | [test_validation.txt](../artifacts/target_tests/test_validation.txt) (38 checks, 0 failures) |
| `test_gate` | `qnx/tests/test_gate.c` | `NORMAL`/`DEGRADED` limits, horizontal vector direction-preserving scaling, NaN/Inf rejection, >2x attitude rejection, `-0.0` | `Makefile.host` | [test_gate.txt](../artifacts/target_tests/test_gate.txt) (53 checks, 0 failures) |
| `test_state_machine` | `qnx/tests/test_state_machine.c` | `INIT`/`NORMAL`/`DEGRADED`/`FAILSAFE`/`RECOVERY_LOCKOUT` transitions, 1000 ms hold, flicker reset, operator reset | `Makefile.host` | [test_state_machine.txt](../artifacts/target_tests/test_state_machine.txt) (1140 checks, 0 failures) |
| `test_safety_tick` | `qnx/tests/test_safety_tick.c` | Integrated tick evaluation, stale proposal (`>100 ms`), fallback selection, timing ring recording | `Makefile.host` | [test_safety_tick.txt](../artifacts/target_tests/test_safety_tick.txt) (331 checks, 0 failures) |
| `test_estimator` | `qnx/tests/test_estimator.c` | `nav_estimator` deterministic waypoint step and fault injection (`NAN`, `INF`, `EXTREME`) | `Makefile.host` | [test_estimator.txt](../artifacts/target_tests/test_estimator.txt) (46 checks, 0 failures) |
| `test_restart_policy` | `qnx/tests/test_restart_policy.c` | Sliding 60 s restart window, 3-crash lockout, quarantine respawn, heartbeat expiry | `Makefile.host` | [test_restart_policy.txt](../artifacts/target_tests/test_restart_policy.txt) (38 checks, 0 failures) |
| `golden` + Python `unittest` | `qnx/tests/golden.c`, `host/tests/test_*.py` | Cross-language wire encoding parity (`ngproto.py`), `DroneSim`, `QnxBridge` | `python -m unittest discover host/tests` | N/A (host) |

## 2. End-to-End Integration

`host/tests/fault_runner.py` and `host/dashboard/server.py` exercise the full loop:
1. Host simulator sends `NG_MSG_TELEMETRY` (UDP `47910`) -> `telemetry_rx` validates and pushes to `safety_rm` (`NG_DCMD_SET_TELEMETRY`).
2. `estimator` reads telemetry (`NG_DCMD_GET_TELEMETRY`), computes a proposal, writes it to `/dev/navguard/control`, and pulses `supervisor` (`NG_PULSE_HEARTBEAT`).
3. `safety_rm` runs `ng_safety_tick()` every 10 ms and emits `NG_MSG_DECISION` and `NG_MSG_STATUS` (UDP `47911`).

## 3. Fault-Injection Suite (`F01`–`F21`)

Defined in [host/tests/fault_runner.py](../host/tests/fault_runner.py). In **dev** mode, faults drive `host/dev/fake_target.py` (`target=dev-stand-in`). In **remote** mode (`--target`), faults are injected either by the bridge (telemetry/frame faults) or via `NG_MSG_FAULT` UDP packets relayed by `telemetry_rx` over `MsgSend` to `estimator` or `supervisor`, and detected from `STATUS`/`DECISION` frames on UDP `47911`.

| ID | Name | Injection | Expected State / Action / Reason | Detection Source | Recovery Requirement |
|---|---|---|---|---|---|
| `F01` | `gps_degradation` | `gps_quality` drops to `40` | `DEGRADED` / `PASS\|CLAMP` / `GPS` | `transition` | `DEGRADED -> NORMAL` after 1000 ms healthy |
| `F02` | `telemetry_timeout` | Host stops telemetry for 600 ms | `FAILSAFE` / `HOLD` / `TELEM_STALE` | `transition` | `FAILSAFE -> DEGRADED -> NORMAL` |
| `F03` | `estimator_heartbeat_timeout` | Worker heartbeat stops for 300 ms | `FAILSAFE` / `HOLD` / `HB_STALE` | `transition` | `FAILSAFE -> DEGRADED -> NORMAL` |
| `F04` | `estimator_crash` | Worker reported dead / crashed | `FAILSAFE` / `HOLD` / `WORKER_CRASH` | `transition` | `FAILSAFE -> DEGRADED -> NORMAL` |
| `F05` | `nan_command` | `NaN` `vz` in proposal | `NORMAL` / `HOLD` / `NONFINITE` | `decision` | Unchanged (no state change) |
| `F06` | `infinity_command` | `+Inf` `vx` in proposal | `NORMAL` / `HOLD` / `NONFINITE` | `decision` | Unchanged (no state change) |
| `F07` | `extreme_velocity` | `50 m/s` horizontal proposal | `NORMAL` / `CLAMP` / `SPEED` | `decision` | Unchanged (no state change) |
| `F08` | `duplicate_telemetry` | Same telemetry `seq` twice | `NORMAL` / `REJECT` / `DUPLICATE` | `counter` | Unchanged (no state change) |
| `F09` | `out_of_order_telemetry` | Telemetry `n+2` then `n+1` | `NORMAL` / `REJECT` / `OLD` | `counter` | Unchanged (no state change) |
| `F10` | `stale_telemetry` | Newer `seq`, sender `t_us` 600 ms older | `NORMAL` / `REJECT` / `STALE` | `counter` | Unchanged (no state change) |
| `F11` | `udp_link_interruption` | Host sends nothing for 1000 ms | `FAILSAFE` / `HOLD` / `TELEM_STALE` | `transition` | `FAILSAFE -> DEGRADED -> NORMAL` |
| `F12` | `repeated_worker_crashes` | 3 crashes inside 60 s window | `RECOVERY_LOCKOUT` / `HOLD` / `LOCKOUT` | `transition` | Operator reset -> `FAILSAFE -> DEGRADED -> NORMAL` |
| `F13` | `recovery_lockout` | 3000 ms healthy while locked out | `RECOVERY_LOCKOUT` / `HOLD` / `LOCKOUT` | `transition` | Operator reset -> `FAILSAFE -> DEGRADED -> NORMAL` |
| `F14` | `worker_restart` | One crash, worker alive again | `FAILSAFE` / `HOLD` / `WORKER_CRASH` | `transition` | `FAILSAFE -> DEGRADED -> NORMAL` |
| `F15` | `invalid_protocol_version` | Frame version set to `2` | `ANY` / `REJECT` / `NG_E_VERSION` | `counter` | Unchanged (no state change) |
| `F16` | `bad_crc` | One CRC byte flipped | `ANY` / `REJECT` / `NG_E_CRC` | `counter` | Unchanged (no state change) |
| `F17` | `truncated_datagram` | 10-byte datagram | `ANY` / `REJECT` / `NG_E_SHORT` | `counter` | Unchanged (no state change) |
| `F18` | `duplicate_proposal` | Same proposal `seq` twice | `NORMAL` / `REJECT` / `DUPLICATE` | `counter` | Unchanged (no state change) |
| `F19` | `safety_rm_restart` | `supervisor` `SIGKILL`s `safety_rm` (`safety_rm_crash`) | `NORMAL` / `PASS\|CLAMP` / `NONE` (after `loop_seq` drop) | `restart` (`STATUS` `loop_seq` drop) | New `safety_rm` instance seen and `NORMAL` reached within 6 s |
| `F20` | `worker_hang_restart` | Hung worker stops heartbeating (`estimator_startup_hang`); `supervisor` kills and respawns | `FAILSAFE` / `HOLD` / `HB_STALE` | `transition` | `restarts` increments by `1`, healthy respawned worker `STATUS` within `4 s`, `FAILSAFE -> DEGRADED -> NORMAL` within `6 s` |
| `F21` | `safety_rm_stall` | `supervisor` `SIGSTOP`s `safety_rm` (`safety_rm_stall`); stall check sends `SIGKILL` and respawns | `NORMAL` / `PASS\|CLAMP` / `NONE` (after `loop_seq` drop) | `restart` (`STATUS` gap + `loop_seq` drop) | `STATUS` stops -> new `safety_rm` instance -> `INIT` -> `NORMAL` within `6 s` |

## 4. Target Access-Control & CPU-Affinity Checks

[scripts/target_authz_test.sh](../scripts/target_authz_test.sh) runs on the QNX target as `root` against `/dev/navguard/control` using `/tmp/ngctl -U 1000` (simulating an unprivileged `uid 1000` caller) and `root`:
- Verifies 5 non-root rejections (`EPERM`): `uid1000_reset_eperm`, `uid1000_timing_reset_eperm`, `uid1000_telem_eperm`, `uid1000_worker_eperm`, `uid1000_hb_eperm`.
- Verifies `root` operator reset acceptance (`root_reset_accepted`, or `EALREADY` if not in lockout).
- Recorded 6/6 `PASS` alongside `pidin` (`50f` safety loop, `25f` `sender_thread`) and `slog2` CPU pinning (`safety_loop pinned to cpu=3 (num_cpu=4, prev_mask=0xf)`) in [authz_and_affinity.txt](../artifacts/target_tests/authz_and_affinity.txt).

## 5. Measurement Plan

`host/tests/measure.py` drives the QNX target under `baseline` and `cpu_stress` (`cpu_hog` enabled via `NG_CMD_SUP_STRESS_ON`), recording:
- Loop timing counters (`loop_seq`, `window_ticks`, `misses`, `min_per_us`, `max_per_us`, `max_late_us`, `max_exec_us`, `max_exec_ns`, `p99_exec_us`, `p99_exec_ns`) over `--window-s`.
- Target-clock (`CLOCK_MONOTONIC`) detection latencies for telemetry loss, heartbeat loss, and worker crash across `--reps` repetitions.

Kernel-level timing of the `safety_rm` loop thread (`SCHED_FIFO` 50) is additionally captured with `tracelogger` on the instrumented QNX kernel (`baseline.kev`, `cpu_stress.kev`) and summarised by `tools/trace_summary.py` in [artifacts/target_tests/kernel_trace/summary.txt](../artifacts/target_tests/kernel_trace/summary.txt).

Results are rendered from `artifacts/measurements/*.json` (and optionally `--trace <summary.txt>`) into [docs/RESULTS.md](RESULTS.md) by `tools/make_results.py`.
