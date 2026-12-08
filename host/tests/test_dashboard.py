"""Task 9: ground-control dashboard HTTP/SSE server and flight loop tests."""

import http.client
import json
import re
import time
import unittest
import urllib.error
import urllib.request

from host.dashboard.server import DashboardServer

EXPECTED_FAULT_CODES = [
    ("gps_degrade", "F01"),
    ("telemetry_loss", "F02"),
    ("estimator_freeze", "F03"),
    ("estimator_crash", "F04"),
    ("invalid_command", "F05"),
    ("extreme_command", "F07"),
    ("packet_duplicate", "F08"),
    ("packet_delay", "F10"),
    ("comm_interrupt", "F11"),
    ("worker_restart", "F14"),
]

REQUIRED_KEYS = (
    "state",
    "source",
    "health",
    "gate",
    "faults",
    "metrics",
    "events",
    "path",
)


def _read_sse_events(host, port, count=3, timeout=3.0):
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    conn.request("GET", "/events")
    resp = conn.getresponse()
    if resp.status != 200:
        conn.close()
        raise AssertionError(f"GET /events returned {resp.status}")

    snapshots = []
    try:
        while len(snapshots) < count:
            line = resp.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace").strip()
            if text.startswith("data: "):
                snapshots.append(json.loads(text[6:]))
    finally:
        conn.close()
    return snapshots


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.srv = DashboardServer(
            target_host="127.0.0.1",
            target_port=0,
            http_host="127.0.0.1",
            http_port=0,
            bridge_port=0,
            stand_in=True,
        )
        self.srv.start()
        self.base_url = f"http://127.0.0.1:{self.srv.port}"

    def tearDown(self):
        self.srv.stop()
        self.assertFalse(self.srv.is_alive(), "dashboard threads still running")

    def test_index_returns_200_with_state_element(self):
        with urllib.request.urlopen(f"{self.base_url}/", timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
        self.assertIn('id="state-word"', body)
        self.assertIn('id="m-loop-label"', body)
        self.assertIn("data:image/svg+xml", body)
        self.assertIn("DEV STAND-IN (not QNX)", body)

    def test_sse_snapshots_have_required_keys(self):
        snaps = _read_sse_events("127.0.0.1", self.srv.port, count=3, timeout=3.0)
        self.assertEqual(len(snaps), 3)
        for snap in snaps:
            for key in REQUIRED_KEYS:
                self.assertIn(key, snap, f"missing snapshot key: {key}")
        last = snaps[-1]
        self.assertEqual(last["source"], "dev-stand-in")
        self.assertIsInstance(last["metrics"]["restarts"], int)
        fault_pairs = [
            (name, entry["code"]) for name, entry in last["faults"].items()
        ]
        self.assertEqual(fault_pairs, EXPECTED_FAULT_CODES)

    def test_invalid_command_fault_reaches_response_and_hold(self):
        # Wait briefly for warm-up so bridge has an active link
        _read_sse_events("127.0.0.1", self.srv.port, count=2, timeout=3.0)

        req = urllib.request.Request(
            f"{self.base_url}/fault/invalid_command",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)

        deadline = time.monotonic() + 3.0
        saw_response_and_hold = False
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=3.0)
        try:
            conn.request("GET", "/events")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            while time.monotonic() < deadline:
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if not text.startswith("data: "):
                    continue
                snap = json.loads(text[6:])
                fault = snap.get("faults", {}).get("invalid_command", {})
                stages = fault.get("stages", {})
                gate_action = snap.get("gate", {}).get("action")
                if stages.get("response") == "reached" and gate_action == "HOLD":
                    saw_response_and_hold = True
                    break
        finally:
            conn.close()

        self.assertTrue(
            saw_response_and_hold,
            "snapshot did not show invalid_command response=reached and gate action=HOLD within 3 s",
        )

    def test_extreme_command_collapses_gate_events(self):
        # Wait until target enters NORMAL so extreme proposals are clamped (CLAMP SPEED)
        deadline = time.monotonic() + 3.0
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=3.0)
        in_normal = False
        try:
            conn.request("GET", "/events")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            while time.monotonic() < deadline:
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if not text.startswith("data: "):
                    continue
                snap = json.loads(text[6:])
                if snap.get("state", {}).get("name") == "NORMAL":
                    in_normal = True
                    break
        finally:
            conn.close()
        self.assertTrue(in_normal, "target did not reach NORMAL within 3 s")

        for _ in range(5):
            self.srv.flight_loop.bridge.inject_extreme()

        deadline = time.monotonic() + 3.0
        clamp_events = []
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=3.0)
        try:
            conn.request("GET", "/events")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            while time.monotonic() < deadline:
                line = resp.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if not text.startswith("data: "):
                    continue
                snap = json.loads(text[6:])
                clamp_events = [
                    ev for ev in snap.get("events", [])
                    if ev.get("text", "").startswith("CLAMP SPEED")
                ]
                if clamp_events:
                    m = re.search(r"CLAMP SPEED x(\d+)$", clamp_events[0]["text"])
                    if m and int(m.group(1)) >= 5:
                        break
        finally:
            conn.close()

        self.assertEqual(
            len(clamp_events),
            1,
            f"expected exactly one CLAMP SPEED event line, got {clamp_events}",
        )
        match = re.search(r"CLAMP SPEED x(\d+)$", clamp_events[0]["text"])
        self.assertIsNotNone(match, f"expected repeat count in {clamp_events[0]['text']}")
        self.assertGreaterEqual(int(match.group(1)), 5)

    def test_unknown_fault_returns_404(self):
        req = urllib.request.Request(
            f"{self.base_url}/fault/nonexistent_fault",
            data=b"",
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=2.0)
        self.assertEqual(ctx.exception.code, 404)
        ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
