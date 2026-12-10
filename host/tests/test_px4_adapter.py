"""Unit tests for the minimal MAVLink v2 codec and PX4 SITL adapter (no network)."""

import math
from pathlib import Path
import struct
import unittest

from host import ngproto
from host.sitl import mavlink_min
from host.sitl import px4_demo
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

    def test_command_long_round_trip(self):
        frame = mavlink_min.encode_command_long(
            seq=4,
            sysid=255,
            compid=190,
            target_sys=1,
            target_comp=1,
            command=mavlink_min.MAV_CMD_DO_SET_MODE,
            param1=1.0,
            param2=6.0,
            param3=-0.5,
            param7=12.25,
            confirmation=2,
        )
        parsed = mavlink_min.parse_frames(frame)
        self.assertEqual(len(parsed), 1)
        msgid, sysid, compid, payload = parsed[0]
        self.assertEqual(msgid, mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual((sysid, compid), (255, 190))
        self.assertEqual(payload["command"], mavlink_min.MAV_CMD_DO_SET_MODE)
        self.assertEqual(payload["target_system"], 1)
        self.assertEqual(payload["target_component"], 1)
        self.assertEqual(payload["confirmation"], 2)
        self.assertAlmostEqual(payload["param1"], 1.0, delta=1e-6)
        self.assertAlmostEqual(payload["param2"], 6.0, delta=1e-6)
        self.assertAlmostEqual(payload["param3"], -0.5, delta=1e-6)
        self.assertEqual(payload["param4"], 0.0)
        self.assertAlmostEqual(payload["param7"], 12.25, delta=1e-6)

        # Truncated zero-tail round trip (e.g. ARM with only param1=1).
        arm_frame = mavlink_min.encode_command_long(
            seq=5,
            sysid=255,
            compid=190,
            target_sys=1,
            target_comp=1,
            command=mavlink_min.MAV_CMD_COMPONENT_ARM_DISARM,
            param1=1.0,
        )
        arm_parsed = mavlink_min.parse_frames(arm_frame)
        self.assertEqual(len(arm_parsed), 1)
        self.assertEqual(arm_parsed[0][3]["command"], 400)
        self.assertAlmostEqual(arm_parsed[0][3]["param1"], 1.0, delta=1e-6)
        self.assertEqual(arm_parsed[0][3]["param2"], 0.0)

    def test_command_ack_parse(self):
        # Full v2 payload with extension fields.
        full_payload = struct.pack("<HBBiBB", 176, 1, 50, -4, 255, 190)
        frame = mavlink_min.encode_frame(
            mavlink_min.MSG_COMMAND_ACK,
            seq=9,
            sysid=1,
            compid=1,
            payload=full_payload,
            truncate=True,
        )
        parsed = mavlink_min.parse_frames(frame)
        self.assertEqual(len(parsed), 1)
        msgid, sysid, compid, payload = parsed[0]
        self.assertEqual((msgid, sysid, compid), (mavlink_min.MSG_COMMAND_ACK, 1, 1))
        self.assertEqual(payload["command"], 176)
        self.assertEqual(payload["result"], 1)
        self.assertEqual(payload["progress"], 50)
        self.assertEqual(payload["result_param2"], -4)
        self.assertEqual(payload["target_system"], 255)
        self.assertEqual(payload["target_component"], 190)

        # Base-only / zero-trimmed payload (result=0).
        base_payload = struct.pack("<H", 400)
        base_frame = mavlink_min.encode_frame(
            mavlink_min.MSG_COMMAND_ACK,
            seq=10,
            sysid=1,
            compid=1,
            payload=base_payload,
            truncate=False,
        )
        parsed_base = mavlink_min.parse_frames(base_frame)
        self.assertEqual(len(parsed_base), 1)
        ack = parsed_base[0][3]
        self.assertEqual(ack["command"], 400)
        self.assertEqual(ack["result"], 0)
        self.assertEqual(ack["progress"], 0)
        self.assertEqual(ack["result_param2"], 0)

        # Corrupted CRC is rejected.
        bad = bytearray(frame)
        bad[-1] ^= 0x01
        self.assertEqual(mavlink_min.parse_frames(bytes(bad)), [])
        self.assertEqual(mavlink_min.STATS["bad_crc"], 1)

    def test_encode_heartbeat_helper(self):
        frame = mavlink_min.encode_heartbeat(seq=3, sysid=255, compid=190)
        parsed = mavlink_min.parse_frames(frame)
        self.assertEqual(len(parsed), 1)
        msgid, sysid, compid, payload = parsed[0]
        self.assertEqual((msgid, sysid, compid), (mavlink_min.MSG_HEARTBEAT, 255, 190))
        self.assertEqual(payload["type"], mavlink_min.MAV_TYPE_ONBOARD_CONTROLLER)
        self.assertEqual(payload["autopilot"], mavlink_min.MAV_AUTOPILOT_INVALID)
        self.assertEqual(payload["mavlink_version"], 3)
        self.assertEqual(payload["custom_mode"], 0)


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
        # LAND and RTL map to COMMAND_LONG on action change; DISARM is logged only.
        for act in (ngproto.ACT_LAND, ngproto.ACT_RTL):
            res = adapter.handle_decision(
                ngproto.Decision(state=ngproto.ST_FAILSAFE, action=act)
            )
            self.assertIsNotNone(res)
        res_disarm = adapter.handle_decision(
            ngproto.Decision(state=ngproto.ST_FAILSAFE, action=ngproto.ACT_DISARM)
        )
        self.assertIsNone(res_disarm)

        self.assertEqual(len(sent_frames), 5)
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

        # Verify LAND and RTL frames are COMMAND_LONG with expected MAV_CMD IDs.
        parsed_land = mavlink_min.parse_frames(sent_frames[3])
        self.assertEqual(parsed_land[0][0], mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual(parsed_land[0][3]["command"], mavlink_min.MAV_CMD_NAV_LAND)
        parsed_rtl = mavlink_min.parse_frames(sent_frames[4])
        self.assertEqual(parsed_rtl[0][0], mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual(
            parsed_rtl[0][3]["command"], mavlink_min.MAV_CMD_NAV_RETURN_TO_LAUNCH
        )

    def test_land_rtl_mapped_once_per_change(self):
        bridge = _DummyBridge()
        adapter = Px4Adapter(bridge)
        sent_frames = []
        adapter._send_px4 = sent_frames.append

        sequence = [
            ngproto.ACT_LAND,
            ngproto.ACT_LAND,
            ngproto.ACT_LAND,
            ngproto.ACT_RTL,
            ngproto.ACT_RTL,
            ngproto.ACT_HOLD,
            ngproto.ACT_LAND,
            ngproto.ACT_PASS,
            ngproto.ACT_RTL,
            ngproto.ACT_RTL,
        ]
        results = [
            adapter.handle_decision(
                ngproto.Decision(state=ngproto.ST_FAILSAFE, action=act)
            )
            for act in sequence
        ]

        # Only indices 0 (LAND), 3 (RTL), 5 (HOLD), 6 (LAND), 7 (PASS), 8 (RTL) send.
        self.assertEqual(len(sent_frames), 6)
        self.assertIsNotNone(results[0])
        self.assertIsNone(results[1])
        self.assertIsNone(results[2])
        self.assertIsNotNone(results[3])
        self.assertIsNone(results[4])
        self.assertIsNotNone(results[5])
        self.assertIsNotNone(results[6])
        self.assertIsNotNone(results[7])
        self.assertIsNotNone(results[8])
        self.assertIsNone(results[9])

        decoded = [mavlink_min.parse_frames(f)[0] for f in sent_frames]
        self.assertEqual(decoded[0][0], mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual(decoded[0][3]["command"], mavlink_min.MAV_CMD_NAV_LAND)
        self.assertEqual(decoded[1][0], mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual(
            decoded[1][3]["command"], mavlink_min.MAV_CMD_NAV_RETURN_TO_LAUNCH
        )
        self.assertEqual(decoded[2][0], mavlink_min.MSG_SET_POSITION_TARGET_LOCAL_NED)
        self.assertEqual(decoded[3][0], mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual(decoded[3][3]["command"], mavlink_min.MAV_CMD_NAV_LAND)
        self.assertEqual(decoded[4][0], mavlink_min.MSG_SET_POSITION_TARGET_LOCAL_NED)
        self.assertEqual(decoded[5][0], mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual(
            decoded[5][3]["command"], mavlink_min.MAV_CMD_NAV_RETURN_TO_LAUNCH
        )

    def test_command_ack_tracking_and_send_helpers(self):
        bridge = _DummyBridge()
        adapter = Px4Adapter(bridge)
        sent_frames = []
        adapter._send_px4 = sent_frames.append

        ack_1 = mavlink_min.encode_message(
            mavlink_min.MSG_COMMAND_ACK,
            seq=1,
            sysid=1,
            compid=1,
            command=400,
            result=1,
        )
        ack_2 = mavlink_min.encode_message(
            mavlink_min.MSG_COMMAND_ACK,
            seq=2,
            sysid=1,
            compid=1,
            command=400,
            result=0,
        )
        ack_mode = mavlink_min.encode_message(
            mavlink_min.MSG_COMMAND_ACK,
            seq=3,
            sysid=1,
            compid=1,
            command=176,
            result=0,
        )
        adapter.handle_datagram(ack_1)
        self.assertEqual(adapter.get_command_ack(400)["result"], 1)
        adapter.handle_datagram(ack_2 + ack_mode)
        self.assertEqual(adapter.get_command_ack(400)["result"], 0)
        self.assertEqual(adapter.get_command_ack(176)["result"], 0)
        self.assertEqual(adapter.get_command_ack_count(400), 2)

        adapter.send_heartbeat()
        adapter.send_command_long(400, (1.0,))
        self.assertEqual(len(sent_frames), 2)
        hb_parsed = mavlink_min.parse_frames(sent_frames[0])[0]
        self.assertEqual(hb_parsed[0], mavlink_min.MSG_HEARTBEAT)
        self.assertEqual(hb_parsed[3]["type"], mavlink_min.MAV_TYPE_ONBOARD_CONTROLLER)
        self.assertEqual(hb_parsed[3]["autopilot"], mavlink_min.MAV_AUTOPILOT_INVALID)
        cmd_parsed = mavlink_min.parse_frames(sent_frames[1])[0]
        self.assertEqual(cmd_parsed[0], mavlink_min.MSG_COMMAND_LONG)
        self.assertEqual(cmd_parsed[3]["command"], 400)
        self.assertAlmostEqual(cmd_parsed[3]["param1"], 1.0, delta=1e-6)


class Px4DemoEvaluationTest(unittest.TestCase):
    def test_extract_state_transitions_parses_state_field(self):
        statuses = [
            "target=qnx state=INIT gps=100",
            "event=transition n=1 from=INIT to=DEGRADED reason=NONE",
            "target=qnx state=DEGRADED gps=100",
            "target=qnx state=NORMAL gps=100",
            "target=qnx state=NORMAL gps=100",
            "target=qnx state=FAILSAFE gps=100",
        ]
        summary = px4_demo.extract_state_transitions(statuses)
        self.assertEqual(
            summary["states_seen"], ["INIT", "DEGRADED", "NORMAL", "FAILSAFE"]
        )
        self.assertEqual(
            summary["transitions"],
            [
                {"from": "INIT", "to": "DEGRADED"},
                {"from": "DEGRADED", "to": "NORMAL"},
                {"from": "NORMAL", "to": "FAILSAFE"},
            ],
        )
        self.assertEqual(summary["final_state"], "FAILSAFE")

    def test_phase_evaluators_pass_and_fail(self):
        self.assertTrue(
            px4_demo.evaluate_phase_a({"got_local_pos": True, "proposals_sent": 20})[
                "passed"
            ]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_a({"got_local_pos": False, "proposals_sent": 20})[
                "passed"
            ]
        )

        self.assertTrue(
            px4_demo.evaluate_phase_b(
                {
                    "arm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 0}}],
                    "offboard_acks": [
                        {"attempt": 1, "ack": {"command": 176, "result": 1}},
                        {"attempt": 2, "ack": {"command": 176, "result": 0}},
                    ],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_b(
                {
                    "arm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 1}}],
                    "offboard_acks": [{"attempt": 1, "ack": {"command": 176, "result": 0}}],
                }
            )["passed"]
        )

        self.assertTrue(
            px4_demo.evaluate_phase_c(
                {"samples": [{"alt_m": 0.2}, {"alt_m": 5.1}]}
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_c(
                {"samples": [{"alt_m": 0.2}, {"alt_m": 4.5}]}
            )["passed"]
        )

        self.assertTrue(
            px4_demo.evaluate_phase_d(
                {
                    "action_counts": {"PASS": 320},
                    "leg_max_speeds_mps": [2.8, 3.0, 2.6, 2.9],
                }
            )["passed"]
        )
        self.assertTrue(
            px4_demo.evaluate_phase_d(
                {
                    "action_counts": {"PASS": 320},
                    "leg_max_speeds_mps": [2.30, 2.41, 2.40, 2.43],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_d(
                {
                    "action_counts": {"PASS": 300, "CLAMP": 2},
                    "leg_max_speeds_mps": [2.8, 3.0, 2.6, 2.9],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_d(
                {
                    "action_counts": {"PASS": 320},
                    "leg_max_speeds_mps": [2.8, 1.9, 2.7, 2.8],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_d({"action_counts": {"PASS": 320}})["passed"]
        )

        self.assertTrue(
            px4_demo.evaluate_phase_e(
                {
                    "clamp_speed_count": 80,
                    "max_decision_horiz_speed_mps": 10.0,
                    "samples": [{"vx": 10.2, "vy": 0.0, "alt_m": 5.0}],
                }
            )["passed"]
        )
        self.assertTrue(
            px4_demo.evaluate_phase_e(
                {
                    "decisions": [
                        ngproto.Decision(
                            state=ngproto.ST_NORMAL,
                            action=ngproto.ACT_CLAMP,
                            reason=ngproto.R_SPEED,
                            vx=10.0,
                            vy=0.0,
                        )
                    ],
                    "samples": [{"vx": 10.4, "vy": 0.0, "alt_m": 5.0}],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_e(
                {
                    "action_counts": {"CLAMP": 80},
                    "clamp_speed_count": 0,
                    "max_decision_horiz_speed_mps": 10.0,
                    "samples": [{"vx": 9.9, "vy": 0.0, "alt_m": 5.0}],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_e(
                {
                    "clamp_speed_count": 70,
                    "max_decision_horiz_speed_mps": 10.1,
                    "samples": [{"vx": 9.9, "vy": 0.0, "alt_m": 5.0}],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_e(
                {
                    "clamp_speed_count": 80,
                    "max_decision_horiz_speed_mps": 10.0,
                    "samples": [{"vx": 10.6, "vy": 0.0, "alt_m": 5.0}],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_e(
                {
                    "action_counts": {"PASS": 80},
                    "clamp_speed_count": 0,
                    "max_decision_horiz_speed_mps": 15.0,
                    "samples": [{"vx": 14.8, "vy": 0.0, "alt_m": 5.0}],
                }
            )["passed"]
        )

        fault_pass = px4_demo.evaluate_phase_f(
            {
                "duration_s": 6.0,
                "state_transitions": [
                    {"from": "NORMAL", "to": "FAILSAFE", "t_s": 0.04},
                    {"from": "FAILSAFE", "to": "DEGRADED", "t_s": 1.30},
                    {"from": "DEGRADED", "to": "NORMAL", "t_s": 4.20},
                ],
                "states_seen": ["NORMAL", "FAILSAFE", "DEGRADED", "NORMAL"],
                "final_state": "NORMAL",
                "decisions": [
                    ngproto.Decision(
                        state=ngproto.ST_FAILSAFE,
                        action=ngproto.ACT_HOLD,
                        vx=0.0,
                        vy=0.0,
                    ),
                    ngproto.Decision(
                        state=ngproto.ST_DEGRADED,
                        action=ngproto.ACT_CLAMP,
                        reason=ngproto.R_SPEED,
                        vx=2.0,
                        vy=0.0,
                    ),
                ],
                "samples": [
                    {"t_s": 0.0, "horiz_speed": 3.0},
                    {"t_s": 0.4, "horiz_speed": 2.4},
                    {"t_s": 1.2, "horiz_speed": 1.2},
                    {"t_s": 2.1, "horiz_speed": 1.9},
                    {"t_s": 4.5, "horiz_speed": 2.8},
                ],
            }
        )
        self.assertTrue(fault_pass["passed"])
        self.assertAlmostEqual(fault_pass["failsafe_duration_s"], 1.26, places=4)
        self.assertAlmostEqual(fault_pass["degraded_duration_s"], 2.90, places=4)
        self.assertAlmostEqual(fault_pass["speed_at_fault_mps"], 3.0, places=4)
        self.assertAlmostEqual(fault_pass["min_failsafe_horiz_speed_mps"], 1.2, places=4)
        self.assertAlmostEqual(fault_pass["fault_to_speed_drop_0_5_s"], 0.4, places=4)
        self.assertAlmostEqual(fault_pass["max_degraded_px4_speed_mps"], 1.9, places=4)

        # Fail: never left NORMAL.
        self.assertFalse(
            px4_demo.evaluate_phase_f(
                {
                    "state_transitions": [],
                    "states_seen": ["NORMAL"],
                    "final_state": "NORMAL",
                    "action_counts": {"PASS": 40},
                }
            )["passed"]
        )
        # Fail: no HOLD decisions while FAILSAFE.
        self.assertFalse(
            px4_demo.evaluate_phase_f(
                {
                    "state_transitions": [
                        {"from": "NORMAL", "to": "FAILSAFE", "t_s": 0.04},
                        {"from": "FAILSAFE", "to": "DEGRADED", "t_s": 1.30},
                        {"from": "DEGRADED", "to": "NORMAL", "t_s": 4.20},
                    ],
                    "states_seen": ["NORMAL", "FAILSAFE", "DEGRADED", "NORMAL"],
                    "final_state": "NORMAL",
                    "decisions": [
                        ngproto.Decision(
                            state=ngproto.ST_FAILSAFE,
                            action=ngproto.ACT_PASS,
                            vx=3.0,
                            vy=0.0,
                        ),
                        ngproto.Decision(
                            state=ngproto.ST_DEGRADED,
                            action=ngproto.ACT_CLAMP,
                            vx=2.0,
                            vy=0.0,
                        ),
                    ],
                    "samples": [
                        {"t_s": 0.0, "horiz_speed": 3.0},
                        {"t_s": 1.0, "horiz_speed": 1.5},
                    ],
                }
            )["passed"]
        )
        # Fail: PX4 speed drop in FAILSAFE < 1.0 m/s.
        self.assertFalse(
            px4_demo.evaluate_phase_f(
                {
                    "state_transitions": [
                        {"from": "NORMAL", "to": "FAILSAFE", "t_s": 0.04},
                        {"from": "FAILSAFE", "to": "DEGRADED", "t_s": 1.30},
                        {"from": "DEGRADED", "to": "NORMAL", "t_s": 4.20},
                    ],
                    "states_seen": ["NORMAL", "FAILSAFE", "DEGRADED", "NORMAL"],
                    "final_state": "NORMAL",
                    "failsafe_hold_count": 20,
                    "max_degraded_decision_horiz_speed_mps": 2.0,
                    "samples": [
                        {"t_s": 0.0, "horiz_speed": 3.0},
                        {"t_s": 0.5, "horiz_speed": 2.4},
                        {"t_s": 1.2, "horiz_speed": 2.2},
                    ],
                }
            )["passed"]
        )
        # Fail: DEGRADED decision horizontal speed > 2.0 m/s.
        self.assertFalse(
            px4_demo.evaluate_phase_f(
                {
                    "state_transitions": [
                        {"from": "NORMAL", "to": "FAILSAFE", "t_s": 0.04},
                        {"from": "FAILSAFE", "to": "DEGRADED", "t_s": 1.30},
                        {"from": "DEGRADED", "to": "NORMAL", "t_s": 4.20},
                    ],
                    "states_seen": ["NORMAL", "FAILSAFE", "DEGRADED", "NORMAL"],
                    "final_state": "NORMAL",
                    "decisions": [
                        ngproto.Decision(
                            state=ngproto.ST_FAILSAFE,
                            action=ngproto.ACT_HOLD,
                            vx=0.0,
                            vy=0.0,
                        ),
                        ngproto.Decision(
                            state=ngproto.ST_DEGRADED,
                            action=ngproto.ACT_CLAMP,
                            vx=2.1,
                            vy=0.0,
                        ),
                    ],
                    "samples": [
                        {"t_s": 0.0, "horiz_speed": 3.0},
                        {"t_s": 1.0, "horiz_speed": 1.5},
                    ],
                }
            )["passed"]
        )
        # Fail: did not return to NORMAL.
        self.assertFalse(
            px4_demo.evaluate_phase_f(
                {
                    "duration_s": 6.0,
                    "state_transitions": [
                        {"from": "NORMAL", "to": "FAILSAFE", "t_s": 0.04},
                        {"from": "FAILSAFE", "to": "DEGRADED", "t_s": 1.30},
                    ],
                    "states_seen": ["NORMAL", "FAILSAFE", "DEGRADED"],
                    "final_state": "DEGRADED",
                    "failsafe_hold_count": 20,
                    "max_degraded_decision_horiz_speed_mps": 2.0,
                    "samples": [
                        {"t_s": 0.0, "horiz_speed": 3.0},
                        {"t_s": 1.0, "horiz_speed": 1.5},
                    ],
                }
            )["passed"]
        )

        self.assertTrue(
            px4_demo.evaluate_phase_g(
                {"final_state": "NORMAL", "recovered_to_normal": True}
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_g(
                {"final_state": "DEGRADED", "recovered_to_normal": False}
            )["passed"]
        )

        self.assertTrue(
            px4_demo.evaluate_phase_h(
                {
                    "max_alt_earlier_m": 5.2,
                    "samples": [{"alt_m": 2.0}, {"alt_m": 0.15}],
                    "disarm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 0}}],
                }
            )["passed"]
        )
        self.assertTrue(
            px4_demo.evaluate_phase_h(
                {
                    "samples": [{"alt_m": 4.2}, {"alt_m": 0.15}],
                    "disarm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 0}}],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_h(
                {
                    "max_alt_earlier_m": 0.2,
                    "samples": [{"alt_m": 0.1}, {"alt_m": 0.05}],
                    "disarm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 0}}],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_h(
                {
                    "samples": [{"alt_m": 3.0}, {"alt_m": 0.15}],
                    "disarm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 0}}],
                }
            )["passed"]
        )
        self.assertFalse(
            px4_demo.evaluate_phase_h(
                {
                    "max_alt_earlier_m": 5.0,
                    "samples": [{"alt_m": 1.5}],
                    "disarm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 0}}],
                }
            )["passed"]
        )
        auto_disarm_res = px4_demo.evaluate_phase_h(
            {
                "max_alt_earlier_m": 5.1,
                "samples": [{"alt_m": 2.0}, {"alt_m": 0.1}],
                "auto_disarmed": True,
                "disarm_cmd_sent": False,
                "disarm_method": "auto_disarm",
                "disarm_acks": [],
                "disarmed": True,
            }
        )
        self.assertTrue(auto_disarm_res["passed"])
        self.assertIn("auto_disarm", auto_disarm_res["observed"])

        cmd_disarm_res = px4_demo.evaluate_phase_h(
            {
                "max_alt_earlier_m": 5.1,
                "samples": [{"alt_m": 2.0}, {"alt_m": 0.1}],
                "auto_disarmed": False,
                "disarm_cmd_sent": True,
                "disarm_method": "command_disarm",
                "disarm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 0}}],
                "disarmed": True,
            }
        )
        self.assertTrue(cmd_disarm_res["passed"])
        self.assertIn("command_disarm", cmd_disarm_res["observed"])

        self.assertFalse(
            px4_demo.evaluate_phase_h(
                {
                    "max_alt_earlier_m": 5.1,
                    "samples": [{"alt_m": 2.0}, {"alt_m": 0.1}],
                    "auto_disarmed": False,
                    "disarm_cmd_sent": True,
                    "disarm_method": "not_disarmed",
                    "disarm_acks": [{"attempt": 1, "ack": {"command": 400, "result": 1}}],
                    "disarmed": False,
                }
            )["passed"]
        )

    def test_format_summary_txt_sanitizes_target(self):
        report = {
            "target": "<target>",
            "px4_version": px4_demo.format_px4_version(None),
            "note": "SIH host-planner run",
            "duration_scale": 0.5,
            "phases": [
                {
                    "name": "a_wait_px4_stream",
                    "expectation": "LOCAL_POSITION_NED within 30 s",
                    "observed": "got_local_pos=True, proposals=20",
                    "passed": True,
                }
            ],
        }
        txt = px4_demo.format_summary_txt(report)
        self.assertIn("px4_version=unknown", txt)
        self.assertIn("note=SIH host-planner run", txt)
        self.assertIn("target=<target>", txt)
        self.assertIn("a_wait_px4_stream:", txt)
        self.assertIn("PASS", txt)


if __name__ == "__main__":
    unittest.main()
