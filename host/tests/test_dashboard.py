"""Task 9: ground-control dashboard HTTP/SSE server and flight loop tests."""

import http.client
import json
import math
import re
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from host import ngproto
from host.dashboard.server import DashboardServer, _prepare_snapshot

EXPECTED_FAULT_CODES = [
    ("gps_degrade", "F01"),
    ("telemetry_loss", "F02"),
    ("estimator_freeze", "F03"),
    ("estimator_crash", "F04"),
    ("invalid_command", "F05"),
    ("inf_command", "F06"),
    ("extreme_command", "F07"),
    ("packet_duplicate", "F08"),
    ("packet_out_of_order", "F09"),
    ("packet_delay", "F10"),
    ("comm_interrupt", "F11"),
    ("worker_restart", "F14"),
    ("bad_version", "F15"),
    ("bad_crc", "F16"),
    ("truncated_frame", "F17"),
    ("duplicate_proposal", "F18"),
    ("safety_rm_crash", "F19"),
    ("estimator_startup_hang", "F20"),
    ("safety_rm_stall", "F21"),
    ("geofence_breach", "F22"),
]

REQUIRED_KEYS = (
    "state",
    "source",
    "target_addr",
    "uptime_ms",
    "next_state",
    "restarts",
    "restart_window_max",
    "timeline",
    "fault_ticks",
    "realtime",
    "suite",
    "recovery",
    "processes",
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
        self._tmp_runs_dir = tempfile.TemporaryDirectory()
        self.srv = DashboardServer(
            target_host="127.0.0.1",
            target_port=0,
            http_host="127.0.0.1",
            http_port=0,
            bridge_port=0,
            stand_in=True,
            runs_dir=self._tmp_runs_dir.name,
        )
        self.srv.start()
        self.base_url = f"http://127.0.0.1:{self.srv.port}"

    def tearDown(self):
        self.srv.stop()
        self.assertFalse(self.srv.is_alive(), "dashboard threads still running")
        self._tmp_runs_dir.cleanup()

    def test_index_returns_200_with_state_element(self):
        with urllib.request.urlopen(f"{self.base_url}/", timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
        self.assertIn('id="state-word"', body)
        self.assertIn('id="source-chip"', body)
        self.assertIn('id="btn-reset"', body)
        self.assertIn('href="/icon.png"', body)

    def test_dashboard_redesign_elements_present(self):
        with urllib.request.urlopen(f"{self.base_url}/", timeout=2.0) as resp:
            body = resp.read().decode("utf-8")
        self.assertIn('id="alarm-banner"', body)
        self.assertIn('id="schematic-container"', body)
        self.assertIn('id="btn-voice"', body)
        from pathlib import Path
        app_js = (Path(__file__).resolve().parents[1] / "dashboard" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function renderSchematic", app_js)

    def test_sse_error_frame_does_not_end_stream(self):
        from host.dashboard import server as dashboard_server

        real_prepare = dashboard_server._prepare_snapshot
        calls = {"n": 0}

        def flaky_prepare(snapshot, target_label=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("boom")
            return real_prepare(snapshot, target_label=target_label)

        original = dashboard_server._prepare_snapshot
        dashboard_server._prepare_snapshot = flaky_prepare
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=3.0)
            conn.request("GET", "/events")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            saw_error_event = False
            saw_error_data = False
            saw_snapshot = False
            try:
                for _ in range(60):
                    line = resp.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", "replace").strip()
                    if text == "event: error":
                        saw_error_event = True
                        continue
                    if not text.startswith("data: "):
                        continue
                    msg = json.loads(text[6:])
                    if isinstance(msg, dict) and msg.get("type") == "error":
                        saw_error_data = True
                    if isinstance(msg, dict) and "state" in msg:
                        saw_snapshot = True
                        if saw_error_event and saw_error_data:
                            break
            finally:
                conn.close()
        finally:
            dashboard_server._prepare_snapshot = original

        self.assertTrue(saw_error_event, "expected a named SSE error event line")
        self.assertTrue(saw_error_data, "expected an SSE error data frame")
        self.assertTrue(saw_snapshot, "stream ended before a normal snapshot after error")

    def test_sse_snapshots_have_required_keys(self):
        snaps = _read_sse_events("127.0.0.1", self.srv.port, count=3, timeout=3.0)
        self.assertEqual(len(snaps), 3)
        for snap in snaps:
            for key in REQUIRED_KEYS:
                self.assertIn(key, snap, f"missing snapshot key: {key}")
        last = snaps[-1]
        self.assertEqual(last["source"], "dev-stand-in")
        self.assertIsInstance(last["metrics"]["restarts"], int)
        self.assertIsInstance(last["uptime_ms"], int)
        self.assertIsInstance(last["timeline"], list)
        self.assertGreaterEqual(len(last["timeline"]), 1)
        for prev_seg, next_seg in zip(last["timeline"], last["timeline"][1:]):
            self.assertNotEqual(prev_seg["state"], next_seg["state"])
        rt = last["realtime"]
        for key in (
            "loop_p50_us",
            "loop_p95_us",
            "loop_p99_us",
            "loop_max_us",
            "loop_miss",
            "stress",
        ):
            self.assertIsNone(rt[key], f"expected realtime.{key} to be None on stand-in")
        self.assertIsInstance(last["recovery"], dict)
        self.assertEqual(last["recovery"]["hold_target_ms"], 1000)
        self.assertIsNone(last["processes"])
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
                    if ev.get("text", "").startswith("CLAMP · speed over limit")
                ]
                if clamp_events:
                    m = re.search(r"CLAMP · speed over limit x(\d+)$", clamp_events[0]["text"])
                    if m and int(m.group(1)) >= 5:
                        break
        finally:
            conn.close()

        self.assertEqual(
            len(clamp_events),
            1,
            f"expected exactly one CLAMP · speed over limit event line, got {clamp_events}",
        )
        match = re.search(r"CLAMP · speed over limit x(\d+)$", clamp_events[0]["text"])
        self.assertIsNotNone(match, f"expected repeat count in {clamp_events[0]['text']}")
        self.assertGreaterEqual(int(match.group(1)), 5)

    def test_estimator_crash_reports_detect_reached_ms_and_worker_alive_false(self):
        _read_sse_events("127.0.0.1", self.srv.port, count=2, timeout=3.0)

        req = urllib.request.Request(
            f"{self.base_url}/fault/estimator_crash",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)

        deadline = time.monotonic() + 3.0
        saw_detect_ms = False
        saw_worker_dead = False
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
                fault = snap.get("faults", {}).get("estimator_crash", {})
                detect_ms = fault.get("reached_ms", {}).get("detected")
                if isinstance(detect_ms, (int, float)):
                    saw_detect_ms = True
                if snap.get("recovery", {}).get("worker_alive") is False:
                    saw_worker_dead = True
                if saw_detect_ms and saw_worker_dead:
                    break
        finally:
            conn.close()

        self.assertTrue(
            saw_detect_ms,
            "snapshot did not show estimator_crash detected reached_ms as a number within 3 s",
        )
        self.assertTrue(
            saw_worker_dead,
            "snapshot did not show recovery.worker_alive false within 3 s",
        )

    def test_safety_rm_stall_fault_reaches_response_and_recovers(self):
        self._wait_normal_snapshot(timeout=3.0)

        req = urllib.request.Request(
            f"{self.base_url}/fault/safety_rm_stall",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)

        deadline = time.monotonic() + 5.0
        recovered = False
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=5.0)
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
                stages = snap.get("faults", {}).get("safety_rm_stall", {}).get("stages", {})
                if (
                    stages.get("detected") == "reached"
                    and stages.get("response") == "reached"
                    and stages.get("recovery") == "reached"
                ):
                    recovered = True
                    break
        finally:
            conn.close()

        self.assertTrue(
            recovered,
            "safety_rm_stall did not reach detected/response/recovery within 5 s",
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

    def _wait_normal_snapshot(self, timeout=3.0):
        deadline = time.monotonic() + timeout
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=timeout)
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
                    return snap
        finally:
            conn.close()
        self.fail("target did not reach NORMAL within timeout")

    def test_f08_and_f10_reach_response_on_stand_in(self):
        self._wait_normal_snapshot(timeout=3.0)
        for fault_name in ("packet_duplicate", "packet_delay"):
            req = urllib.request.Request(
                f"{self.base_url}/fault/{fault_name}",
                data=b"",
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                self.assertEqual(resp.status, 200)

            deadline = time.monotonic() + 3.0
            reached = False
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
                    stages = snap.get("faults", {}).get(fault_name, {}).get("stages", {})
                    if (
                        stages.get("detected") == "reached"
                        and stages.get("response") == "reached"
                        and stages.get("recovery") == "reached"
                    ):
                        reached = True
                        break
            finally:
                conn.close()
            self.assertTrue(reached, f"{fault_name} did not reach response/recovery")

    def test_snapshot_recovery_ages_and_fallback_none_in_normal(self):
        snap = self._wait_normal_snapshot(timeout=3.0)
        self.assertIsNone(snap["state"]["fallback"])
        self.assertNotIn("loop_ms", snap)
        self.assertNotIn("p50_us", snap["metrics"])
        self.assertEqual(snap["state"]["reason"], "NONE")
        self.assertEqual(snap["state"]["reason_text"], "all checks met")
        self.assertIsInstance(snap["recovery"]["telem_age_ms"], int)
        self.assertIsInstance(snap["recovery"]["hb_age_ms"], int)
        self.assertEqual(snap["recovery"]["hold_ms"], 1000)

        # Verify snapshot reads recovery ages directly from STATUS (and None when absent)
        loop = self.srv.flight_loop
        with loop._lock:
            loop.bridge.latest_status = (
                "DEV STAND-IN (not QNX) target=dev-stand-in state=DEGRADED "
                "telem_age_ms=42 hb_age_ms=17 hold_ms=350"
            )
            custom_snap = loop.snapshot()
            self.assertEqual(custom_snap["recovery"]["telem_age_ms"], 42)
            self.assertEqual(custom_snap["recovery"]["hb_age_ms"], 17)
            self.assertEqual(custom_snap["recovery"]["hold_ms"], 350)
            self.assertEqual(custom_snap["health"]["telem_age_ms"], 42)
            self.assertEqual(custom_snap["health"]["hb_age_ms"], 17)

            loop.bridge.latest_status = "target=qnx-rpi4 state=NORMAL"
            absent_snap = loop.snapshot()
            self.assertIsNone(absent_snap["recovery"]["telem_age_ms"])
            self.assertIsNone(absent_snap["recovery"]["hb_age_ms"])
            self.assertIsNone(absent_snap["recovery"]["hold_ms"])

    def test_stress_on_stand_in_returns_error_and_changes_nothing(self):
        self._wait_normal_snapshot(timeout=3.0)
        before_faults = self.srv.flight_loop.bridge._fault_seq
        req = urllib.request.Request(
            f"{self.base_url}/stress/on",
            data=b"",
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=2.0)
        self.assertGreaterEqual(ctx.exception.code, 400)
        ctx.exception.close()

        self.assertEqual(self.srv.flight_loop.bridge._fault_seq, before_faults)
        snap = self.srv.flight_loop.snapshot()
        self.assertIsNone(snap["realtime"]["stress"])
        self.assertIsNone(snap["realtime"]["loop_p99_us"])

    def test_lockout_drill_reaches_recovery_lockout(self):
        self._wait_normal_snapshot(timeout=3.0)
        req = urllib.request.Request(
            f"{self.base_url}/lockout-drill",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)

        deadline = time.monotonic() + 3.0
        saw_lockout = False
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
                tl = snap.get("timeline", [])
                for prev_seg, next_seg in zip(tl, tl[1:]):
                    self.assertNotEqual(prev_seg["state"], next_seg["state"])
                if snap.get("state", {}).get("name") == "RECOVERY_LOCKOUT":
                    saw_lockout = True
                    break
        finally:
            conn.close()
        self.assertTrue(saw_lockout, "lockout drill did not reach RECOVERY_LOCKOUT within 3 s")

    def test_suite_runs_to_completion_on_stand_in(self):
        self._wait_normal_snapshot(timeout=3.0)
        req = urllib.request.Request(
            f"{self.base_url}/suite",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)

        deadline = time.monotonic() + 60.0
        final_suite = None
        final_snap = None
        saw_auto_rec = False
        rec_name = None
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=60.0)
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
                tl = snap.get("timeline", [])
                for prev_seg, next_seg in zip(tl, tl[1:]):
                    self.assertNotEqual(prev_seg["state"], next_seg["state"])
                rec = snap.get("recording", {})
                if rec.get("active") and rec.get("name"):
                    saw_auto_rec = True
                    rec_name = rec["name"]
                suite = snap.get("suite", {})
                if suite.get("done") and not suite.get("running"):
                    final_suite = suite
                    final_snap = snap
                    break
        finally:
            conn.close()

        self.assertIsNotNone(final_suite, "fault suite did not complete within 60 s")
        self.assertTrue(saw_auto_rec, "fault suite did not auto-record")
        self.assertFalse(
            final_snap.get("recording", {}).get("active"),
            "auto-recording did not stop when suite completed",
        )
        rec_path = self.srv.flight_loop.runs_dir / rec_name
        self.assertTrue(rec_path.is_file(), f"auto-recorded file missing: {rec_path}")
        self.assertNotEqual(
            final_snap.get("state", {}).get("name"),
            "RECOVERY_LOCKOUT",
            "fault suite must not end in RECOVERY_LOCKOUT",
        )
        self.assertEqual(final_suite["total"], len(EXPECTED_FAULT_CODES))
        self.assertEqual(final_suite["passed"], len(EXPECTED_FAULT_CODES))
        self.assertEqual(len(final_suite["results"]), len(EXPECTED_FAULT_CODES))
        for res in final_suite["results"]:
            self.assertTrue(res["passed"], f"suite fault {res['name']} failed: {res.get('error')}")

    def test_gate_pass_accepted_equals_proposed_across_50_snapshots(self):
        self._wait_normal_snapshot(timeout=3.0)
        snaps = _read_sse_events("127.0.0.1", self.srv.port, count=50, timeout=8.0)
        self.assertEqual(len(snaps), 50)
        pass_count = 0
        for snap in snaps:
            gate = snap.get("gate", {})
            if gate.get("action") == "PASS":
                pass_count += 1
                self.assertIsNotNone(gate.get("proposed"))
                self.assertEqual(gate.get("accepted"), gate.get("proposed"))
        self.assertGreater(pass_count, 0, "expected at least one PASS gate snapshot")

    def test_streams_and_event_severity_and_ui_elements(self):
        snap = self._wait_normal_snapshot(timeout=3.0)
        streams = snap.get("streams", {})
        for key, expected_tx in (("telem", True), ("decision", False), ("status", False)):
            self.assertIn(key, streams)
            self.assertEqual(streams[key]["tx"], expected_tx)
            self.assertIsInstance(streams[key]["hz"], (int, float))
            self.assertIsInstance(streams[key]["age_ms"], int)
            self.assertIsInstance(streams[key]["stale"], bool)

        for ev in snap.get("events", []):
            self.assertIn(ev.get("severity"), ("ALARM", "WARN", "INFO"))
            self.assertIn("display", ev)

        with urllib.request.urlopen(f"{self.base_url}/", timeout=2.0) as resp:
            body = resp.read().decode("utf-8")
        for marker in (
            'id="stream-pills"',
            'id="btn-help"',
            'id="help-overlay"',
            'id="event-filters"',
            'class="fault-legend',
        ):
            self.assertIn(marker, body)

    def test_telemetry_loss_event_wording(self):
        self._wait_normal_snapshot(timeout=3.0)
        req = urllib.request.Request(
            f"{self.base_url}/fault/telemetry_loss",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)

        deadline = time.monotonic() + 3.0
        saw_transition = False
        saw_gate_info = False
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
                events = snap.get("events", [])
                for ev in events:
                    self.assertNotIn("->", ev.get("display", ""))
                    if (
                        ev.get("kind") == "transition"
                        and ev.get("severity") == "ALARM"
                        and ev.get("display") == "telemetry stale, FAILSAFE entered, holding position"
                    ):
                        saw_transition = True
                    if (
                        ev.get("kind") == "gate"
                        and ev.get("severity") == "INFO"
                        and ev.get("display", "").startswith("gate holding while FAILSAFE")
                    ):
                        saw_gate_info = True
                if saw_transition and saw_gate_info:
                    break
        finally:
            conn.close()

        self.assertTrue(saw_transition, "expected telemetry stale FAILSAFE transition ALARM event")
        self.assertTrue(saw_gate_info, "expected INFO gate holding while FAILSAFE event")

    def test_recording_writes_jsonl_header_and_snapshots_and_lists_in_runs(self):
        self._wait_normal_snapshot(timeout=3.0)
        req = urllib.request.Request(
            f"{self.base_url}/record/start",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            start_body = json.loads(resp.read().decode("utf-8"))
        self.assertTrue(start_body["ok"])
        rec_name = start_body["recording"]["name"]
        self.assertTrue(rec_name.endswith(".jsonl"))

        time.sleep(0.35)

        stop_req = urllib.request.Request(
            f"{self.base_url}/record/stop",
            data=b"",
            method="POST",
        )
        with urllib.request.urlopen(stop_req, timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            stop_body = json.loads(resp.read().decode("utf-8"))
        self.assertFalse(stop_body["recording"]["active"])

        rec_path = self.srv.flight_loop.runs_dir / rec_name
        self.assertTrue(rec_path.is_file())
        lines = [
            json.loads(line)
            for line in rec_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertGreaterEqual(len(lines), 3)
        header = lines[0]
        self.assertEqual(header.get("type"), "header")
        self.assertEqual(header.get("source"), "dev-stand-in")
        self.assertIn("target_label", header)
        self.assertIn("start_time", header)
        for snap_line in lines[1:]:
            self.assertIn("state", snap_line)
            self.assertIn("uptime_ms", snap_line)

        with urllib.request.urlopen(f"{self.base_url}/runs", timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            runs_body = json.loads(resp.read().decode("utf-8"))
        names = [r["name"] for r in runs_body.get("runs", [])]
        self.assertIn(rec_name, names)
        entry = next(r for r in runs_body["runs"] if r["name"] == rec_name)
        self.assertIn("start_time", entry)
        self.assertIn("duration_s", entry)
        self.assertGreater(entry["size"], 0)

        with urllib.request.urlopen(f"{self.base_url}/runs/{rec_name}", timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            streamed = resp.read().decode("utf-8")
        self.assertEqual(streamed, rec_path.read_text(encoding="utf-8"))

    def test_runs_rejects_path_traversal(self):
        for bad_path in (
            "/runs/../x",
            "/runs/..%2Fx",
            "/runs/sub/file.jsonl",
            "/runs/..",
            "/runs/..\\",
        ):
            conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=2.0)
            try:
                conn.request("GET", bad_path)
                resp = conn.getresponse()
                resp.read()
                self.assertIn(
                    resp.status,
                    (400, 404),
                    f"expected 400 or 404 for {bad_path}, got {resp.status}",
                )
            finally:
                conn.close()

    def test_batch4_ui_markers_present(self):
        with urllib.request.urlopen(f"{self.base_url}/", timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
        for marker in (
            'id="btn-rec"',
            'id="btn-replay"',
            'id="btn-export"',
            'id="replay-strip"',
            'id="replay-panel"',
            'id="readiness-line"',
            'id="g-telem-spark"',
            'id="g-hb-spark"',
            'id="g-gps-spark"',
            'id="g-conf-spark"',
        ):
            self.assertIn(marker, body)

    def test_multi_view_sections_and_nav_links_present(self):
        with urllib.request.urlopen(f"{self.base_url}/", timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read().decode("utf-8")
        for view_name in ("overview", "faults", "realtime", "map", "log"):
            self.assertIn(f'id="view-{view_name}"', body)
            self.assertIn(f'href="#{view_name}"', body)

    def test_sse_source_recognizes_qnx_fake_and_unknown_target(self):
        loop = self.srv.flight_loop
        for status_text, expected_source in (
            ("target=qnx state=NORMAL", "qnx"),
            ("target=fake state=NORMAL", "dev-stand-in"),
            ("state=NORMAL", "unknown-target"),
        ):
            # Read the snapshot under the lock: the stand-in target keeps
            # overwriting latest_status from the bridge thread.
            with loop._lock:
                loop.bridge.latest_status = status_text
                snap = _prepare_snapshot(loop.snapshot())
            self.assertEqual(snap["source"], expected_source)
        snaps = _read_sse_events("127.0.0.1", self.srv.port, count=1, timeout=2.0)
        self.assertEqual(len(snaps), 1)
        self.assertIn("source", snaps[0])

    def test_target_label_hides_address_in_sse_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            srv = DashboardServer(
                target_host="127.0.0.1",
                target_port=0,
                http_host="127.0.0.1",
                http_port=0,
                bridge_port=0,
                stand_in=True,
                runs_dir=tmp_dir,
                target_label="Raspberry Pi 5",
            )
            srv.start()
            try:
                raw_addr = f"{srv.bridge.target_addr[0]}:{srv.bridge.target_addr[1]}"
                snaps = _read_sse_events("127.0.0.1", srv.port, count=1, timeout=2.0)
                self.assertEqual(len(snaps), 1)
                snap = snaps[0]
                self.assertEqual(snap["target_addr"], "Raspberry Pi 5")
                self.assertTrue(snap.get("target_labeled"))
                self.assertNotIn(raw_addr, json.dumps(snap))
            finally:
                srv.stop()

    def test_runs_reads_header_and_last_line_without_full_scan(self):
        runs_dir = self.srv.flight_loop.runs_dir
        runs_dir.mkdir(parents=True, exist_ok=True)
        run_path = runs_dir / "fast_meta.jsonl"
        header = json.dumps({"type": "header", "version": 1, "start_time": "2026-01-01T00:00:00Z"})
        first = json.dumps({"uptime_ms": 1000, "state": {"name": "NORMAL"}})
        middle = json.dumps({"uptime_ms": 3000, "pad": "x" * 100000})
        last = json.dumps({"uptime_ms": 6500, "state": {"name": "NORMAL"}})
        run_path.write_text(f"{header}\n{first}\n{middle}\n{last}\n", encoding="utf-8")

        with urllib.request.urlopen(f"{self.base_url}/runs", timeout=2.0) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
        entry = next(r for r in body["runs"] if r["name"] == "fast_meta.jsonl")
        self.assertEqual(entry["start_time"], "2026-01-01T00:00:00Z")
        self.assertEqual(entry["duration_s"], 5.5)

    def test_qnx_status_realtime_fields_and_set_stress(self):
        qnx_status = (
            "target=qnx state=NORMAL gps=95 conf=95 est=0 worker_alive=1 restarts=0 "
            "telem_age_ms=12 hb_age_ms=8 hold_ms=1000 prop_age_ms=10 "
            "loop_seq=500 prop_ok=490 prop_rej=0 telem_rx=500 "
            "rx_ok=990 dup_rej=0 old_rej=0 stale_rej=0 crc_rej=0 range_rej=0 "
            "bad_rej=0 rej_last=0 fault_rx=0 "
            "transitions=1 misses=2 ring_drops=0 max_exec_us=420 t_us=1000000 "
            "min_per_us=9900 max_per_us=10100 max_late_us=50 p99_exec_us=310 "
            "fault_t_us=0 fault_id=0 "
            "late_hist=480,15,4,1,0,0 loop_prio=50 loop_policy=FIFO"
        )
        loop = self.srv.flight_loop
        with loop._lock:
            loop.bridge.latest_status = qnx_status
            snap = loop.snapshot()
            rt = snap["realtime"]
            self.assertIsNone(rt["loop_p50_us"])
            self.assertIsNone(rt["loop_p95_us"])
            self.assertEqual(rt["loop_p99_us"], 310)
            self.assertEqual(rt["loop_max_us"], 420)
            self.assertEqual(rt["loop_miss"], 2)
            self.assertEqual(rt["loop_seq"], 500)
            self.assertEqual(rt["late_hist"], [480, 15, 4, 1, 0, 0])
            self.assertEqual(rt["loop_prio"], 50)
            self.assertEqual(rt["loop_policy"], "FIFO")
            self.assertTrue(loop.set_stress(True))
            self.assertIs(loop.snapshot()["realtime"]["stress"], True)
            # The stand-in target keeps sending STATUS on the bridge thread,
            # so re-pin the QNX status before the second toggle.
            loop.bridge.latest_status = qnx_status
            self.assertTrue(loop.set_stress(False))
            self.assertIs(loop.snapshot()["realtime"]["stress"], False)

    def test_new_frame_faults_are_accepted_and_send_expected_frames(self):
        self._wait_normal_snapshot(timeout=3.0)
        target = self.srv.target
        bridge = self.srv.flight_loop.bridge

        def post_fault(name):
            req = urllib.request.Request(
                f"{self.base_url}/fault/{name}",
                data=b"",
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                self.assertEqual(resp.status, 200)
                return json.loads(resp.read().decode("utf-8"))

        # F06: +Inf proposal => HOLD NONFINITE
        payload = post_fault("inf_command")
        self.assertTrue(payload["ok"])
        deadline = time.monotonic() + 3.0
        saw = False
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
                fault = snap.get("faults", {}).get("inf_command", {})
                stages = fault.get("stages", {})
                gate = snap.get("gate", {})
                if stages.get("response") == "reached" and gate.get("action") == "HOLD":
                    saw = True
                    break
        finally:
            conn.close()
        self.assertTrue(saw, "inf_command did not reach HOLD response")
        last = bridge.last_proposal_frame
        self.assertIsNotNone(last)
        _, prop = ngproto.decode(last)
        decoded = ngproto.decode_proposal(prop)
        self.assertTrue(math.isinf(decoded.vx))

        # F09: out-of-order telemetry => old_rej rises
        before_old = target._counters["old_rejected"]
        post_fault("packet_out_of_order")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and target._counters["old_rejected"] <= before_old:
            time.sleep(0.02)
        self.assertGreater(target._counters["old_rejected"], before_old)

        # F15: bad version => rejected frame counter rises, E_VERSION
        before_bad = target._counters["rejected_frames"]
        post_fault("bad_version")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and target._counters["rejected_frames"] <= before_bad:
            time.sleep(0.02)
        self.assertGreater(target._counters["rejected_frames"], before_bad)
        self.assertEqual(target.last_reject, ngproto.E_VERSION)

        # F16: bad CRC => crc_rej rises, E_CRC
        before_crc = target._counters["crc_rejected"]
        post_fault("bad_crc")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and target._counters["crc_rejected"] <= before_crc:
            time.sleep(0.02)
        self.assertGreater(target._counters["crc_rejected"], before_crc)
        self.assertEqual(target.last_reject, ngproto.E_CRC)

        # F17: truncated datagram => rejected frame counter rises, E_SHORT
        before_short = target._counters["rejected_frames"]
        post_fault("truncated_frame")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and target._counters["rejected_frames"] <= before_short:
            time.sleep(0.02)
        self.assertGreater(target._counters["rejected_frames"], before_short)
        self.assertEqual(target.last_reject, ngproto.E_SHORT)

        # F18: duplicate proposal => dup_rej rises
        before_dup = target._counters["duplicate_rejected"]
        post_fault("duplicate_proposal")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and target._counters["duplicate_rejected"] <= before_dup:
            time.sleep(0.02)
        self.assertGreater(target._counters["duplicate_rejected"], before_dup)

    def test_cross_origin_and_bad_host_post_rejected_with_403(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.srv.port, timeout=2.0)
        try:
            conn.request(
                "POST",
                "/reset",
                body=b"",
                headers={"Host": f"127.0.0.1:{self.srv.port}", "Origin": "http://evil.com"},
            )
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 403)

            conn.request(
                "POST",
                "/reset",
                body=b"",
                headers={"Host": "evil.com:8080"},
            )
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 403)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
