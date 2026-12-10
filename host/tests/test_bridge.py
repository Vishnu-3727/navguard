"""Task 8: bridge, dev stand-in and fault runner on localhost UDP."""

import threading
import unittest

from host import ngproto
from host.ngproto import (
    ACT_HOLD,
    ACT_PASS,
    Proposal,
    R_NONFINITE,
    ST_NORMAL,
    Telemetry,
)
from host.bridge.qnx_bridge import BoundedHistory, QnxBridge
from host.dev.fake_target import DEV_BANNER, FakeTarget
from host.tests import fault_runner

HOST = "127.0.0.1"
TARGET_PORT = 47910
BRIDGE_PORT = 47911
TIMEOUT = 2.0


class BridgeCase(unittest.TestCase):
    def setUp(self):
        self.target = FakeTarget(bind_host=HOST, bind_port=TARGET_PORT)
        self.target.start()
        self.bridge = QnxBridge(
            target_host=HOST,
            target_port=TARGET_PORT,
            bind_host=HOST,
            listen_port=BRIDGE_PORT,
        )
        self.bridge.start()
        self.t_us = 0

    def tearDown(self):
        self.bridge.stop()
        self.target.stop()
        self.assertFalse(self.bridge.is_alive(), "bridge thread still running")
        self.assertFalse(self.target.is_alive(), "fake target thread still running")

    def warm(self, ticks=30, require_normal=True):
        # Like safety_rm, the stand-in starts in FAILSAFE (no heartbeat yet)
        # and needs about 2.1 s (FAILSAFE -> DEGRADED -> NORMAL) to reach NORMAL.
        start = len(self.bridge.decisions)
        for _ in range(ticks):
            self.t_us += 100_000
            self.bridge.send_telemetry(
                Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                          flight_mode=ngproto.MODE_MISSION),
                t_us=self.t_us,
            )
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)
        self.assertTrue(
            self.bridge.wait_decisions(start + 2 * ticks, timeout=TIMEOUT),
            "dev stand-in did not drain the warm-up",
        )
        if require_normal:
            self.assertIsNotNone(
                self.bridge.wait_decision(
                    lambda d: d.state == ST_NORMAL, timeout=TIMEOUT
                ),
                "warm-up did not reach NORMAL",
            )

    def test_normal_flight_gives_normal_decisions(self):
        self.warm()
        decision = self.bridge.wait_decision(
            lambda d: d.state == ST_NORMAL, timeout=TIMEOUT
        )
        self.assertIsNotNone(decision, "no NORMAL decision received")
        self.assertEqual(decision.action, ACT_PASS)

    def test_f05_nan_proposal_holds_nonfinite(self):
        self.warm()
        start = len(self.bridge.decisions)
        self.bridge.inject_nonfinite(t_us=self.t_us + 100_000)
        decision = self.bridge.wait_decision(
            lambda d: d.action == ACT_HOLD, timeout=TIMEOUT, start=start
        )
        self.assertIsNotNone(decision, "no HOLD decision for the NaN proposal")
        self.assertEqual(decision.state, ST_NORMAL)
        self.assertEqual(decision.reason, R_NONFINITE)

    def test_f08_duplicate_is_rejected(self):
        self.warm()
        before = self.target.stats["duplicate_rejected"]
        base = self.bridge.proposal_seq
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=self.t_us + 100_000, seq=base
        )
        self.bridge.send_frame(frame)
        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.stats["duplicate_rejected"] > before,
                timeout=TIMEOUT,
            ),
            "duplicate was not counted as rejected",
        )

    def test_status_carries_dev_stand_in_banner(self):
        self.warm(1, require_normal=False)
        status = self.bridge.wait_status(
            lambda s: DEV_BANNER in s, timeout=TIMEOUT
        )
        self.assertIsNotNone(status, "no status with the dev banner")
        self.assertIn("DEV STAND-IN (not QNX)", status)

    def test_f01_stale_sender_timestamp_is_rejected(self):
        self.warm()
        newest = self.target.last_telem_us
        self.assertIsNotNone(newest, "no accepted telemetry during warm-up")
        before = self.target.stats["stale_rejected"]
        self.bridge.send_telemetry(
            Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                      flight_mode=ngproto.MODE_MISSION),
            t_us=newest - 600_000,
        )
        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.stats["stale_rejected"] > before,
                timeout=TIMEOUT,
            ),
            "600 ms old sender timestamp was not rejected as stale",
        )

    def test_f09_out_of_order_telemetry_is_rejected(self):
        self.warm()
        before = self.target.stats["old_rejected"]
        base = self.bridge.telemetry_seq
        telemetry = Telemetry(alt_m=10.0, gps_quality=95, nav_confidence=95,
                              flight_mode=ngproto.MODE_MISSION)
        self.bridge.send_telemetry(telemetry, t_us=self.t_us + 100_000,
                                   seq=base + 2)
        self.bridge.send_telemetry(telemetry, t_us=self.t_us + 100_000,
                                   seq=base + 1)
        self.assertTrue(
            self.target.wait_until(
                lambda: self.target.stats["old_rejected"] > before,
                timeout=TIMEOUT,
            ),
            "n+1 arriving after n+2 was not rejected as old",
        )

    def test_fault_runner_labels_from_status(self):
        results = fault_runner.run_faults(self.bridge, self.target)
        self.assertEqual(len(results), 19)
        ids = [r["id"] for r in results]
        self.assertEqual(ids, [f"F{i:02d}" for i in range(1, 20)])
        for result in results:
            self.assertEqual(result["target"], "dev-stand-in")
            self.assertIn(result["outcome"], ("pass", "fail", "inconclusive"))
            self.assertIn("detect_ms", result)
            self.assertIn("recovery_ms", result)
        by_id = {r["id"]: r for r in results}
        for fault_id in ("F05", "F08", "F09", "F10", "F18", "F19"):
            self.assertEqual(by_id[fault_id]["outcome"], "pass", fault_id)
        self.assertEqual(
            [r["id"] for r in results if r["outcome"] == "pass"], ids
        )

    def test_f19_safety_rm_restart_passes_on_stand_in(self):
        self.assertIn("safety_rm_crash", ngproto.FAULT_WORDS)
        f19 = [f for f in fault_runner.FAULTS if f.id == "F19"]
        self.assertEqual(len(f19), 1)
        results = fault_runner.run_faults(self.bridge, self.target, faults=f19)
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res["id"], "F19")
        self.assertEqual(res["outcome"], "pass", res)
        self.assertTrue(res["recovery"]["ok"])
        self.assertLessEqual(res["recovery_ms"], 6000.0)

    def test_label_option_is_not_accepted(self):
        with self.assertRaises(SystemExit):
            fault_runner.main(["--dry-list", "--label", "lies"])

    def test_dry_list_prints_f01_to_f19(self):
        text = fault_runner.format_dry_list()
        for i in range(1, 20):
            self.assertIn(f"F{i:02d}", text)
        self.assertIn("NONFINITE", text)
        self.assertIn("SIGKILLs safety_rm", text)

    def test_concurrent_send_proposal_unique_seqs(self):
        barrier = threading.Barrier(2)
        results = [[], []]

        def worker(idx):
            barrier.wait()
            for _ in range(200):
                frame = self.bridge.send_proposal(Proposal(vx=1.0), send=False)
                header, _ = ngproto.decode(frame)
                results[idx].append(header.seq)

        threads = [
            threading.Thread(target=worker, args=(0,)),
            threading.Thread(target=worker, args=(1,)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=TIMEOUT)
            self.assertFalse(t.is_alive(), "worker thread did not finish")

        all_seqs = results[0] + results[1]
        self.assertEqual(len(all_seqs), 400)
        self.assertEqual(len(set(all_seqs)), 400)

    def test_history_bounded_after_10000_decisions_and_saved_index_slices(self):
        bridge = QnxBridge(history_limit=2000)
        saved_idx = None
        for i in range(10_000):
            dec = ngproto.Decision(
                state=ST_NORMAL,
                action=ACT_PASS,
                reason=ngproto.R_NONE,
                loop_seq=i,
            )
            frame = ngproto.encode_decision(i + 1, (i + 1) * 1000, dec)
            bridge._dispatch(frame)
            if i == 9949:
                saved_idx = len(bridge.decisions)

        self.assertEqual(len(bridge.decisions), 10_000)
        self.assertEqual(bridge.decisions.buffered_count, 2000)
        tail = bridge.decisions[saved_idx:]
        self.assertEqual(len(tail), 50)
        self.assertEqual([d.loop_seq for d in tail], list(range(9950, 10_000)))

        # None guards when no proposal frame has been sent yet
        self.assertIsNone(bridge.inject_bad_version())
        self.assertIsNone(bridge.inject_bad_crc())

    def test_bounded_history_concurrent_append_and_iterate(self):
        hist = BoundedHistory(maxlen=50)
        errors = []
        done = threading.Event()

        def writer():
            try:
                for i in range(5000):
                    hist.append(i)
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)
            finally:
                done.set()

        t = threading.Thread(target=writer, daemon=True)
        t.start()
        try:
            while not done.is_set():
                for _ in hist:
                    pass
                for _ in reversed(hist):
                    pass
                _ = hist.slice_from(0)
        except Exception as exc:  # pragma: no cover - failure path
            errors.append(exc)
        t.join(timeout=TIMEOUT)
        self.assertEqual(errors, [])
        self.assertEqual(len(hist), 5000)


class FaultRunnerMainCase(unittest.TestCase):
    def test_main_runs_on_dev_stand_in(self):
        # Covers the CLI path (banner, target setup, report) that
        # run_faults() tests skip; a lost import once broke it.
        self.assertEqual(fault_runner.main(["--only", "F16"]), 0)


if __name__ == "__main__":
    unittest.main()
