"""Regression tests for the must-fix A3 host audit findings (1 and 2).

Both drive the DEV stand-in directly (no sockets) so the QNX-matching
behaviour is checked without waiting on a real fault-runner cycle.
"""

import unittest

from host import ngproto
from host.dev.fake_target import FakeTarget
from host.ngproto import (
    ACT_HOLD,
    ACT_PASS,
    MSG_PROPOSAL,
    MSG_TELEMETRY,
    MODE_MISSION,
    Proposal,
    R_NONFINITE,
    ST_FAILSAFE,
    ST_NORMAL,
    Telemetry,
)


def _telemetry(seq, t_us, **overrides):
    values = dict(alt_m=10.0, gps_quality=95, nav_confidence=95,
                  flight_mode=MODE_MISSION)
    values.update(overrides)
    frame = ngproto.encode(MSG_TELEMETRY, seq, t_us, Telemetry(**values))
    return ngproto.decode(frame)


def _proposal(seq, t_us, **overrides):
    frame = ngproto.encode(MSG_PROPOSAL, seq, t_us, Proposal(vx=1.0, **overrides))
    return ngproto.decode(frame)


class StandInQnxParityTest(unittest.TestCase):
    def test_telemetry_only_never_reaches_normal(self):
        """A3 finding 1: no heartbeat ever means hb_age is stale, not zero."""
        target = FakeTarget()
        self.assertGreater(target._health(5_000_000).hb_age_ns, 250_000_000)

        for seq in range(1, 21):
            header, payload = _telemetry(seq, seq * 100_000)
            target._on_telemetry(header, payload, None)

        self.assertEqual(target.state, ST_FAILSAFE)
        self.assertNotEqual(target.last_decision.action, ACT_PASS)

        # No heartbeat ever received is reported as the 1000000 ms sentinel.
        target._send_status(2_000_000, None)
        self.assertIn("hb_age_ms=1000000", target.last_status)

    def test_telemetry_does_not_fake_recovery_from_nan_command(self):
        """A3 finding 2: a telemetry frame alone must never emit PASS."""
        target = FakeTarget()
        for seq in range(1, 25):
            t_us = seq * 100_000
            header, payload = _telemetry(seq, t_us)
            target._on_telemetry(header, payload, None)
            header, payload = _proposal(seq, t_us)
            target._on_proposal(header, payload, None)
        self.assertEqual(target.state, ST_NORMAL)

        header, payload = _proposal(25, 2_500_000, vz=float("nan"))
        target._on_proposal(header, payload, None)
        self.assertEqual(target.last_decision.action, ACT_HOLD)
        self.assertEqual(target.last_decision.reason, R_NONFINITE)

        header, payload = _telemetry(26, 2_600_000)
        target._on_telemetry(header, payload, None)
        self.assertEqual(target.last_decision.action, ACT_HOLD)
        self.assertEqual(target.last_decision.reason, R_NONFINITE)


if __name__ == "__main__":
    unittest.main()
