# NavGuard Safety Model

The normative implementation of the safety state machine, thresholds, and command gate lives in [qnx/common/ng_config.h](../qnx/common/ng_config.h), [qnx/safety_rm/state_machine.c](../qnx/safety_rm/state_machine.c), [qnx/safety_rm/command_gate.c](../qnx/safety_rm/command_gate.c), and [qnx/safety_rm/safety_tick.c](../qnx/safety_rm/safety_tick.c).

## 1. Safety States

| Enum | Name | Meaning |
|---|---|---|
| `NG_ST_INIT` (0) | `INIT` | Startup state; waiting for 1000 ms of continuous healthy telemetry and worker liveness |
| `NG_ST_NORMAL` (1) | `NORMAL` | Telemetry fresh, worker alive and heartbeating, GPS >= 50, nav confidence >= 60 |
| `NG_ST_DEGRADED` (2) | `DEGRADED` | Link and worker healthy, but GPS < 50 or nav confidence < 60, or recovering from `FAILSAFE` |
| `NG_ST_FAILSAFE` (3) | `FAILSAFE` | Telemetry stale, worker heartbeat stale, estimator `FAILED`, worker dead, or geofence breach |
| `NG_ST_LOCKOUT` (4) | `RECOVERY_LOCKOUT` | `restarts_in_window >= 3`; terminal until explicit operator reset |

## 2. State Transitions and Thresholds

All thresholds from `qnx/common/ng_config.h`:

- `NG_TELEM_STALE_NS`: `500 ms` (strictly greater than 500 ms is stale)
- `NG_HB_STALE_NS`: `250 ms` (strictly greater than 250 ms is stale)
- `NG_PROPOSAL_STALE_NS`: `100 ms` (strictly greater than 100 ms -> `HOLD` / `NG_R_STALE_PROPOSAL`)
- `NG_GPS_DEGRADED_BELOW`: `50` (0..100 scale)
- `NG_CONF_DEGRADED_BELOW`: `60` (0..100 scale)
- `NG_MAX_RESTARTS`: `3` within `NG_RESTART_WINDOW_NS` (`60 s`)
- `NG_WORKER_STARTUP_GRACE_MS`: `1000 ms` (startup grace before a newly spawned worker's first heartbeat must arrive; otherwise `supervisor` kills it with `SIGKILL`)
- `NG_RECOVERY_HOLD_NS`: `1000 ms` continuous healthy hold
- `NG_SUPERVISOR_PRIO`: `20` (`SCHED_FIFO`, above `cpu_hog` / `estimator` at `10`, below `telemetry_rx` `30` and `safety_rm` loop `50`)

| From | To | Trigger / Condition | Reason Code |
|---|---|---|---|
| Any (except `LOCKOUT`) | `RECOVERY_LOCKOUT` | `restarts_in_window >= 3` | `NG_R_LOCKOUT` |
| Any (except `LOCKOUT`) | `FAILSAFE` | `telem_age_ns > 500 ms` | `NG_R_TELEM_STALE` |
| Any (except `LOCKOUT`) | `FAILSAFE` | `hb_age_ns > 250 ms` | `NG_R_HB_STALE` |
| Any (except `LOCKOUT`) | `FAILSAFE` | `estimator_health == 2` (`FAILED`) | `NG_R_EST_FAILED` |
| Any (except `LOCKOUT`) | `FAILSAFE` | `worker_alive == 0` | `NG_R_WORKER_CRASH` |
| Any (except `LOCKOUT`) | `FAILSAFE` | `fence_dist_m > 40 m` or `alt_m > 30 m` or non-finite position/altitude | `NG_R_GEOFENCE` |
| `INIT` | `NORMAL` | `gps >= 50` and `conf >= 60` (and fresh/alive) continuously for `>= 1000 ms` | `NG_R_NONE` |
| `NORMAL` | `DEGRADED` | `gps_quality < 50` | `NG_R_GPS` |
| `NORMAL` | `DEGRADED` | `nav_confidence < 60` (when `gps_quality >= 50`) | `NG_R_CONF` |
| `FAILSAFE` | `DEGRADED` | Telemetry fresh, HB fresh, `estimator_health != FAILED`, `worker_alive != 0` continuously for `>= 1000 ms`; if the failsafe was latched by a geofence breach, also requires `fence_dist_m <= 35 m` and `alt_m <= 25 m` (5 m margin) during the hold | `NG_R_NONE` |
| `DEGRADED` | `NORMAL` | `gps >= 50` and `conf >= 60` (and fresh/alive) continuously for `>= 1000 ms` | `NG_R_NONE` |
| `RECOVERY_LOCKOUT` | `FAILSAFE` | `ng_sm_operator_reset()` when telemetry fresh, HB fresh, `estimator_health != FAILED`, `worker_alive != 0` | `NG_R_OPERATOR` |

## 3. Command Gate Limits per State

`ng_gate_check()` in `qnx/safety_rm/command_gate.c` enforces:

1. **Non-finite check:** Any `NaN` or `+/-Inf` in `vx`, `vy`, `vz`, `yaw_rate`, `roll`, or `pitch` rejects the entire proposal -> `NG_ACT_HOLD` / `NG_R_NONFINITE`.
2. **State check:** In `INIT`, `FAILSAFE`, or `RECOVERY_LOCKOUT`, proposals are rejected (`NG_ACT_HOLD` / `NG_R_STATE`; `safety_tick.c` emits `sm->fallback` in `FAILSAFE` and `NG_ACT_HOLD` / `NG_R_LOCKOUT` in `RECOVERY_LOCKOUT`).
3. **Stale proposal check:** In `NORMAL` or `DEGRADED`, if no proposal has been received or `proposal_age > 100 ms`, `safety_tick.c` outputs `NG_ACT_HOLD` / `NG_R_STALE_PROPOSAL`.
4. **Excessive attitude rejection:** If `|roll| > 2 * max_att` or `|pitch| > 2 * max_att`, the proposal is rejected (not clamped) -> `NG_ACT_HOLD` / `NG_R_ATTITUDE`.
5. **Clamping:** Horizontal velocity `(vx, vy)` is scaled preserving direction if `hypot(vx, vy) > max_h`; `vz`, `yaw_rate`, `roll`, and `pitch` are clamped to `[-limit, +limit]` inside `ng_gate_check()`'s `out` struct. First clamped axis sets `reason` (`SPEED`, `YAW`, `ATTITUDE`) and returns `NG_ACT_CLAMP`; otherwise `NG_ACT_PASS`. Note: `ng_decision_t` emitted by `ng_safety_tick()` carries `vx`, `vy`, `vz`, and `yaw_rate` only—it has no `roll` or `pitch` fields, so `ng_safety_tick()` drops clamped attitude values after `ng_gate_check()` (while still enforcing `> 2 * max_att` rejection and setting `CLAMP` / `NG_R_ATTITUDE`).

| Limit | `NORMAL` (`NG_LIMITS_NORMAL`) | `DEGRADED` (`NG_LIMITS_DEGRADED`) |
|---|---|---|
| Horizontal speed `max_h` | `10.0 m/s` | `2.0 m/s` |
| Vertical speed `max_v` | `3.0 m/s` | `1.0 m/s` |
| Yaw rate `max_yaw` | `1.5708 rad/s` | `0.7854 rad/s` |
| Roll / Pitch `max_att` | `0.5236 rad` | `0.2618 rad` |

## 4. Fallback Actions

Configured at `safety_rm` startup via `-f hold|land|rtl` (default `hold`) and executed by the host simulator (`host/simulator/drone_sim.py`) or translated to MAVLink v2 by the PX4 SITL adapter (`host/sitl/px4_adapter.py`):

- `HOLD` (`NG_ACT_HOLD`): zero velocity hover (zero-velocity MAVLink offboard setpoints in `px4_adapter.py`). Verified closed-loop against `PX4 Release 1.16.1 SIH quadx SITL` in [px4_sitl_run.txt](../artifacts/target_tests/px4_sitl_run.txt): `estimator_crash` entered `FAILSAFE` for `1.26 s` with `HOLD`, decelerating PX4 from `3.09 m/s` to `1.00 m/s` (first `0.5 m/s` drop after `0.401 s`), followed by `0.94 s` in `DEGRADED` (decisions capped at `2.00 m/s`) before returning to `NORMAL`.
- `LAND` (`NG_ACT_LAND`): descend at 1 m/s to altitude 0, then `GROUND` in the Python host simulator; mapped to `MAV_CMD_NAV_LAND` in `px4_adapter.py` (not exercised as a `FAILSAFE` fallback in the recorded PX4 SITL run).
- `RTL` (`NG_ACT_RTL`): fly to `(0, 0)` at 3 m/s, then `LAND` in the Python host simulator; mapped to `MAV_CMD_NAV_RETURN_TO_LAUNCH` in `px4_adapter.py` (not exercised as a `FAILSAFE` fallback in the recorded PX4 SITL run).
- `DISARM` (`NG_ACT_DISARM`): host-simulator action only (`alt <= 0.2 m`); not a `safety_rm -f` option and never emitted by `safety_rm`.

## 5. Recovery Rules, Lockout, and Quarantine Worker

- **1000 ms hold:** `ng_hold_ok()` requires `>= 1000 ms` of continuous acceptable health. Any unhealthy sample resets `sm->healthy = 0` and restarts the timer.
- **No direct `FAILSAFE -> NORMAL` jump:** `FAILSAFE` can only promote to `DEGRADED` (after 1000 ms), and `DEGRADED` can promote to `NORMAL` only after a further 1000 ms of full health (`gps >= 50`, `conf >= 60`).
- **Geofence (`F22`):** `safety_rm` computes horizontal distance from home `(0,0)` and checks altitude from the latest telemetry on every tick. A breach (`> 40 m` radius, `> 30 m` altitude, or non-finite position/altitude) forces `FAILSAFE`/`HOLD`/`GEOFENCE` in any state except `RECOVERY_LOCKOUT`. Recovery from a geofence-latched failsafe requires being back inside by the 5 m margin (`<= 35 m` radius, `<= 25 m` altitude) for the normal 1000 ms hold.
- **Lockout & operator reset:** On the 3rd worker restart within 60 s, `restart_policy.c` sets `locked = 1` and `safety_rm` enters `RECOVERY_LOCKOUT`. To allow health inputs to become fresh before an operator reset, `supervisor` calls `ng_restart_allow_quarantine(&policy)` for a single quarantine respawn of `estimator` while locked; `safety_rm` remains in `RECOVERY_LOCKOUT` and rejects all proposals until `NG_CMD_SUP_OPERATOR_RESET` is sent and `ng_sm_operator_reset()` verifies fresh telemetry, fresh heartbeat, `estimator_health != FAILED`, and `worker_alive == 1`, transitioning to `FAILSAFE` (`NG_R_OPERATOR`). An operator reset outside `RECOVERY_LOCKOUT` only clears the `supervisor` restart budget; inside `RECOVERY_LOCKOUT` it is accepted only when telemetry and heartbeat are fresh and the worker is alive, and the `supervisor` budget is cleared only if it is accepted.
- **`safety_rm` supervision:** `supervisor` spawns `safety_rm` at startup unless `/dev/navguard/control` already exists, in which case it adopts the existing instance: it reads the `safety_rm` pid from `NG_DCMD_GET_STATUS` (`ng_rm_status_t.pid`) and uses it for stall kills, and it takes ownership (spawning its own `safety_rm`) only when the adopted instance disappears, defined as 300 ms of persistent disconnect errors or `ESRCH`/an explicit kill. When `supervisor` owns `safety_rm`, any exit triggers a `slog2f` log and a respawn after `100 ms`, followed by reopening `/dev/navguard/control`. `supervisor` also polls `NG_DCMD_GET_STATUS` every `100 ms`; if `loop_seq` does not advance for `200 ms` (or `NG_DCMD_GET_STATUS` repeatedly times out while `safety_rm` is stopped), `supervisor` logs the stall and sends `SIGKILL` so the reaper path respawns `safety_rm`—this stall-detection path is exercised end-to-end by `F21` (`safety_rm_stall`: `SIGSTOP` -> stall kill and respawn in `496 ms` target clock, returning to `NORMAL` after `2.5 s` in [fault_run_qnx_pi5_run8.json](../artifacts/target_tests/fault_run_qnx_pi5_run8.json)). `safety_rm` restarts are tracked independently of the estimator restart policy and capped at `5` per `60 s`; once the cap is reached, `supervisor` stops respawning and logs an error. While `safety_rm` is restarting (or stopped after hitting the cap), `DECISION` and `STATUS` outputs are absent, so the flight controller / consumer must treat output silence as failsafe.
- **`supervisor` supervision (`guardian`):** `guardian` runs as root at `SCHED_FIFO` `22`, attaches `NG_GUARDIAN_NAME` (`navguard_guardian`), spawns `supervisor` (`-s` path, default `/tmp/supervisor`), and reaps it in a `waitpid()` thread that wakes the guardian with a pulse. Any supervisor exit is respawned after `200 ms`, capped at `5` respawns per `60 s`; the cap re-arms when the window drains. Every `50 ms` tick `supervisor` sends `NG_PULSE_GUARDIAN_HB` to the guardian (reopening the name at most once per second while it fails); after a `1500 ms` startup grace, `500 ms` without a heartbeat means the guardian sends `SIGKILL` and the reaper path respawns the supervisor. Heartbeats are accepted only from the supervisor pid (pulse scoid plus `ConnectClientInfo`). A restarted `supervisor` kills an estimator orphaned by the previous instance (`kill_existing_estimator`) without charging the worker restart budget.

## 6. New-Session Rule in `telemetry_rx`

In `qnx/telemetry/telemetry_rx.c` (`maybe_reset_session`), if no valid telemetry (or proposal) has arrived for more than `NG_SESSION_GAP_NS` (`1000 ms`), the sequence tracker resets (`have_last = 0`, `last_t_us = 0`) so a restarted host simulator can begin at `seq = 1`. Because `safety_rm` already entered `FAILSAFE` at 500 ms, accepting a new session cannot bypass the `FAILSAFE -> DEGRADED -> NORMAL` recovery hold.

## 7. Trust Boundaries

- **Untrusted:** Host UDP packets (telemetry, proposals, fault commands) and the `estimator` worker process (runs unprivileged as `uid 1000` with `PROCMGR_AID_CONNECTION` kept/locked for cross-uid `MsgSendPulse` to `supervisor`, and cannot bypass `/dev/navguard/control`). In `host-planner` mode (`NG_HOST_PLANNER=1`, started via `./run_target.sh start-host-planner`), `estimator` keeps sending `NG_DCMD_HEARTBEAT` and `NG_PULSE_HEARTBEAT` (preserving worker crash/hang supervision) while omitting its own proposal `write()` so UDP `NG_MSG_PROPOSAL` frames relayed by `telemetry_rx` are the sole proposal source; host proposals remain untrusted and go through `telemetry_rx` validation and `ng_gate_check()`.
- **Trusted:** `safety_rm` (owns `/dev/navguard/control`, state machine, command gate, and `SCHED_FIFO` loop), `telemetry_rx` (after frame validation), `supervisor` (process lifecycle and lockout authority), and `guardian` (supervisor lifecycle only; no state-machine authority).
- **Write-path authorization:** `/dev/navguard/control` is created as `root:<worker gid>` with mode `0660` (default `gid 1000`, overridable via `safety_rm -g <gid>`) so the unprivileged worker can open and reconnect to the node after a `safety_rm` restart. Every state-changing command into the safety island—`safety_rm` `devctl` commands (`NG_DCMD_SET_*`, `NG_DCMD_OPERATOR_RESET`, `NG_DCMD_RESET_TIMING`), the `supervisor` IPC command channel, and the `estimator` fault-injection IPC channel—still requires an `euid == 0` caller (non-root callers are rejected with `EPERM`). `NG_DCMD_HEARTBEAT` is accepted only from the registered `worker_pid` set via `NG_DCMD_SET_WORKER` (or `euid == 0` when `worker_pid == 0`), and `NG_DCMD_SET_TELEMETRY` rejects out-of-range fields (`gps_quality > 100`, `nav_confidence > 100`, `estimator_health > NG_ESTIMATOR_FAILED`, `flight_mode > NG_FLIGHT_MODE_MAX`) with `EINVAL`. The untrusted `estimator` (`uid 1000`) may only read state, send heartbeats, and write proposals, and all proposals remain subject to `ng_gate_check()`. Verified on target by `scripts/target_authz_test.sh` (6/6 `PASS` in [authz_and_affinity.txt](../artifacts/target_tests/authz_and_affinity.txt): `uid 1000` `EPERM` on `reset`, `timing-reset`, `telem`, `worker`, and `hb`, and `root` reset accepted).

## 8. Limitations

- The full process tree is `guardian > supervisor > safety_rm + estimator`.
- The remaining single point of failure is `guardian` itself: about 200 lines of policy logic in one C file, run as root at `SCHED_FIFO` `22`, with no inputs from the network and no control commands—it accepts only `NG_PULSE_GUARDIAN_HB` from the supervisor pid. If the guardian dies, the supervisor, `safety_rm`, and `estimator` continue to run; a later supervisor death is then not recovered until an operator restart.
- The board watchdog (`wdtkick`) is the last resort above the guardian. QNX High Availability Manager (HAM) is not used.
