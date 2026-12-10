"""Unit tests for host.tests.measure and tools.make_results (no network)."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from host import ngproto
from host.tests.measure import (
    FAULT_ID_EST_CRASH,
    LOOP_TIMING_KEYS,
    MeasurementSession,
    compute_detected_by_counts,
    compute_stats,
    nearest_rank_percentile,
    parse_loop_timing,
)
from host.tests.remote_target import RemoteTarget
from tools.make_results import main as make_results_main, render_results


class TestLoopTimingParsing(unittest.TestCase):
    def test_parse_loop_timing_includes_window_and_ns_fields(self):
        pairs = {
            "misses": "1",
            "min_per_us": "9900",
            "max_per_us": "10100",
            "max_late_us": "50",
            "max_exec_us": "12",
            "max_exec_ns": "12345",
            "p99_exec_us": "9",
            "p99_exec_ns": "9876",
            "window_ticks": "4321",
            "loop_seq": "99999",
        }
        timing = parse_loop_timing(pairs)
        self.assertEqual(timing["window_ticks"], 4321)
        self.assertEqual(timing["max_exec_ns"], 12345)
        self.assertEqual(timing["p99_exec_ns"], 9876)
        self.assertEqual(timing["max_exec_us"], 12)
        self.assertEqual(timing["p99_exec_us"], 9)
        self.assertEqual(timing["loop_seq"], 99999)
        for key in ("window_ticks", "max_exec_ns", "p99_exec_ns", "loop_seq"):
            self.assertIn(key, LOOP_TIMING_KEYS)


class TestPercentileAndStats(unittest.TestCase):
    def test_nearest_rank_percentile_known_lists(self):
        self.assertIsNone(nearest_rank_percentile([], 50))
        self.assertEqual(nearest_rank_percentile([42], 50), 42)
        self.assertEqual(nearest_rank_percentile([42], 99), 42)

        vals_10 = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
        self.assertEqual(nearest_rank_percentile(vals_10, 50), 50)
        self.assertEqual(nearest_rank_percentile(vals_10, 95), 100)
        self.assertEqual(nearest_rank_percentile(vals_10, 99), 100)

        vals_20 = [i * 100 for i in range(1, 21)]
        self.assertEqual(nearest_rank_percentile(vals_20, 50), 1000)
        self.assertEqual(nearest_rank_percentile(vals_20, 95), 1900)
        self.assertEqual(nearest_rank_percentile(vals_20, 99), 2000)

    def test_compute_stats_with_null_samples(self):
        samples = [510_000, None, 505_000, 520_000, None, 500_000]
        stats = compute_stats(samples)
        self.assertEqual(stats["n"], 4)
        self.assertEqual(stats["min"], 500_000)
        self.assertEqual(stats["max"], 520_000)
        self.assertEqual(stats["p50"], 505_000)
        self.assertEqual(stats["p95"], 520_000)
        self.assertEqual(stats["p99"], 520_000)
        self.assertIn("nearest-rank", stats["note"].lower())

    def test_compute_stats_all_null(self):
        stats = compute_stats([None, None, None])
        self.assertEqual(stats["n"], 0)
        self.assertIsNone(stats["p50"])
        self.assertIsNone(stats["p95"])
        self.assertIsNone(stats["p99"])
        self.assertIsNone(stats["max"])
        self.assertIsNone(stats["min"])


class TestMakeResults(unittest.TestCase):
    def _synthetic_measurement(self):
        return {
            "generated": "2026-12-10T01:00:00+00:00",
            "target": "qnx-pi5",
            "reps": 2,
            "window_s": 5.0,
            "conditions": {
                "baseline": {
                    "loop_timing": {
                        "misses": 0,
                        "min_per_us": 9950,
                        "max_per_us": 10050,
                        "max_late_us": 45,
                        "max_exec_us": 120,
                        "max_exec_ns": 120000,
                        "p99_exec_us": 95,
                        "p99_exec_ns": 95000,
                        "window_ticks": 500,
                        "loop_seq": 5000,
                    },
                    "metrics": {
                        "telemetry_loss": {
                            "unit": "us",
                            "stats": compute_stats([505_000, 515_000]),
                            "samples": [],
                        },
                        "heartbeat_loss": {
                            "unit": "us",
                            "stats": compute_stats([255_000, None]),
                            "samples": [],
                        },
                        "worker_crash": {
                            "unit": "us",
                            "stats": compute_stats([8_000, 12_000]),
                            "detected_by_counts": {"WORKER_CRASH": 2},
                            "samples": [],
                        },
                    },
                    "resets_performed": 0,
                },
                "cpu_stress": {
                    "loop_timing": {
                        "misses": 1,
                        "min_per_us": 9900,
                        "max_per_us": 10200,
                        "max_late_us": 180,
                        "max_exec_us": 240,
                        "max_exec_ns": 240000,
                        "p99_exec_us": 210,
                        "p99_exec_ns": 210000,
                        "window_ticks": 1000,
                        "loop_seq": 10000,
                    },
                    "metrics": {
                        "telemetry_loss": {
                            "unit": "us",
                            "stats": compute_stats([510_000, 520_000]),
                            "samples": [],
                        },
                        "heartbeat_loss": {
                            "unit": "us",
                            "stats": compute_stats([260_000, 270_000]),
                            "samples": [],
                        },
                        "worker_crash": {
                            "unit": "us",
                            "stats": compute_stats([250_000, 255_000]),
                            "detected_by_counts": {"HB_STALE": 2},
                            "samples": [],
                        },
                    },
                    "resets_performed": 1,
                },
            },
        }

    def _synthetic_faults(self):
        return {
            "generated": "2026-12-10T01:05:00+00:00",
            "target": "qnx-pi5",
            "results": [
                {
                    "id": "F01",
                    "name": "gps_degradation",
                    "outcome": "pass",
                    "detect_ms": 20.0,
                    "recovery_ms": 1020.0,
                },
                {
                    "id": "F02",
                    "name": "telemetry_timeout",
                    "outcome": "pass",
                    "detect_ms": 510.5,
                    "recovery_ms": 2020.0,
                },
            ],
        }

    def test_make_results_cli_writes_expected_tables(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            meas_path = tmp / "measurement.json"
            faults_path = tmp / "faults.json"
            out_path = tmp / "RESULTS.md"

            meas_path.write_text(
                json.dumps(self._synthetic_measurement()), encoding="utf-8"
            )
            faults_path.write_text(
                json.dumps(self._synthetic_faults()), encoding="utf-8"
            )

            rc = make_results_main([
                str(meas_path),
                "--faults", str(faults_path),
                "--out", str(out_path),
            ])
            self.assertEqual(rc, 0)
            md = out_path.read_text(encoding="utf-8")

        self.assertIn("`qnx-pi5`", md)
        self.assertIn("| Window ticks since timing reset (`window_ticks`) | 500 | 1000 |", md)
        self.assertIn("| Lifetime loop_seq (`loop_seq`) | 5000 | 10000 |", md)
        self.assertIn("| Deadline misses (`misses`) | 0 | 1 |", md)
        self.assertIn("| Max execution time (`max_exec_ns`, ns) | 120000 | 240000 |", md)
        self.assertIn("| p99 execution time (`p99_exec_ns`, ns) | 95000 | 210000 |", md)
        self.assertIn(
            "| `baseline` | `telemetry_loss` | 2 | 505.0 | 515.0 | 515.0 | 515.0 | - |",
            md,
        )
        self.assertIn(
            "| `baseline` | `heartbeat_loss` | 1 | 255.0 | 255.0 | 255.0 | 255.0 | - |",
            md,
        )
        self.assertIn(
            "| `baseline` | `worker_crash` | 2 | 8.0 | 12.0 | 12.0 | 12.0 | WORKER_CRASH 2 |",
            md,
        )
        self.assertIn(
            "| `cpu_stress` | `worker_crash` | 2 | 250.0 | 255.0 | 255.0 | 255.0 | HB_STALE 2 |",
            md,
        )
        self.assertIn(
            "Under equal-priority CPU load, process teardown of the crashed worker "
            "runs at the worker's priority, so detection can fall back to the "
            "heartbeat deadline; the safety island reaches FAILSAFE either way.",
            md,
        )
        self.assertIn("ClockPeriod", md)
        self.assertIn("artifacts/target_tests/pidin_priorities.txt", md)
        self.assertIn("## Fault Suite Results\n", md)
        self.assertIn(
            "| id | name | outcome | host-observed detect (ms) | recovery, target clock (ms) |",
            md,
        )
        self.assertIn("Detection Latencies", md)
        self.assertIn("| `F01` | `gps_degradation` | `pass` | 20.0 | 1020.0 |", md)
        self.assertIn("| `F02` | `telemetry_timeout` | `pass` | 510.5 | 2020.0 |", md)
        self.assertIn("10 ms", md)
        self.assertIn("250 ms", md)
        self.assertIn("500 ms", md)
        self.assertIn("No QNX-vs-Linux comparison", md)

    def test_render_results_includes_fault_mode_in_heading(self):
        faults = self._synthetic_faults()
        faults["mode"] = "remote"
        md = render_results(self._synthetic_measurement(), faults=faults)
        self.assertIn("## Fault Suite Results (remote)", md)

    def test_render_results_without_faults(self):
        md = render_results(self._synthetic_measurement(), faults=None)
        self.assertNotIn("## Fault Suite Results", md)
        self.assertIn("## Known Limitations", md)

    def test_render_results_prints_na_for_counter_only_faults(self):
        faults = self._synthetic_faults()
        faults["mode"] = "remote"
        faults["results"].extend([
            {
                "id": "F08",
                "name": "duplicate_telemetry",
                "reason_source": "counter",
                "outcome": "pass",
                "detect_ms": "n/a (counter)",
                "recovery_ms": 0.0,
            },
            {
                "id": "F09",
                "name": "out_of_order_telemetry",
                "outcome": "pass",
                "detect_ms": 0.0,
                "recovery_ms": 0.0,
            },
            {
                "id": "F17",
                "name": "truncated_datagram",
                "reason_source": "counter",
                "outcome": "pass",
                "detect_ms": "n/a (counter)",
                "recovery_ms": 0.0,
            },
        ])
        md = render_results(self._synthetic_measurement(), faults=faults)
        self.assertIn("| `F01` | `gps_degradation` | `pass` | 20.0 | 1020.0 |", md)
        self.assertIn("| `F08` | `duplicate_telemetry` | `pass` | n/a | 0.0 |", md)
        self.assertIn("| `F09` | `out_of_order_telemetry` | `pass` | n/a | 0.0 |", md)
        self.assertIn("| `F17` | `truncated_datagram` | `pass` | n/a | 0.0 |", md)

    def test_make_results_cli_includes_kernel_trace_when_trace_given(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            meas_path = tmp / "measurement.json"
            trace_path = tmp / "summary.txt"
            out_path = tmp / "RESULTS.md"

            meas_path.write_text(
                json.dumps(self._synthetic_measurement()), encoding="utf-8"
            )
            trace_text = (
                "== baseline (baseline.kev)\n"
                "activation period: min 9997.9  p50 10000.0  p99 10001.1  max 10001.3 us (n=199)\n"
            )
            trace_path.write_text(trace_text, encoding="utf-8")

            rc = make_results_main([
                str(meas_path),
                "--trace", str(trace_path),
                "--out", str(out_path),
            ])
            self.assertEqual(rc, 0)
            md = out_path.read_text(encoding="utf-8")

        self.assertIn("## Kernel trace (tracelogger)", md)
        self.assertIn("tracelogger -s 2", md)
        self.assertIn("traceprinter", md)
        self.assertIn("tools/trace_summary.py", md)
        self.assertIn(
            "activation period: min 9997.9  p50 10000.0  p99 10001.1  max 10001.3 us (n=199)",
            md,
        )
        self.assertIn("samples", md)


class _FakeBridge:
    def __init__(self, statuses, on_send=None, on_fault=None):
        self.statuses = list(statuses)
        self.t_us = 1_000_000
        self.sent_telemetry = 0
        self.sent_proposals = 0
        self.sent_faults = []
        self._on_send = on_send
        self._on_fault = on_fault

    def send_telemetry(self, telemetry, t_us=None):
        self.sent_telemetry += 1
        if t_us is not None:
            self.t_us = max(self.t_us, int(t_us))
        if self._on_send is not None:
            self._on_send(self)

    def send_proposal(self, proposal, t_us=None):
        self.sent_proposals += 1
        if t_us is not None:
            self.t_us = max(self.t_us, int(t_us))

    def send_fault(self, name):
        self.sent_faults.append(name)
        if self._on_fault is not None:
            self._on_fault(self, name)


class TestMeasurementSession(unittest.TestCase):
    def test_ensure_normal_ignores_stale_periodic_status_before_transition(self):
        initial_statuses = [
            "t_us=1000000 state=NORMAL telem_age_us=10000 hb_age_us=10000",
            "event=transition n=1 t_us=1510000 from=NORMAL to=FAILSAFE reason=TELEM_STALE",
        ]

        def on_send(b):
            if b.sent_telemetry == 2:
                b.statuses.append(
                    "t_us=1600000 state=FAILSAFE telem_age_us=10000 hb_age_us=10000"
                )
            elif b.sent_telemetry == 4:
                b.statuses.append(
                    "event=transition n=2 t_us=2550000 from=FAILSAFE to=NORMAL reason=RECOVERY"
                )
            elif b.sent_telemetry == 5:
                b.statuses.append(
                    "t_us=2600000 state=NORMAL telem_age_us=10000 hb_age_us=10000"
                )

        bridge = _FakeBridge(initial_statuses, on_send=on_send)
        target = RemoteTarget(bridge)
        # Confirm the stale condition: RemoteTarget.state is still ST_NORMAL
        # because the transition frame at index 1 does not update _state.
        self.assertEqual(target.state, ngproto.ST_NORMAL)

        session = MeasurementSession(bridge, target)
        with mock.patch("host.tests.measure.time.sleep"):
            resets = session.ensure_normal(max_wait_s=2.0)

        self.assertEqual(resets, 0)
        self.assertEqual(bridge.sent_telemetry, 5)
        self.assertEqual(target.state, ngproto.ST_NORMAL)

    def test_ensure_normal_times_out_when_only_stale_normal_exists(self):
        bridge = _FakeBridge([
            "t_us=1000000 state=NORMAL telem_age_us=10000 hb_age_us=10000",
            "event=transition n=1 t_us=1510000 from=NORMAL to=FAILSAFE reason=TELEM_STALE",
        ])
        target = RemoteTarget(bridge)
        session = MeasurementSession(bridge, target)
        with mock.patch("host.tests.measure.time.sleep"):
            with self.assertRaises(RuntimeError):
                session.ensure_normal(max_wait_s=0.05)

    def test_timeout_sample_records_last_three_statuses(self):
        statuses = [
            "t_us=1000000 state=FAILSAFE telem_age_us=510000",
            "event=transition n=1 t_us=1500000 from=FAILSAFE to=NORMAL reason=RECOVERY",
            "t_us=2000000 state=NORMAL telem_age_us=10000",
            "t_us=2200000 state=NORMAL telem_age_us=10000",
        ]
        bridge = _FakeBridge(statuses)
        target = RemoteTarget(bridge)
        session = MeasurementSession(bridge, target)

        with mock.patch.object(session, "wait_transition", return_value=(None, None)):
            samples, resets = session.measure_telemetry_loss(1)

        self.assertEqual(resets, 0)
        self.assertEqual(len(samples), 1)
        self.assertIsNone(samples[0]["value_us"])
        self.assertEqual(samples[0]["reason"], "timeout")
        self.assertEqual(samples[0]["last_status"], statuses[-3:])

    def test_worker_crash_accepts_worker_crash_and_hb_stale(self):
        rep_idx = [0]

        def on_fault(b, name):
            if name != "estimator_crash":
                return
            rep_idx[0] += 1
            if rep_idx[0] == 1:
                b.statuses.append(
                    "event=transition n=10 t_us=2010000 from=NORMAL to=FAILSAFE reason=WORKER_CRASH"
                )
                b.statuses.append(
                    f"t_us=2020000 state=FAILSAFE fault_id={FAULT_ID_EST_CRASH} fault_t_us=2000000"
                )
            else:
                b.statuses.append(
                    "event=transition n=11 t_us=3250000 from=NORMAL to=FAILSAFE reason=HB_STALE"
                )
                b.statuses.append(
                    f"t_us=3260000 state=FAILSAFE fault_id={FAULT_ID_EST_CRASH} fault_t_us=3000000"
                )

        bridge = _FakeBridge(
            ["t_us=1000000 state=NORMAL telem_age_us=10000 hb_age_us=10000"],
            on_fault=on_fault,
        )
        target = RemoteTarget(bridge)
        session = MeasurementSession(bridge, target)

        with mock.patch.object(session, "_maybe_reset_before_supervisor_fault", return_value=0):
            with mock.patch("host.tests.measure.time.sleep"):
                samples, resets = session.measure_worker_crash(2)

        self.assertEqual(resets, 0)
        self.assertEqual(len(samples), 2)
        self.assertEqual(samples[0]["value_us"], 10_000)
        self.assertEqual(samples[0]["detected_by"], "WORKER_CRASH")
        self.assertEqual(samples[1]["value_us"], 250_000)
        self.assertEqual(samples[1]["detected_by"], "HB_STALE")
        self.assertEqual(
            compute_detected_by_counts(samples),
            {"WORKER_CRASH": 1, "HB_STALE": 1},
        )

    def test_maybe_reset_before_supervisor_fault_threshold_one(self):
        bridge_zero = _FakeBridge([
            "t_us=1000000 state=NORMAL restarts=0 telem_age_us=10000 hb_age_us=10000"
        ])
        session_zero = MeasurementSession(bridge_zero, RemoteTarget(bridge_zero))
        with mock.patch.object(session_zero, "ensure_normal", return_value=0) as ens:
            session_zero._maybe_reset_before_supervisor_fault()
        ens.assert_called_once_with(force_reset=False)

        bridge_one = _FakeBridge([
            "t_us=1000000 state=NORMAL restarts=1 telem_age_us=10000 hb_age_us=10000"
        ])
        session_one = MeasurementSession(bridge_one, RemoteTarget(bridge_one))
        with mock.patch.object(session_one, "ensure_normal", return_value=1) as ens:
            session_one._maybe_reset_before_supervisor_fault()
        ens.assert_called_once_with(force_reset=True)

        bridge_lockout = _FakeBridge([
            "t_us=1000000 state=RECOVERY_LOCKOUT restarts=0 telem_age_us=10000 hb_age_us=10000"
        ])
        session_lockout = MeasurementSession(
            bridge_lockout, RemoteTarget(bridge_lockout)
        )
        with mock.patch.object(session_lockout, "ensure_normal", return_value=1) as ens:
            session_lockout._maybe_reset_before_supervisor_fault()
        ens.assert_called_once_with(force_reset=True)


if __name__ == "__main__":
    unittest.main()
