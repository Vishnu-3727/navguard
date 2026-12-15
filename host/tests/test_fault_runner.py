"""Regression tests for fault_runner."""

import unittest

from host import ngproto
from host.bridge.qnx_bridge import QnxBridge
from host.dev.fake_target import FakeTarget
from host.tests import fault_runner
from host.ngproto import Proposal, Telemetry

HOST = "127.0.0.1"
TARGET_PORT = 47930
BRIDGE_PORT = 47931
TIMEOUT = 2.0


class F22DetectTimingCase(unittest.TestCase):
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

    def tearDown(self):
        self.bridge.stop()
        self.target.stop()

    def test_f22_detect_uses_first_transition_not_end_of_breach(self):
        f22 = next(f for f in fault_runner.FAULTS if f.id == "F22")
        results = fault_runner.run_faults(
            self.bridge, target=self.target, faults=[f22]
        )
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result["outcome"], "pass", result)
        # The geofence transition happens on the first bad telemetry tick
        # (simulated ~100 ms), but the breach is injected for 2 s. Detection
        # latency must come from the first transition, not the end of the loop.
        self.assertIsInstance(result["detect_ms"], (int, float))
        self.assertLess(
            result["detect_ms"],
            500.0,
            f"detect_ms should reflect first transition, got {result['detect_ms']}",
        )
        # Recovery must still be measured from end of breach (after ~2 s of bad
        # telemetry) through FAILSAFE->DEGRADED->NORMAL holds.
        self.assertGreaterEqual(result["recovery_ms"], 2000.0)


if __name__ == "__main__":
    unittest.main()
