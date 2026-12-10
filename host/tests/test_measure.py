"""Unit tests for host.tests.measure and tools.make_results (no network)."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from host.tests.measure import compute_stats, nearest_rank_percentile
from tools.make_results import main as make_results_main, render_results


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
                        "p99_exec_us": 95,
                        "loop_seq": 500,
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
                        "p99_exec_us": 210,
                        "loop_seq": 1000,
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
        self.assertIn("| Deadline misses (`misses`) | 0 | 1 |", md)
        self.assertIn("| Max execution time (`max_exec_us`, us) | 120 | 240 |", md)
        self.assertIn(
            "| `baseline` | `telemetry_loss` | 2 | 505.0 | 515.0 | 515.0 | 515.0 |",
            md,
        )
        self.assertIn(
            "| `baseline` | `heartbeat_loss` | 1 | 255.0 | 255.0 | 255.0 | 255.0 |",
            md,
        )
        self.assertIn("| `F01` | `gps_degradation` | `pass` | 20.0 | 1020.0 |", md)
        self.assertIn("| `F02` | `telemetry_timeout` | `pass` | 510.5 | 2020.0 |", md)
        self.assertIn("10 ms", md)
        self.assertIn("250 ms", md)
        self.assertIn("500 ms", md)
        self.assertIn("No QNX-vs-Linux comparison", md)

    def test_render_results_without_faults(self):
        md = render_results(self._synthetic_measurement(), faults=None)
        self.assertNotIn("## Fault Suite Results", md)
        self.assertIn("## Known Limitations", md)


if __name__ == "__main__":
    unittest.main()
