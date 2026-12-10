"""Unit tests for the minimal MAVLink v2 codec and PX4 SITL adapter (no network)."""

import math
from pathlib import Path
import unittest

from host import ngproto
from host.sitl import mavlink_min
from host.sitl.px4_adapter import Px4Adapter, replay

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_BIN = REPO_ROOT / "host" / "tests" / "data" / "px4_sample.bin"


class _DummyBridge:
    def __init__(self):
        self.telemetry_frames = []
        self.decisions = []

    def send_telemetry(self, telemetry, t_us=None, seq=None, send=True):
        frame = ngproto.encode_telemetry(len(self.telemetry_frames) + 1, 0, telemetry)
        self.telemetry_frames.append((telemetry, frame))
        return frame


class MavlinkMinTest(unittest.TestCase):
    def setUp(self):
        mavlink_min.reset_stats()

    def test_heartbeat_round_trip_and_bad_crc_drop(self):
        frame = mavlink_min.encode_message(
            mavlink_min.MSG_HEARTBEAT,
            seq=7,
            sysid=1,
            compid=1,
            custom_mode=0x04030201,
            type=2,
            autopilot=12,
            base_mode=0x81,
            system_status=4,
            mavlink_version=3,
        )
        parsed = mavlink_min.parse_frames(frame)
        self.assertEqual(len(parsed), 1)
        msgid, sysid, compid, payload = parsed[0]
        self.assertEqual((msgid, sysid, compid), (mavlink_min.MSG_HEARTBEAT, 1, 1))
        self.assertEqual(payload["custom_mode"], 0x04030201)
        self.assertEqual(payload["type"], 2)
        self.assertEqual(payload["autopilot"], 12)
        self.assertEqual(payload["base_mode"], 0x81)
        self.assertEqual(payload["system_status"], 4)
        self.assertEqual(payload["mavlink_version"], 3)
        self.assertEqual(mavlink_min.STATS["bad_crc"], 0)

        # Flip one payload byte (byte 10 is start of payload).
        corrupted = bytearray(frame)
        corrupted[10] ^= 0x01
        self.assertEqual(mavlink_min.parse_frames(bytes(corrupted)), [])
        self.assertEqual(mavlink_min.STATS["bad_crc"], 1)

    def test_truncated_payload_zero_padding(self):
        # All floats zero, time_boot_ms non-zero -> trailing zero bytes removed.
        frame = mavlink_min.encode_message(
            mavlink_min.MSG_LOCAL_POSITION_NED,
            seq=1,
            sysid=1,
            compid=1,
            truncate=True,
            time_boot_ms=12345,
            x=0.0,
            y=0.0,
            z=0.0,
            vx=0.0,
            vy=0.0,
            vz=0.0,
        )
        # Payload length byte (index 1) should be <= 4 (only time_boot_ms).
        self.assertLessEqual(frame[1], 4)

        parsed = mavlink_min.parse_frames(frame)
        self.assertEqual(len(parsed), 1)
        msgid, _sysid, _compid, payload = parsed[0]
        self.assertEqual(msgid, mavlink_min.MSG_LOCAL_POSITION_NED)
        self.assertEqual(payload["time_boot_ms"], 12345)
        for key in ("x", "y", "z", "vx", "vy", "vz"):
            self.assertEqual(payload[key], 0.0)

    def test_encode_velocity_setpoint_round_trip(self):
        frame = mavlink_min.encode_velocity_setpoint(
            seq=12,
            sysid=255,
            compid=190,
            target_sys=1,
            target_comp=1,
            time_boot_ms=987654,
            vx=1.25,
            vy=-2.5,
            vz=0.375,
            yaw_rate=-0.125,
        )
        parsed = mavlink_min.parse_frames(frame)
        self.assertEqual(len(parsed), 1)
        msgid, sysid, compid, payload = parsed[0]
        self.assertEqual(msgid, mavlink_min.MSG_SET_POSITION_TARGET_LOCAL_NED)
        self.assertEqual((sysid, compid), (255, 190))
        self.assertEqual(payload["time_boot_ms"], 987654)
        self.assertEqual(payload["target_system"], 1)
        self.assertEqual(payload["target_component"], 1)
        self.assertEqual(payload["coordinate_frame"], 1)
        self.assertEqual(payload["type_mask"], 0x05C7)
        self.assertAlmostEqual(payload["vx"], 1.25, delta=1e-6)
        self.assertAlmostEqual(payload["vy"], -2.5, delta=1e-6)
        self.assertAlmostEqual(payload["vz"], 0.375, delta=1e-6)
        self.assertAlmostEqual(payload["yaw_rate"], -0.125, delta=1e-6)


class Px4AdapterTest(unittest.TestCase):
    def setUp(self):
        mavlink_min.reset_stats()

    def test_replay_px4_sample_bin(self):
        self.assertTrue(SAMPLE_BIN.is_file(), f"missing {SAMPLE_BIN}")

        bridge = _DummyBridge()
        adapter = Px4Adapter(bridge)
        counts = {
            mavlink_min.MSG_HEARTBEAT: 0,
            mavlink_min.MSG_GPS_RAW_INT: 0,
            mavlink_min.MSG_LOCAL_POSITION_NED: 0,
        }
        mapped_telems = []

        for idx, datagram in enumerate(replay(SAMPLE_BIN)):
            for msgid, _sysid, _compid, _payload in mavlink_min.parse_frames(datagram):
                if msgid in counts:
                    counts[msgid] += 1
            telem = adapter.handle_datagram(datagram, now=idx * 0.025)
            if telem is not None:
                mapped_telems.append(telem)

        self.assertGreaterEqual(counts[mavlink_min.MSG_LOCAL_POSITION_NED], 100)
        self.assertGreaterEqual(counts[mavlink_min.MSG_HEARTBEAT], 10)
        self.assertGreaterEqual(counts[mavlink_min.MSG_GPS_RAW_INT], 100)
        self.assertEqual(mavlink_min.STATS["bad_crc"], 0)
        self.assertGreater(len(mapped_telems), 0)

        for seq, telem in enumerate(mapped_telems, start=1):
            for field in (
                "pos_n",
                "pos_e",
                "pos_d",
                "vel_n",
                "vel_e",
                "vel_d",
                "alt_m",
            ):
                self.assertTrue(math.isfinite(getattr(telem, field)), field)
            # Same range checks and wire encoding as host/ngproto.py.
            frame = ngproto.encode_telemetry(seq, seq * 20_000, telem)
            self.assertGreater(len(frame), 0)
            _hdr, body = ngproto.decode(frame)
            decoded = ngproto.decode_telemetry(body)
            self.assertEqual(decoded.gps_quality, telem.gps_quality)
            self.assertEqual(decoded.nav_confidence, telem.nav_confidence)
            self.assertEqual(decoded.estimator_health, ngproto.EST_OK)
            self.assertIn(
                decoded.flight_mode, (ngproto.MODE_GROUND, ngproto.MODE_MISSION)
            )

    def test_decision_forwarding_rules(self):
        bridge = _DummyBridge()
        adapter = Px4Adapter(bridge)
        sent_frames = []
        adapter._send_px4 = sent_frames.append

        # PASS forwards decision velocities
        adapter.handle_decision(
            ngproto.Decision(
                state=ngproto.ST_NORMAL,
                action=ngproto.ACT_PASS,
                vx=2.0,
                vy=-1.0,
                vz=0.5,
                yaw_rate=0.25,
            )
        )
        # CLAMP forwards clamped velocities
        adapter.handle_decision(
            ngproto.Decision(
                state=ngproto.ST_DEGRADED,
                action=ngproto.ACT_CLAMP,
                vx=1.5,
                vy=0.0,
                vz=0.0,
                yaw_rate=0.0,
            )
        )
        # HOLD sends zero velocity
        adapter.handle_decision(
            ngproto.Decision(
                state=ngproto.ST_FAILSAFE,
                action=ngproto.ACT_HOLD,
                vx=9.0,
                vy=9.0,
                vz=9.0,
                yaw_rate=1.0,
            )
        )
        # LAND, RTL, DISARM are logged and not sent
        for act in (ngproto.ACT_LAND, ngproto.ACT_RTL, ngproto.ACT_DISARM):
            res = adapter.handle_decision(
                ngproto.Decision(state=ngproto.ST_FAILSAFE, action=act)
            )
            self.assertIsNone(res)

        self.assertEqual(len(sent_frames), 3)
        self.assertEqual(
            list(adapter.logged_actions),
            [ngproto.ACT_LAND, ngproto.ACT_RTL, ngproto.ACT_DISARM],
        )

        # Verify HOLD frame has zero velocity
        parsed_hold = mavlink_min.parse_frames(sent_frames[2])
        self.assertEqual(len(parsed_hold), 1)
        hold_payload = parsed_hold[0][3]
        self.assertEqual(hold_payload["vx"], 0.0)
        self.assertEqual(hold_payload["vy"], 0.0)
        self.assertEqual(hold_payload["vz"], 0.0)
        self.assertEqual(hold_payload["yaw_rate"], 0.0)


if __name__ == "__main__":
    unittest.main()
