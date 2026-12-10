# NavGuard Measurement Results

## Environment

| Field | Value |
|---|---|
| Target | `qnx` |
| Date (UTC) | `2026-12-10T07:42:49.047085+00:00` |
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
| Loop ticks (`loop_seq`) | 14941 | 37144 |
| Deadline misses (`misses`) | 0 | 0 |
| Min period (`min_per_us`, us) | 9998 | 9997 |
| Max period (`max_per_us`, us) | 10002 | 10002 |
| Max release lateness (`max_late_us`, us) | 857 | 857 |
| Max execution time (`max_exec_us`, us) | 1 | 0 |
| p99 execution time (`p99_exec_us`, us) | 0 | 0 |

Execution time is reported in whole microseconds, so values below 1 us read `0`; release lateness is bounded by the system tick, `ClockPeriod` 1 ms on this target (`artifacts/target_tests/pidin_priorities.txt`), and is not a missed deadline.

## Detection Latencies

| Condition | Metric | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | Detected by |
|---|---|---:|---:|---:|---:|---:|---|
| `baseline` | `telemetry_loss` | 20 | 504.4 | 508.7 | 508.7 | 508.7 | - |
| `baseline` | `heartbeat_loss` | 20 | 256.0 | 256.0 | 256.0 | 256.0 | - |
| `baseline` | `heartbeat_loss_fault_to_transition` | 20 | 247.4 | 254.5 | 254.6 | 254.6 | - |
| `baseline` | `worker_crash` | 20 | 8.0 | 11.6 | 12.5 | 12.5 | WORKER_CRASH 20 |
| `cpu_stress` | `telemetry_loss` | 20 | 504.0 | 509.1 | 509.6 | 509.6 | - |
| `cpu_stress` | `heartbeat_loss` | 20 | 256.0 | 260.0 | 260.0 | 260.0 | - |
| `cpu_stress` | `heartbeat_loss_fault_to_transition` | 20 | 249.1 | 259.4 | 259.7 | 259.7 | - |
| `cpu_stress` | `worker_crash` | 20 | 247.0 | 259.4 | 259.9 | 259.9 | HB_STALE 20 |

Under equal-priority CPU load, process teardown of the crashed worker runs at the worker's priority, so detection can fall back to the heartbeat deadline; the safety island reaches FAILSAFE either way.

## Fault Suite Results (remote)

| id | name | outcome | host-observed detect (ms) | recovery, target clock (ms) |
|---|---|---|---:|---:|
| `F01` | `gps_degradation` | `pass` | 0.0 | 1040.0 |
| `F02` | `telemetry_timeout` | `pass` | 600.7 | 2140.0 |
| `F03` | `estimator_heartbeat_timeout` | `pass` | 258.6 | 2480.0 |
| `F04` | `estimator_crash` | `pass` | 0.0 | 2240.0 |
| `F05` | `nan_command` | `pass` | 21.8 | 0.0 |
| `F06` | `infinity_command` | `pass` | 0.0 | 0.0 |
| `F07` | `extreme_velocity` | `pass` | 21.8 | 0.0 |
| `F08` | `duplicate_telemetry` | `pass` | 63.2 | 0.0 |
| `F09` | `out_of_order_telemetry` | `pass` | 62.2 | 0.0 |
| `F10` | `stale_telemetry` | `pass` | 22.4 | 0.0 |
| `F11` | `udp_link_interruption` | `pass` | 1000.7 | 2540.0 |
| `F12` | `repeated_worker_crashes` | `pass` | 840.2 | 2020.0 |
| `F13` | `recovery_lockout` | `pass` | 839.9 | 2020.0 |
| `F14` | `worker_restart` | `pass` | 276.3 | 2260.0 |
| `F15` | `invalid_protocol_version` | `pass` | 62.4 | 0.0 |
| `F16` | `bad_crc` | `pass` | 42.2 | 0.0 |
| `F17` | `truncated_datagram` | `pass` | 41.8 | 0.0 |
| `F18` | `duplicate_proposal` | `pass` | 105.3 | 0.0 |

In remote mode, `host-observed detect (ms)` is measured on the host from sending the fault to observing the result (including network transit and 10 Hz `STATUS` sampling), whereas `recovery, target clock (ms)` is measured on the target clock from transition timestamps; see the Detection Latencies table above for target-clock detection numbers.

## Known Limitations

- Single target: measurements were collected on a single target configuration.
- Sample size: `n` per metric is as measured; with small sample counts, nearest-rank `p99` is close to or equal to the observed maximum.
- Observed maxima are empirical measurements from the recorded runs, not guaranteed worst-case execution or latency bounds.
- No QNX-vs-Linux comparison was made.
- Detection latency includes the `10 ms` safety-loop quantisation.
