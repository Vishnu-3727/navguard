"""Task 9: ground-control dashboard HTTP/SSE server and flight loop tests."""

import http.client
import json
import time
import unittest
import urllib.error
import urllib.request

from host.dashboard.server import DashboardServer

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
        self.assertIn("DEV STAND-IN (not QNX)", body)

    def test_sse_snapshots_have_required_keys(self):
        snaps = _read_sse_events("127.0.0.1", self.srv.port, count=3, timeout=3.0)
        self.assertEqual(len(snaps), 3)
        for snap in snaps:
            for key in REQUIRED_KEYS:
                self.assertIn(key, snap, f"missing snapshot key: {key}")
        self.assertEqual(snaps[-1]["source"], "dev-stand-in")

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
