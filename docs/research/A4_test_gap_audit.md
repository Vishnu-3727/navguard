# NavGuard Test Gap Audit

**OUT:** `docs/research/A4_test_gap_audit.md` (the only file written; nothing else edited).

## Scope and method

Compared the safety logic in `qnx/` and `host/` against `qnx/tests/*.c` (portable C unit tests, built by `qnx/tests/Makefile.host`) and `host/tests/test_*.py` (Python unittest plus the F01–F19 fault runner in `host/tests/fault_runner.py`).

A finding is a branch in the safety logic for which **no existing test would fail if that branch broke**. Each finding lists `file:line`, a concrete failing scenario (input/event -> wrong result), severity (`must-fix` / `should-fix` / `nit`), the smallest fix, and the single test to add with its assertion. Ranked most severe first. Max 15 findings.

Key coverage fact: `qnx/tests/Makefile.host` compiles only `ng_protocol.c`, `ng_crc32.c`, `packet_validation.c`, `command_gate.c`, `state_machine.c`, `safety_tick.c`, `nav_estimator.c`, `restart_policy.c`. The QNX-only modules (`supervisor.c`, `safety_rm.c` resmgr/loop, `telemetry_rx.c`, QNX `estimator.c`) have **no host unit test at all**; they are exercised only on-target (F19) or not at all.

## Findings

### 1. Supervision of safety_rm (stall kill, respawn, 5-per-60s cap) is entirely untested — must-fix

**file:line:** `qnx/supervisor/supervisor.c:839-883` (100 ms `NG_DCMD_GET_STATUS` poll, 200 ms unchanged-`loop_seq` stall -> `kill(rm_pid, SIGKILL)`, 100 ms respawn) and `qnx/supervisor/supervisor.c:936-956` (restart cap: stop respawning after 5 restarts in 60 s).

**Concrete scenario:** `safety_rm`'s loop thread hangs (e.g., blocked in `dispatch_block`) so `loop_seq` stops advancing, but the process stays alive. The supervisor polls `NG_DCMD_GET_STATUS` every 100 ms and should `SIGKILL` `safety_rm` once `loop_seq` is unchanged for 200 ms, then respawn after 100 ms, capping at 5 restarts per 60 s. If the stall comparison or the `rm_seq_stale_since_ns` refresh is broken, `safety_rm` is never killed or respawned. **Wrong result:** DECISION/STATUS output stops permanently; the island never self-heals (consumers only learn via output silence, documented as failsafe but not enforced recovery). F19 covers a *crash* (`SIGKILL` via `NG_CMD_SUP_RM_CRASH`) but not a *stall* (process alive, loop frozen), which is only detectable by this poll.

**Smallest fix:** add QNX target coverage for this supervisor path (no host-compilable test is possible because `supervisor.c` uses QNX-only APIs: `name_attach`, `MsgReceive`, `devctl`, `posix_spawn`, `waitpid`).

**Test to add + assertion:** target test `safety_rm_loop_stall`: run `safety_rm` under its supervisor, prevent the loop from advancing `loop_seq` for 300 ms (> 200 ms stall timeout); assert the supervisor logs "stalled safety_rm ... SIGKILL", a new `safety_rm` instance appears and emits STATUS within `NG_RM_RESPAWN_DELAY_MS` (100 ms), and the new instance's `loop_seq` restarts below the pre-stall value within ~400 ms. Separately assert that after 5 restarts within 60 s the supervisor stops respawning and logs the cap (outputs absent; consumer must treat silence as failsafe).

### 2. Restart-policy / lockout precedence over a simultaneous failsafe trigger is unverified — should-fix

**file:line:** `qnx/safety_rm/state_machine.c:77-81` (LOCKOUT terminal check plus `restarts_in_window >= NG_MAX_RESTARTS` -> `NG_ST_LOCKOUT`/`NG_R_LOCKOUT`) is evaluated **before** the freshness/failsafe checks at `qnx/safety_rm/state_machine.c:88-95` (TELEM_STALE, HB_STALE, EST_FAILED, WORKER_CRASH -> `NG_ST_FAILSAFE`).

**Concrete scenario:** `restarts_in_window = 3` (lockout condition) arrives in the same tick as `telem_age_ns = NG_TELEM_STALE_NS + 1` (501 ms stale, a failsafe trigger). Code enters `RECOVERY_LOCKOUT` (`NG_R_LOCKOUT`), not `FAILSAFE` (`NG_R_TELEM_STALE`). If the order were ever swapped, the machine would enter FAILSAFE and the operator-reset lockout semantics (3 crashes in 60 s -> terminal until reset) would be bypassed. `test_restarts_force_lockout` sets restarts with otherwise-healthy inputs; no test asserts lockout wins over a simultaneous failsafe trigger.

**Smallest fix:** add a state machine unit test.

**Test to add + assertion:** in `qnx/tests/test_state_machine.c`, drive a machine to `NORMAL`, then call `ng_sm_step` with `restarts_in_window = NG_MAX_RESTARTS` and `telem_age_ns = NG_TELEM_STALE_NS + 1` (all other inputs healthy); assert `sm.state == NG_ST_LOCKOUT` and `tr.reason == NG_R_LOCKOUT` (lockout takes precedence over TELEM_STALE).

### 3. safety_tick integration never tests HB_STALE / EST_FAILED / WORKER_CRASH -> FAILSAFE — should-fix

**file:line:** `qnx/tests/test_safety_tick.c` (no such tests); logic `qnx/safety_rm/safety_tick.c:37-46` (health age computation) feeding `qnx/safety_rm/state_machine.c:88-95` (failsafe triggers).

**Concrete scenario:** telemetry fresh, a heartbeat was received but is now stale (`hb_ns = now - 300 ms > NG_HB_STALE_NS 250 ms`), worker alive, estimator OK, GPS/conf good. `ng_safety_tick` must transition to `FAILSAFE` with `tr.reason == NG_R_HB_STALE` and emit `HOLD`/fallback with zero velocity. `test_stale_telem_failsafe` covers TELEM_STALE only; `test_no_hb_stays_out_of_normal` covers a heartbeat never received (`hb_ns == 0`), not stale-after-receipt. If the HB freshness check regressed in the tick, the island keeps PASS/CLAMP while the worker heartbeat is dead. (EST_FAILED and WORKER_CRASH are covered at the state-machine level in `test_estimator_and_worker_faults`, but not at the tick/decision-output level.)

**Smallest fix:** add a safety_tick unit test.

**Test to add + assertion:** `test_hb_stale_to_failsafe`: `promote_to_normal`, then call `ng_safety_tick` with `in.hb_ns = now_ns - NG_HB_STALE_NS - 1`, fresh telem/proposal, `worker_alive = 1`, `estimator_health = 0`; assert `dec.state == NG_ST_FAILSAFE`, `tr.reason == NG_R_HB_STALE`, `dec.action == fallback`, and zeroed velocity.

### 4. devctl authorization (non-root -> EPERM) on state-changing safety_rm devctls is untested — should-fix

**file:line:** `qnx/safety_rm/safety_rm.c:459-481` (`require_root_devctl`) and `qnx/safety_rm/safety_rm.c:483-686` (`io_devctl`). State-changing devctls `NG_DCMD_SET_TELEMETRY` (`:584`), `NG_DCMD_SET_WORKER` (`:610`), `NG_DCMD_OPERATOR_RESET` (`:654`), `NG_DCMD_RESET_TIMING` (`:676`) are guarded; `NG_DCMD_HEARTBEAT` (`:601`) and all `GET_*` are intentionally not (reads + worker heartbeat are allowed for the worker group). Node created `S_IFNAM | 0660` root:worker-gid at `qnx/safety_rm/safety_rm.c:1193`.

**Concrete scenario:** an unprivileged process (uid 1000, in the worker gid, so it can open the 0660 node) opens `/dev/navguard/control` while `safety_rm` is in `LOCKOUT` with fresh health and sends `NG_DCMD_OPERATOR_RESET`. If `require_root_devctl` were removed or broke, the unprivileged caller could clear lockout without root and without the supervisor's heartbeat-gated reset path. **Wrong result:** lockout cleared by an unprivileged caller, bypassing the "operator reset requires root + fresh telemetry/heartbeat/worker" guard. Nothing in `qnx/tests/` or `host/tests/` asserts `EPERM` for a non-root caller on any state-changing devctl.

**Smallest fix:** add a QNX target authorization test.

**Test to add + assertion:** open `/dev/navguard/control` as uid 1000 (worker gid), put `safety_rm` in `LOCKOUT` with fresh inputs, issue `NG_DCMD_OPERATOR_RESET`; assert the devctl returns `EPERM` and `NG_DCMD_GET_STATUS` still reports `state == RECOVERY_LOCKOUT`. Separately assert a root caller gets `EOK` and the machine transitions to `FAILSAFE` (`NG_R_OPERATOR`).

### 5. Fault runner forces the restart counter instead of producing 3 real crashes in the 60 s window — should-fix

**file:line:** `host/tests/fault_runner.py:677-726` (`_run_f12`/`_run_f13` call `self.target.set_restarts(3)` directly); `qnx/supervisor/supervisor.c:958-1006` (worker exit -> `ng_restart_request` -> lockout/quarantine).

**Concrete scenario:** F12 "repeated_worker_crashes" and F13 "recovery_lockout" expect `RECOVERY_LOCKOUT` after "3 crashes inside the 60 s window". In dev mode the test injects the counter directly via `set_restarts(3)` instead of causing 3 real worker crashes within 60 s. If `ng_restart_request`'s sliding-window arithmetic regressed (e.g., failed to prune expired timestamps, locking too early or late), or the supervisor's crash -> `restart_request` -> lockout integration broke, the fault suite would not catch it because the counter is forced. `test_restart_policy` covers the pure policy but not the supervisor integration. (On-target F12/F13 use real `estimator_crash` IPC, but the host/dev path that runs in CI does not.)

**Smallest fix:** in dev mode, replace the forced-counter injection in F12/F13 with 3 real `estimator_crash` injections spaced inside the window (each followed by a supervisor restart).

**Test to add + assertion:** fault runner: inject `estimator_crash` three times within 10 s (each followed by a supervisor restart), then assert `target.state == RECOVERY_LOCKOUT`, `target.restarts_in_window == 3`, and that the lockout arose from real crashes rather than a forced counter.

### 6. `telemetry_rx` session-gap sequence reset (1000 ms) is untested — nit

**file:line:** `qnx/telemetry/telemetry_rx.c:332-362` (`maybe_reset_session`, called at `:489` and `:535`).

**Concrete scenario:** telemetry stops for 1500 ms (> `NG_SESSION_GAP_NS` 1000 ms), then resumes at `seq = 1`. `maybe_reset_session` resets the sequence tracker (`have_last = 0`, `last_t_us = 0`) so a restarted host can begin at `seq = 1` without DUPLICATE/OLD rejection. Not safety-critical: `safety_rm` is already in `FAILSAFE` at 500 ms and the recovery hold still applies. Not unit-tested (telemetry_rx.c is QNX-only).

**Smallest fix:** refactor `maybe_reset_session` into a host-compilable unit or add a QNX target test.

**Test to add + assertion:** unit test: feed `seq = 100`, advance time 1500 ms past `last_rx_ns`, feed `seq = 1`; assert `ng_seq_check` returns `NG_SEQ_OK` (new session accepted) and `session_resets` incremented; `safety_rm` state remains `FAILSAFE` until the 1000 ms recovery hold completes.

### 7. Command gate exactly-at-limit horizontal boundary is untested — nit

**file:line:** `qnx/safety_rm/command_gate.c:91-99` (`mag > lim->max_h`, strict `>`).

**Concrete scenario:** a proposal with `hypot(vx, vy) == max_h` exactly (e.g., 10.0 m/s in `NORMAL`) passes unclamped per spec ("values inside the limits pass untouched"; exactly at the limit is inside). If the comparison were flipped to `>=`, an exactly-at-limit proposal would be wrongly clamped. No boundary test at exactly `max_h` (existing tests use 5.0 and 20.0 / 10.0001).

**Smallest fix:** add a gate boundary test.

**Test to add + assertion:** in `qnx/tests/test_gate.c`, `test_horizontal_at_limit_passes`: `p.vx = 10.0f` (exactly `NG_LIMIT_NORMAL_MAX_H`) in `NORMAL`; assert `ng_gate_check` returns `NG_ACT_PASS`, `why == NG_R_NONE`, `out.vx == 10.0f`.

### 8. FAILSAFE -> DEGRADED hardcodes healthy=1 (skips GPS/confidence) with no degraded-GPS recovery test — nit

**file:line:** `qnx/safety_rm/state_machine.c:122-127` (FAILSAFE case calls `ng_hold_ok(sm, 1, now_ns)`, hardcoding healthy=1; GPS/confidence are not required for FAILSAFE->DEGRADED per the safety model table, which needs only fresh telemetry/heartbeat/estimator/worker).

**Concrete scenario:** `FAILSAFE` with fresh telemetry/heartbeat/worker/estimator but `gps_quality = 30` (< 50). Code transitions to `DEGRADED` after 1000 ms (correct per spec) and stays `DEGRADED` (never `NORMAL`) while GPS remains < 50. No test verifies FAILSAFE->DEGRADED with degraded GPS/confidence, so a future change that wrongly required full health in FAILSAFE recovery would go uncaught (the machine would remain stuck in FAILSAFE).

**Smallest fix:** add a state machine test.

**Test to add + assertion:** drive a machine to `FAILSAFE`, then call `ng_sm_step` repeatedly with fresh telemetry/heartbeat/worker/estimator but `gps_quality = 30`; assert the machine reaches `NG_ST_DEGRADED` after `NG_RECOVERY_HOLD_NS` (proving GPS/confidence are not required for FAILSAFE->DEGRADED), and stays `DEGRADED` (never `NORMAL`) while GPS remains < 50.

## What I did not check

- QNX target compilation/execution: no QNX SDP 8.0 toolchain or Raspberry Pi 5 target available; this is a source-only read audit. `qcc`-specific code paths were not compiled or run.
- QNX-only modules with zero unit tests: `qnx/supervisor/supervisor.c`, `qnx/safety_rm/safety_rm.c` (resmgr/loop/sender), `qnx/telemetry/telemetry_rx.c`, QNX `qnx/estimator/estimator.c`, `qnx/tools/ngctl.c` — runtime behavior (scheduling `SCHED_FIFO`/`mlockall`, `name_attach`/`MsgSend`/`MsgReceive`/`MsgSendPulse`, `procmgr_ability`, `slog2`, `dispatch_block`/`dispatch_handler`, `posix_spawn`/`waitpid`, kernel timer behavior) was not exercised.
- Real-device / flight behavior, physical UAV, hardware watchdog (`wdtkick`) or QNX High Availability Manager (the documented single point of failure: `supervisor` itself, SAFETY_MODEL.md §8).
- Host dashboard/UI (`host/display`), PX4 MAVLink SITL adapter (`host/sitl`), `tools/` scripts, `artifacts/` evidence, kernel trace/tracelogger timing, x86_64 cross-build (not executed per README).
- Whether the dev stand-in (`host/dev/fake_target.py`, a Python port) stays in sync with the C core (`state_machine.c`/`command_gate.c`) as they evolve; thresholds are mirrored but not enforced by any test.
- `host/tests/measure.py` harness against a live target (only unit-tested with mocks in `test_measure.py`).
