# NavGuard Measurement Results

## Environment

| Field | Value |
|---|---|
| Target | `qnx` |
| Date (UTC) | `2026-12-10T03:44:39.626436+00:00` |
| Repetitions per metric | `20` |
| Loop timing window (s) | `60.0` |

## Methodology

All timing and detection-latency metrics are measured on the target using its monotonic clock (`CLOCK_MONOTONIC`); host and target clocks are never compared against each other.

- **Loop period:** difference of consecutive tick start times (nominal `10 ms` period).
- **Release lateness:** tick start time minus scheduled release time, clamped at zero if early.
- **Deadline miss:** release lateness plus execution time exceeding the `10 ms` design loop period.
- **Telemetry-loss detection latency:** `telem_age_us` recorded at the `FAILSAFE` / `TELEM_STALE` transition (design threshold: `500 ms`).
- **Heartbeat-loss detection latency:** `hb_age_us` recorded at the `FAILSAFE` / `HB_STALE` transition (design threshold: `250 ms`).
- **Fault-to-transition latency:** transition `t_us - fault_t_us` from UDP receive in `telemetry_rx` through IPC/`devctl` to the `safety_rm` transition (excluding network transit).

## Safety Loop Timing (baseline vs cpu_stress)

| Metric | baseline | cpu_stress |
|---|---:|---:|
| Loop ticks (`loop_seq`) | 82281 | 104573 |
| Deadline misses (`misses`) | 0 | 0 |
| Min period (`min_per_us`, us) | 9983 | 9997 |
| Max period (`max_per_us`, us) | 10016 | 10002 |
| Max release lateness (`max_late_us`, us) | 352 | 335 |
| Max execution time (`max_exec_us`, us) | 5 | 0 |
| p99 execution time (`p99_exec_us`, us) | 0 | 0 |

Execution time is reported in whole microseconds, so values below 1 us read `0`; release lateness is bounded by the system tick, `ClockPeriod` 1 ms on this target (`artifacts/target_tests/pidin_priorities.txt`), and is not a missed deadline.

## Detection Latencies

| Condition | Metric | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | Detected by |
|---|---|---:|---:|---:|---:|---:|---|
| `baseline` | `telemetry_loss` | 20 | 506.5 | 508.5 | 508.8 | 508.8 | - |
| `baseline` | `heartbeat_loss` | 20 | 256.0 | 256.0 | 256.0 | 256.0 | - |
| `baseline` | `heartbeat_loss_fault_to_transition` | 20 | 246.1 | 255.5 | 255.7 | 255.7 | - |
| `baseline` | `worker_crash` | 20 | 6.3 | 10.4 | 11.7 | 11.7 | WORKER_CRASH 20 |
| `cpu_stress` | `telemetry_loss` | 20 | 504.8 | 509.4 | 509.9 | 509.9 | - |
| `cpu_stress` | `heartbeat_loss` | 20 | 255.0 | 260.0 | 260.0 | 260.0 | - |
| `cpu_stress` | `heartbeat_loss_fault_to_transition` | 20 | 250.5 | 257.6 | 258.0 | 258.0 | - |
| `cpu_stress` | `worker_crash` | 20 | 250.8 | 256.1 | 257.3 | 257.3 | HB_STALE 20 |

Under equal-priority CPU load, process teardown of the crashed worker runs at the worker's priority, so detection can fall back to the heartbeat deadline; the safety island reaches FAILSAFE either way.

## Fault Suite Results (remote)

| id | name | outcome | host-observed detect (ms) | recovery, target clock (ms) |
|---|---|---|---:|---:|
| `F01` | `gps_degradation` | `pass` | 23.6 | 1020.0 |
| `F02` | `telemetry_timeout` | `pass` | 601.0 | 2150.0 |
| `F03` | `estimator_heartbeat_timeout` | `pass` | 240.8 | 2490.0 |
| `F04` | `estimator_crash` | `pass` | 0.0 | 2240.0 |
| `F05` | `nan_command` | `pass` | 22.5 | 0.0 |
| `F06` | `infinity_command` | `pass` | 0.0 | 0.0 |
| `F07` | `extreme_velocity` | `pass` | 21.3 | 0.0 |
| `F08` | `duplicate_telemetry` | `pass` | 42.3 | 0.0 |
| `F09` | `out_of_order_telemetry` | `pass` | 20.7 | 0.0 |
| `F10` | `stale_telemetry` | `pass` | 22.1 | 0.0 |
| `F11` | `udp_link_interruption` | `pass` | 1001.2 | 2540.0 |
| `F12` | `repeated_worker_crashes` | `pass` | 892.8 | 2030.0 |
| `F13` | `recovery_lockout` | `pass` | 840.3 | 2020.0 |
| `F14` | `worker_restart` | `pass` | 336.8 | 2270.0 |
| `F15` | `invalid_protocol_version` | `pass` | 0.0 | 0.0 |
| `F16` | `bad_crc` | `pass` | 104.9 | 0.0 |
| `F17` | `truncated_datagram` | `pass` | 21.4 | 0.0 |
| `F18` | `duplicate_proposal` | `pass` | 83.9 | 0.0 |

In remote mode, `host-observed detect (ms)` is measured on the host from sending the fault to observing the result (including network transit and 10 Hz `STATUS` sampling), whereas `recovery, target clock (ms)` is measured on the target clock from transition timestamps; see the Detection Latencies table above for target-clock detection numbers.

## Known Limitations

- Single target: measurements were collected on a single target configuration.
- Sample size: `n` per metric is as measured; with small sample counts, nearest-rank `p99` is close to or equal to the observed maximum.
- Observed maxima are empirical measurements from the recorded runs, not guaranteed worst-case execution or latency bounds.
- No QNX-vs-Linux comparison was made.
- Detection latency includes the `10 ms` safety-loop quantisation.
