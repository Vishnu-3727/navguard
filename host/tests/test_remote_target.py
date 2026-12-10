"""Unit tests for RemoteTarget STATUS parsing and adapter behaviour (no network)."""

import threading
import time
import unittest

from host import ngproto
from host.tests.remote_target import RemoteTarget


class _FakeBridge:
    def __init__(self, statuses=None):
        self.statuses = list(statuses or [])
        self.sent_faults = []

    def send_fault(self, name, t_us=None, seq=None, send=True):
        self.sent_faults.append(name)


class RemoteTargetTests(unittest.TestCase):
    def test_periodic_status_parsing_and_stats_mapping(self):
        bridge = _FakeBridge(
            [
                "target=qnx state=NORMAL gps=95 conf=95 est=0 worker_alive=1 "
                "restarts=2 rx_ok=123 dup_rej=4 old_rej=5 stale_rej=6 "
                "crc_rej=2 bad_rej=3 rej_last=-6 fault_rx=1"
            ]
        )
        rt = RemoteTarget(bridge)

        self.assertTrue(rt.is_remote)
        self.assertIsNone(rt.last_telem_us)
        self.assertEqual(rt.state, ngproto.ST_NORMAL)
        self.assertEqual(rt.restarts_in_window, 2)
        self.assertEqual(
            rt.stats,
            {
                "accepted_frames": 123,
                "duplicate_rejected": 4,
                "old_rejected": 5,
                "stale_rejected": 6,
                "rejected_frames": 5,
            },
        )
        self.assertEqual(rt.last_reject, -6)

    def test_last_reject_zero_or_missing_becomes_none(self):
        bridge = _FakeBridge(
            [
                "target=qnx state=NORMAL rej_last=-3",
                "target=qnx state=NORMAL rej_last=0",
            ]
        )
        rt = RemoteTarget(bridge)
        self.assertIsNone(rt.last_reject)

        bridge.statuses.append("target=qnx state=DEGRADED rej_last=-1")
        rt.refresh()
        self.assertEqual(rt.last_reject, -1)

        bridge.statuses.append("target=qnx state=NORMAL")
        rt.refresh()
        self.assertIsNone(rt.last_reject)

    def test_event_transition_parsing_and_dedup_by_n(self):
        bridge = _FakeBridge(
            [
                "event=transition n=1 from=INIT to=NORMAL reason=NONE t_us=1000",
                "event=transition n=1 from=INIT to=NORMAL reason=NONE t_us=1000",
                "event=transition n=2 from=NORMAL to=DEGRADED reason=GPS t_us=2500",
            ]
        )
        rt = RemoteTarget(bridge)

        self.assertEqual(rt.transition_count, 2)
        self.assertEqual(len(rt.transitions), 2)

        t0, t1 = rt.transitions
        self.assertEqual(t0.from_state, ngproto.ST_INIT)
        self.assertEqual(t0.to_state, ngproto.ST_NORMAL)
        self.assertEqual(t0.reason, ngproto.R_NONE)
        self.assertEqual(t0.t_ns, 1_000_000)

        self.assertEqual(t1.from_state, ngproto.ST_NORMAL)
        self.assertEqual(t1.to_state, ngproto.ST_DEGRADED)
        self.assertEqual(t1.reason, ngproto.R_GPS)
        self.assertEqual(t1.t_ns, 2_500_000)

        # Duplicate n=2 arriving later is also ignored.
        bridge.statuses.append(
            "event=transition n=2 from=NORMAL to=DEGRADED reason=GPS t_us=2500"
        )
        rt.refresh()
        self.assertEqual(rt.transition_count, 2)

        # Restarted safety_rm resets n=1 at a newer t_us; must not be deduped.
        bridge.statuses.append(
            "event=transition n=1 from=INIT to=NORMAL reason=NONE t_us=5000"
        )
        rt.refresh()
        self.assertEqual(rt.transition_count, 3)
        self.assertEqual(rt.transitions[-1].t_ns, 5_000_000)

    def test_malformed_text_ignored(self):
        bridge = _FakeBridge(
            [
                "target=qnx state=NORMAL rx_ok=10 dup_rej=1 crc_rej=2 bad_rej=1 rej_last=-5",
                "",
                "not_a_kv_pair",
                "state=NO_SUCH_STATE rx_ok=not_an_int restarts=bad",
                "event=transition n=bad from=INIT to=NORMAL reason=NONE t_us=100",
                "event=transition n=1 from=BAD to=NORMAL reason=NONE t_us=100",
                "event=transition n=2 from=INIT to=NORMAL reason=BAD_REASON t_us=100",
                "event=transition n=3 from=INIT to=NORMAL reason=NONE t_us=bad",
            ]
        )
        rt = RemoteTarget(bridge)

        self.assertEqual(rt.state, ngproto.ST_NORMAL)
        self.assertEqual(rt.stats["accepted_frames"], 10)
        self.assertEqual(rt.stats["duplicate_rejected"], 1)
        self.assertEqual(rt.stats["rejected_frames"], 3)
        self.assertEqual(rt.restarts_in_window, 0)
        self.assertEqual(rt.transition_count, 0)

    def test_wait_until_timeout_and_success(self):
        bridge = _FakeBridge()
        rt = RemoteTarget(bridge)

        start = time.monotonic()
        ok = rt.wait_until(lambda: rt.stats["duplicate_rejected"] > 0, timeout=0.05)
        elapsed = time.monotonic() - start
        self.assertFalse(ok)
        self.assertGreaterEqual(elapsed, 0.04)

        def push_later():
            time.sleep(0.02)
            bridge.statuses.append("target=qnx state=NORMAL dup_rej=1")

        thread = threading.Thread(target=push_later, daemon=True)
        thread.start()
        self.assertTrue(
            rt.wait_until(lambda: rt.stats["duplicate_rejected"] == 1, timeout=0.5)
        )
        thread.join(timeout=1.0)

    def test_wait_until_calls_keepalive(self):
        bridge = _FakeBridge()
        calls = []
        rt = RemoteTarget(
            bridge, keepalive=lambda: calls.append(time.monotonic())
        )

        ok = rt.wait_until(lambda: False, timeout=0.06)
        self.assertFalse(ok)
        self.assertGreaterEqual(len(calls), 2)

    def test_worker_and_restart_controls(self):
        bridge = _FakeBridge()
        rt = RemoteTarget(bridge)

        rt.set_worker_alive(True)
        self.assertEqual(bridge.sent_faults, [])

        rt.set_worker_alive(False)
        self.assertEqual(bridge.sent_faults, ["estimator_crash"])

        bridge.sent_faults.clear()
        rt.set_restarts(0)
        rt.set_restarts(1)
        rt.set_restarts(2)
        self.assertEqual(bridge.sent_faults, [])


if __name__ == "__main__":
    unittest.main()
