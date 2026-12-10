# NavGuard Measurement Results

## Environment

| Field | Value |
|---|---|
| Target | `qnx` |
| Date (UTC) | `2026-12-10T11:47:13.935248+00:00` |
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
| Loop ticks (`loop_seq`) | 1104326 | 1126654 |
| Deadline misses (`misses`) | 0 | 0 |
| Min period (`min_per_us`, us) | 9998 | 9997 |
| Max period (`max_per_us`, us) | 10001 | 10002 |
| Max release lateness (`max_late_us`, us) | 814 | 814 |
| Max execution time (`max_exec_us`, us) | 0 | 0 |
| p99 execution time (`p99_exec_us`, us) | 0 | 0 |

Execution time is reported in whole microseconds, so values below 1 us read `0`; the measured maximum release lateness was 814 us, below the 1 ms system tick (`ClockPeriod` 1 ms on this target, `artifacts/target_tests/pidin_priorities.txt`), and is not a missed deadline.

## Detection Latencies

| Condition | Metric | n | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | Detected by |
|---|---|---:|---:|---:|---:|---:|---|
| `baseline` | `telemetry_loss` | 20 | 505.1 | 507.2 | 509.6 | 509.6 | - |
| `baseline` | `heartbeat_loss` | 20 | 251.0 | 251.0 | 260.0 | 260.0 | - |
| `baseline` | `heartbeat_loss_fault_to_transition` | 20 | 241.2 | 249.2 | 250.2 | 250.2 | - |
| `baseline` | `worker_crash` | 20 | 8.8 | 12.7 | 13.0 | 13.0 | WORKER_CRASH 20 |
| `cpu_stress` | `telemetry_loss` | 20 | 504.4 | 509.3 | 509.7 | 509.7 | - |
| `cpu_stress` | `heartbeat_loss` | 20 | 253.7 | 260.0 | 260.0 | 260.0 | - |
| `cpu_stress` | `heartbeat_loss_fault_to_transition` | 20 | 250.5 | 254.9 | 256.2 | 256.2 | - |
| `cpu_stress` | `worker_crash` | 20 | 247.6 | 258.3 | 259.2 | 259.2 | HB_STALE 20 |

Under equal-priority CPU load, process teardown of the crashed worker runs at the worker's priority, so detection can fall back to the heartbeat deadline; the safety island reaches FAILSAFE either way.

## Fault Suite Results (remote)

| id | name | outcome | host-observed detect (ms) | recovery, target clock (ms) |
|---|---|---|---:|---:|
| `F01` | `gps_degradation` | `pass` | 0.0 | 1050.0 |
| `F02` | `telemetry_timeout` | `pass` | 631.1 | 2170.0 |
| `F03` | `estimator_heartbeat_timeout` | `pass` | 239.7 | 2470.0 |
| `F04` | `estimator_crash` | `pass` | 0.0 | 2280.0 |
| `F05` | `nan_command` | `pass` | 0.0 | 0.0 |
| `F06` | `infinity_command` | `pass` | 21.6 | 0.0 |
| `F07` | `extreme_velocity` | `pass` | 0.0 | 0.0 |
| `F08` | `duplicate_telemetry` | `pass` | 21.3 | 0.0 |
| `F09` | `out_of_order_telemetry` | `pass` | 0.0 | 0.0 |
| `F10` | `stale_telemetry` | `pass` | 84.2 | 0.0 |
| `F11` | `udp_link_interruption` | `pass` | 1002.1 | 2560.0 |
| `F12` | `repeated_worker_crashes` | `pass` | 840.6 | 2030.0 |
| `F13` | `recovery_lockout` | `pass` | 839.5 | 2020.0 |
| `F14` | `worker_restart` | `pass` | 286.2 | 2280.0 |
| `F15` | `invalid_protocol_version` | `pass` | 22.0 | 0.0 |
| `F16` | `bad_crc` | `pass` | 44.1 | 0.0 |
| `F17` | `truncated_datagram` | `pass` | 0.0 | 0.0 |
| `F18` | `duplicate_proposal` | `pass` | 85.7 | 0.0 |
| `F19` | `safety_rm_restart` | `pass` | 252.1 | 2230.8 |

In remote mode, `host-observed detect (ms)` is measured on the host from sending the fault to observing the result (including network transit and 10 Hz `STATUS` sampling), whereas `recovery, target clock (ms)` is measured on the target clock from transition timestamps; see the Detection Latencies table above for target-clock detection numbers.

## Known Limitations

- Single target: measurements were collected on a single target configuration.
- Sample size: `n` per metric is as measured; with small sample counts, nearest-rank `p99` is close to or equal to the observed maximum.
- Observed maxima are empirical measurements from the recorded runs, not guaranteed worst-case execution or latency bounds.
- No QNX-vs-Linux comparison was made.
- Detection latency includes the `10 ms` safety-loop quantisation.

## Kernel trace (tracelogger)

Captured with `tracelogger -s 2` on the instrumented kernel (`procnto-smp-instr`), decoded with `traceprinter`, and summarised by `tools/trace_summary.py`.

```text
QNX 8.0 kernel event trace of the safety_rm loop thread (pid 17035297 tid 2, SCHED_FIFO 50), Raspberry Pi 5, 2026-12-10.
Captured on target: tracelogger -s 2 -f <file>.kev (instrumented procnto-smp-instr). Decoded on host: traceprinter -f <file>.kev.
Summary: python tools/trace_summary.py <decoded.txt> 17035297 2

== baseline (baseline.kev)
activation period: min 9997.9  p50 10000.0  p99 10001.1  max 10001.3 us (n=199)
ready-to-running (scheduling latency): min 0.4  p50 0.7  p99 0.9  max 1.0 us (n=200)
running-to-sleep (loop body incl. kernel calls): min 1.0  p50 1.5  p99 3.1  max 6.6 us (n=200)
busiest pids by THRUNNING events: [('1', 6607), ('147474', 802), ('17035297', 760), ('17293339', 489), ('17244185', 400)]

== cpu_stress (cpu_stress.kev; cpu_hog 4 threads SCHED_RR 10, pid 17666080)
activation period: min 9998.7  p50 10000.0  p99 10001.2  max 10001.3 us (n=198)
ready-to-running (scheduling latency): min 0.4  p50 0.6  p99 1.0  max 1.1 us (n=199)
running-to-sleep (loop body incl. kernel calls): min 1.0  p50 2.0  p99 3.0  max 3.0 us (n=199)
busiest pids by THRUNNING events: [('17666080', 5196), ('1', 3105), ('17035297', 718), ('147474', 442), ('17244185', 398)]
```

These 2 s trace windows are empirical samples, not worst-case execution or latency bounds.
