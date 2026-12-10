# Related Work and Run-Time Assurance Mapping

NavGuard is a software safety demonstrator. **It is not certified to ASTM F3269, DO-178C, or ISO 26262**, and has not been flown on a physical aircraft.

## 1. Run-Time Assurance Role Mapping

NavGuard follows the **Simplex architecture** (Sha, 2001) and the **ASTM F3269** run-time assurance pattern (monitor, switch, and recovery), isolating an untrusted navigation planner behind an independent QNX 8.0 safety island.

| Run-Time Assurance Role | Simplex Architecture (Sha, 2001) | ASTM F3269 Role | NavGuard Implementation |
|---|---|---|---|
| **Untrusted Planner** | Complex Controller | Complex Function | [qnx/estimator/estimator.c](../qnx/estimator/estimator.c), [qnx/estimator/nav_estimator.c](../qnx/estimator/nav_estimator.c) (unprivileged `uid 1000`, restricted `procmgr_ability`) |
| **Telemetry & Health Monitor** | Safety / Stability Monitor | Monitor | [qnx/telemetry/packet_validation.c](../qnx/telemetry/packet_validation.c), [qnx/safety_rm/safety_tick.c](../qnx/safety_rm/safety_tick.c), [qnx/safety_rm/state_machine.c](../qnx/safety_rm/state_machine.c), [qnx/supervisor/supervisor.c](../qnx/supervisor/supervisor.c) |
| **Authority Switch & Gate** | Decision Module / Switch | Switch | [qnx/safety_rm/command_gate.c](../qnx/safety_rm/command_gate.c), [qnx/safety_rm/safety_tick.c](../qnx/safety_rm/safety_tick.c), [qnx/safety_rm/safety_rm.c](../qnx/safety_rm/safety_rm.c) (`/dev/navguard/control`) |
| **Fallback & Bounded Recovery** | Baseline Safety Controller | Recovery / Contingency | [qnx/safety_rm/state_machine.c](../qnx/safety_rm/state_machine.c) (`HOLD`/`LAND`/`RTL` in `safety_rm`, `DISARM` in host simulator only, plus 1000 ms `FAILSAFE -> DEGRADED -> NORMAL` hold), [qnx/supervisor/restart_policy.c](../qnx/supervisor/restart_policy.c) (bounded restarts & `RECOVERY_LOCKOUT`) |

## 2. Failsafe Timing Defaults vs. NavGuard Measured Thresholds

The table below compares documented **defaults and design thresholds**—**not a performance benchmark**. Both PX4 and ArduPilot expose configurable parameters that operators tune for their airframe and mission.

| System | Signal / Fault | Default / Design Threshold | Default Action / Enable State | Source |
|---|---|---|---|---|
| **PX4 (`main`)** | GCS data link loss (`COM_DL_LOSS_T`) | `10 s` | `NAV_DLL_ACT = 0` (disabled by default) | `src/modules/commander/commander_params.yaml` |
| **PX4 (`main`)** | Manual control loss (`COM_RC_LOSS_T`) | `0.5 s` | `NAV_RCL_ACT = 2` (return) | `src/modules/commander/commander_params.yaml` |
| **PX4 (`main`)** | Offboard link loss (`COM_OF_LOSS_T`) | `1.0 s` | `COM_OBL_RC_ACT = 0` (position mode) | `src/modules/commander/commander_params.yaml` |
| **PX4 (`main`)** | Hold before failsafe action (`COM_FAIL_ACT_T`) | `5.0 s` | Applied before failsafe action | `src/modules/commander/commander_params.yaml` |
| **ArduPilot Copter (`master`)** | GCS failsafe (`FS_GCS_TIMEOUT`) | `5 s` | `FS_GCS_ENABLE = 0` (disabled by default) | `ArduCopter/Parameters.cpp`, GCS failsafe docs |
| **ArduPilot Copter (`master`)** | RC failsafe (`RC_FS_TIMEOUT`) | `1 s` | RC failsafe (docs) | ArduPilot Copter failsafe docs |
| **ArduPilot Copter (`master`)** | EKF failsafe (`FS_EKF_THRESH`) | `1 s` (10 checks at 10 Hz, threshold `0.8`) | `FS_EKF_ACTION = LAND` | `ArduCopter/ekf_check.cpp`, `config.h` |
| **NavGuard (QNX 8.0 Pi 5)** | Telemetry loss (`NG_TELEM_STALE_NS`) | `500 ms` design; `~504–505 ms` p50 measured (`504.9 ms` baseline, `504.2 ms` `cpu_stress`) | `FAILSAFE` (`HOLD` default) | [docs/RESULTS.md](RESULTS.md) |
| **NavGuard (QNX 8.0 Pi 5)** | Worker heartbeat loss (`NG_HB_STALE_NS`) | `250 ms` design; `~251–256 ms` p50 measured (`251.0 ms` baseline, `255.9 ms` `cpu_stress`) | `FAILSAFE` (`HOLD` default) | [docs/RESULTS.md](RESULTS.md) |
| **NavGuard (QNX 8.0 Pi 5)** | Worker crash (`WORKER_CRASH`) | `9.5 ms` p50 measured baseline (`13.0 ms` max; `245.3 ms` p50, `259.9 ms` max via `HB_STALE` under `cpu_stress`) | `FAILSAFE` (`HOLD` default) | [docs/RESULTS.md](RESULTS.md) |

## References

1. L. Sha, "Using Simplicity to Control Complexity," *IEEE Software*, 2001. [https://engineering.purdue.edu/dcsl/reading/2007/foob-using_simplicity_to_control_complexity.pdf](https://engineering.purdue.edu/dcsl/reading/2007/foob-using_simplicity_to_control_complexity.pdf)
2. ASTM International, *ASTM F3269-21: Standard Practice for Methods to Safely Bound Flight Behavior of Unmanned Aircraft Systems Containing Complex Functions*. [https://store.astm.org/f3269-21.html](https://store.astm.org/f3269-21.html)
3. PX4 Autopilot, `src/modules/commander/commander_params.yaml`. [https://github.com/PX4/PX4-Autopilot/blob/main/src/modules/commander/commander_params.yaml](https://github.com/PX4/PX4-Autopilot/blob/main/src/modules/commander/commander_params.yaml)
4. PX4 Autopilot, *Safety Configuration*. [https://docs.px4.io/main/en/config/safety.html](https://docs.px4.io/main/en/config/safety.html)
5. ArduPilot, *GCS Failsafe (Copter)*. [https://ardupilot.org/copter/docs/gcs-failsafe.html](https://ardupilot.org/copter/docs/gcs-failsafe.html)
6. ArduPilot, *EKF Failsafe (Copter)*. [https://ardupilot.org/copter/docs/common-ekf-inav-failsafe.html](https://ardupilot.org/copter/docs/common-ekf-inav-failsafe.html)
