"""Task 6: Python protocol mirror and cross-language golden test."""

import shutil
import struct
import subprocess
import unittest
import zlib
from pathlib import Path

from host import ngproto
from host.ngproto import (
    NgError,
    Telemetry,
    Proposal,
    Decision,
    E_SHORT,
    E_MAGIC,
    E_VERSION,
    E_TYPE,
    E_LEN,
    E_CRC,
    E_RANGE,
    MAGIC,
    VERSION,
    MSG_TELEMETRY,
    MSG_PROPOSAL,
    MSG_DECISION,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_BIN = REPO_ROOT / "qnx" / "tests" / "build" / "golden"

# Fixed values shared with qnx/tests/golden.c. The telemetry case is the worked
# example in protocol/protocol.md section 9.
GOLDEN_TELEMETRY = dict(
    seq=1,
    t_us=1700000000000000,
    telemetry=Telemetry(
        pos_n=12.5,
        pos_e=-34.25,
        pos_d=-8.0,
        vel_n=3.75,
        vel_e=-2.5,
        vel_d=0.5,
        alt_m=120.25,
        gps_quality=87,
        nav_confidence=93,
        estimator_health=0,
        flight_mode=2,
        status_flags=0xA5A5,
    ),
)
GOLDEN_PROPOSAL = dict(
    seq=7,
    t_us=1700000000000001,
    proposal=Proposal(
        vx=4.5, vy=-3.25, vz=0.75, yaw_rate=0.5, roll=0.1, pitch=-0.2
    ),
)
GOLDEN_DECISION = dict(
    seq=9,
    t_us=1700000000000002,
    decision=Decision(
        state=1,
        action=1,
        reason=4,
        vx=10.0,
        vy=0.0,
        vz=0.0,
        yaw_rate=0.0,
        loop_seq=12345,
    ),
)


def golden_python_lines():
    return [
        ngproto.encode(MSG_TELEMETRY, GOLDEN_TELEMETRY["seq"],
                       GOLDEN_TELEMETRY["t_us"],
                       GOLDEN_TELEMETRY["telemetry"]).hex(),
        ngproto.encode(MSG_PROPOSAL, GOLDEN_PROPOSAL["seq"],
                       GOLDEN_PROPOSAL["t_us"],
                       GOLDEN_PROPOSAL["proposal"]).hex(),
        ngproto.encode(MSG_DECISION, GOLDEN_DECISION["seq"],
                       GOLDEN_DECISION["t_us"],
                       GOLDEN_DECISION["decision"]).hex(),
    ]


class CrcTest(unittest.TestCase):
    def test_known_vector(self):
        self.assertEqual(ngproto.crc32(b"123456789"), 0xCBF43926)
        self.assertEqual(zlib.crc32(b"123456789") & 0xFFFFFFFF, 0xCBF43926)


class RoundTripTest(unittest.TestCase):
    def assert_payload_equal(self, got, want):
        for field in want.__dataclass_fields__:
            a, b = getattr(got, field), getattr(want, field)
            if isinstance(b, float):
                self.assertAlmostEqual(a, b, places=6, msg=field)
            else:
                self.assertEqual(a, b, field)

    def test_telemetry_round_trip(self):
        t = GOLDEN_TELEMETRY["telemetry"]
        frame = ngproto.encode(MSG_TELEMETRY, 1, 1000, t)
        header, payload = ngproto.decode(frame)
        self.assertEqual(header.magic, MAGIC)
        self.assertEqual(header.version, VERSION)
        self.assertEqual(header.msg_type, MSG_TELEMETRY)
        self.assertEqual(header.seq, 1)
        self.assertEqual(header.t_us, 1000)
        self.assertEqual(header.payload_len, 36)
        self.assert_payload_equal(ngproto.decode_telemetry(payload), t)

    def test_proposal_round_trip(self):
        p = GOLDEN_PROPOSAL["proposal"]
        frame = ngproto.encode(MSG_PROPOSAL, 2, 2000, p)
        header, payload = ngproto.decode(frame)
        self.assertEqual(header.payload_len, 24)
        self.assert_payload_equal(ngproto.decode_proposal(payload), p)

    def test_decision_round_trip(self):
        d = GOLDEN_DECISION["decision"]
        frame = ngproto.encode(MSG_DECISION, 3, 3000, d)
        header, payload = ngproto.decode(frame)
        self.assertEqual(header.payload_len, 24)
        self.assert_payload_equal(ngproto.decode_decision(payload), d)

    def test_first_bytes_big_endian(self):
        frame = ngproto.encode(MSG_TELEMETRY, 1, 0,
                               GOLDEN_TELEMETRY["telemetry"])
        self.assertEqual(frame[:4], b"\x4E\x47\x01\x01")


class ErrorTest(unittest.TestCase):
    def setUp(self):
        self.good = ngproto.encode(MSG_TELEMETRY, 1, 0,
                                   GOLDEN_TELEMETRY["telemetry"])

    def test_short(self):
        with self.assertRaises(NgError) as cm:
            ngproto.decode(b"\x00")
        self.assertEqual(cm.exception.code, E_SHORT)

    def test_bad_magic(self):
        bad = bytearray(self.good)
        bad[0] ^= 0xFF
        with self.assertRaises(NgError) as cm:
            ngproto.decode(bytes(bad))
        self.assertEqual(cm.exception.code, E_MAGIC)

    def test_bad_version(self):
        bad = bytearray(self.good)
        bad[2] = 2
        with self.assertRaises(NgError) as cm:
            ngproto.decode(bytes(bad))
        self.assertEqual(cm.exception.code, E_VERSION)

    def test_bad_type(self):
        bad = bytearray(self.good)
        bad[3] = 9
        with self.assertRaises(NgError) as cm:
            ngproto.decode(bytes(bad))
        self.assertEqual(cm.exception.code, E_TYPE)

    def test_payload_len_lies(self):
        # Header claims 36 but the datagram carries only the 20-byte header.
        header_only = self.good[:20]
        with self.assertRaises(NgError) as cm:
            ngproto.decode(header_only)
        self.assertEqual(cm.exception.code, E_LEN)

    def test_crc_mismatch(self):
        bad = bytearray(self.good)
        bad[25] ^= 0x01
        with self.assertRaises(NgError) as cm:
            ngproto.decode(bytes(bad))
        self.assertEqual(cm.exception.code, E_CRC)

    def test_encode_cap_too_small(self):
        out = ngproto.encode(MSG_TELEMETRY, 1, 0,
                             GOLDEN_TELEMETRY["telemetry"], cap=10)
        self.assertEqual(out, b"")

    def test_decode_telemetry_wrong_size(self):
        with self.assertRaises(NgError) as cm:
            ngproto.decode_telemetry(b"\x00" * 35)
        self.assertEqual(cm.exception.code, E_LEN)

    def test_out_of_range_integer_fields_raise_e_range(self):
        with self.assertRaises(NgError) as cm:
            ngproto.encode(MSG_TELEMETRY, 1, 0, Telemetry(gps_quality=256))
        self.assertEqual(cm.exception.code, E_RANGE)

        with self.assertRaises(NgError) as cm:
            ngproto.encode(MSG_TELEMETRY, 1, 0, Telemetry(status_flags=-1))
        self.assertEqual(cm.exception.code, E_RANGE)

        with self.assertRaises(NgError) as cm:
            ngproto.encode(MSG_DECISION, 1, 0, Decision(state=256))
        self.assertEqual(cm.exception.code, E_RANGE)

        with self.assertRaises(NgError) as cm:
            ngproto.encode(MSG_DECISION, 1, 0, Decision(reason=0x10000))
        self.assertEqual(cm.exception.code, E_RANGE)

    def test_decode_frame_of_type(self):
        t = GOLDEN_TELEMETRY["telemetry"]
        frame = ngproto.encode(MSG_TELEMETRY, 1, 1000, t)
        header, payload = ngproto.decode_frame_of_type(frame, MSG_TELEMETRY)
        self.assertEqual(header.msg_type, MSG_TELEMETRY)
        self.assertEqual(payload.gps_quality, t.gps_quality)

        with self.assertRaises(NgError) as cm:
            ngproto.decode_frame_of_type(frame, MSG_PROPOSAL)
        self.assertEqual(cm.exception.code, E_TYPE)


class GoldenTest(unittest.TestCase):
    def setUp(self):
        if shutil.which("wsl") is None:
            self.skipTest("WSL not available, skipping cross-language golden test")

    def _build_golden(self):
        try:
            proc = subprocess.run(
                ["wsl", "make", "-C", "qnx/tests", "-f", "Makefile.host", "golden"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.skipTest(f"cannot build golden binary in WSL: {exc}")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if not GOLDEN_BIN.exists():
            self.skipTest("golden binary not produced")

    def test_golden_matches_python(self):
        if not GOLDEN_BIN.exists():
            self._build_golden()
        try:
            proc = subprocess.run(
                ["wsl", "./qnx/tests/build/golden"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.skipTest(f"cannot run golden binary in WSL: {exc}")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        c_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertEqual(c_lines, golden_python_lines())


if __name__ == "__main__":
    unittest.main()
