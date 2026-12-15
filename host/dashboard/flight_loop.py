"""Background 50 Hz flight loop driving the simulator, bridge, and fault state."""

from collections import deque
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
import time

from host import ngproto
from host.ngproto import (
    ACT_CLAMP,
    ACT_DISARM,
    ACT_HOLD,
    ACT_LAND,
    ACT_PASS,
    ACT_RTL,
    DEV_BANNER,
    EST_FAILED,
    Proposal,
    R_EST_FAILED,
    R_GEOFENCE,
    R_GPS,
    R_HB_STALE,
    R_LOCKOUT,
    R_NONFINITE,
    R_SPEED,
    R_TELEM_STALE,
    R_WORKER_CRASH,
    ST_DEGRADED,
    ST_FAILSAFE,
    ST_INIT,
    ST_LOCKOUT,
    ST_NORMAL,
    read_target_label,
)
from host.simulator.scenarios import SCENARIOS

FAULT_SPECS = (
    ("gps_degrade", "F01", "gps degrade"),
    ("telemetry_loss", "F02", "telem loss"),
    ("estimator_freeze", "F03", "est freeze"),
    ("estimator_crash", "F04", "est crash"),
    ("invalid_command", "F05", "invalid cmd"),
    ("inf_command", "F06", "inf cmd"),
    ("extreme_command", "F07", "extreme cmd"),
    ("packet_duplicate", "F08", "pkt dup"),
    ("packet_out_of_order", "F09", "pkt reorder"),
    ("packet_delay", "F10", "pkt delay"),
    ("comm_interrupt", "F11", "comm drop"),
    ("worker_restart", "F14", "wkr restart"),
    ("bad_version", "F15", "bad version"),
    ("bad_crc", "F16", "bad crc"),
    ("truncated_frame", "F17", "truncated"),
    ("duplicate_proposal", "F18", "dup proposal"),
    ("safety_rm_crash", "F19", "safety_rm crash"),
    ("estimator_startup_hang", "F20", "wkr hang"),
    ("safety_rm_stall", "F21", "safety_rm stall"),
    ("geofence_breach", "F22", "geofence breach"),
)

FAULT_NAMES = tuple(spec[0] for spec in FAULT_SPECS)
STAGES = ("requested", "injected", "detected", "response", "recovery")
RESTART_FAULTS = frozenset(("estimator_crash", "worker_restart", "estimator_startup_hang"))
# Per-fault (detect_timeout_s, recovery_timeout_s) exceeding expected times with margin.
FAULT_TIMEOUTS = {
    "gps_degrade": (2.5, 6.5),
    "telemetry_loss": (3.0, 7.0),
    "estimator_freeze": (2.5, 7.0),
    "estimator_crash": (2.5, 7.0),
    "invalid_command": (2.5, 5.0),
    "inf_command": (2.5, 5.0),
    "extreme_command": (2.5, 5.0),
    "packet_duplicate": (2.5, 5.0),
    "packet_out_of_order": (2.5, 5.0),
    "packet_delay": (2.5, 5.0),
    "comm_interrupt": (3.0, 7.0),
    "worker_restart": (2.5, 6.5),
    "bad_version": (2.5, 5.0),
    "bad_crc": (2.5, 5.0),
    "truncated_frame": (2.5, 5.0),
    "duplicate_proposal": (2.5, 5.0),
    "safety_rm_crash": (3.0, 6.5),
    "estimator_startup_hang": (2.5, 7.0),
    "safety_rm_stall": (3.0, 6.5),
    "geofence_breach": (2.5, 7.0),
}

DEFAULT_RUNS_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "runs"
MAX_RECORDING_BYTES = 50 * 1024 * 1024
_PROCESSES_RE = re.compile(r"(?:^|\s)processes=(\[[^\n]*\])")
_KV_INT_RE = {
    "gps": re.compile(r"(?:^|\s)gps=(\d+)"),
    "conf": re.compile(r"(?:^|\s)conf=(\d+)"),
    "est": re.compile(r"(?:^|\s)est=(\d+)"),
    "worker_alive": re.compile(r"(?:^|\s)worker_alive=(\d+)"),
    "restarts": re.compile(r"(?:^|\s)restarts=(\d+)"),
    "telem_age_ms": re.compile(r"(?:^|\s)telem_age_ms=(\d+)"),
    "hb_age_ms": re.compile(r"(?:^|\s)hb_age_ms=(\d+)"),
    "hold_ms": re.compile(r"(?:^|\s)hold_ms=(\d+)"),
    "rx_ok": re.compile(r"(?:^|\s)rx_ok=(\d+)"),
    "dup_rej": re.compile(r"(?:^|\s)dup_rej=(\d+)"),
    "old_rej": re.compile(r"(?:^|\s)old_rej=(\d+)"),
    "crc_rej": re.compile(r"(?:^|\s)crc_rej=(\d+)"),
    "bad_rej": re.compile(r"(?:^|\s)bad_rej=(\d+)"),
    "loop_p50_us": re.compile(r"(?:^|\s)loop_p50_us=(\d+)"),
    "loop_p95_us": re.compile(r"(?:^|\s)loop_p95_us=(\d+)"),
    "loop_p99_us": re.compile(r"(?:^|\s)loop_p99_us=(\d+)"),
    "loop_max_us": re.compile(r"(?:^|\s)loop_max_us=(\d+)"),
    "loop_miss": re.compile(r"(?:^|\s)loop_miss=(\d+)"),
    "misses": re.compile(r"(?:^|\s)misses=(\d+)"),
    "max_exec_us": re.compile(r"(?:^|\s)max_exec_us=(\d+)"),
    "max_exec_ns": re.compile(r"(?:^|\s)max_exec_ns=(\d+)"),
    "p99_exec_us": re.compile(r"(?:^|\s)p99_exec_us=(\d+)"),
    "p99_exec_ns": re.compile(r"(?:^|\s)p99_exec_ns=(\d+)"),
    "min_per_us": re.compile(r"(?:^|\s)min_per_us=(\d+)"),
    "max_per_us": re.compile(r"(?:^|\s)max_per_us=(\d+)"),
    "max_late_us": re.compile(r"(?:^|\s)max_late_us=(\d+)"),
    "window_ticks": re.compile(r"(?:^|\s)window_ticks=(\d+)"),
    "loop_seq": re.compile(r"(?:^|\s)loop_seq=(\d+)"),
    "loop_prio": re.compile(r"(?:^|\s)loop_prio=(\d+)"),
    "stress": re.compile(r"(?:^|\s)stress=(\d+)"),
}
_LATE_HIST_RE = re.compile(r"(?:^|\s)late_hist=(\d+(?:,\d+){5})(?=\s|$)")
_LOOP_POLICY_RE = re.compile(r"(?:^|\s)loop_policy=([A-Za-z0-9_]+)")

HUMAN_REASONS = {
    "NONE": "all checks met",
    "NONFINITE": "invalid number in command",
    "STATE": "safety state holds motion",
    "STALE_PROPOSAL": "proposal timestamp stale",
    "SPEED": "speed over limit",
    "ATTITUDE": "attitude angle over limit",
    "YAW": "yaw rate over limit",
    "TELEM_STALE": "telemetry stale",
    "HB_STALE": "estimator heartbeat stale",
    "GPS": "GPS quality low",
    "CONF": "navigation confidence low",
    "EST_FAILED": "estimator reported failure",
    "WORKER_CRASH": "estimator process crashed",
    "LOCKOUT": "restart limit reached",
    "OPERATOR": "operator reset",
    "GEOFENCE": "geofence breach",
}


def human_reason(code):
    if not code:
        return None
    return HUMAN_REASONS.get(code, code.lower().replace("_", " "))


def _parse_processes(text):
    if not text:
        return None
    m = _PROCESSES_RE.search(text)
    if m is None:
        return None
    try:
        parsed = json.loads(m.group(1))
        if isinstance(parsed, list):
            return parsed
    except (ValueError, TypeError):
        return None
    return None


def _parse_status_fields(text):
    if not text:
        return {}
    out = {}
    for key, regex in _KV_INT_RE.items():
        m = regex.search(text)
        if m is not None:
            out[key] = int(m.group(1))
    m_hist = _LATE_HIST_RE.search(text)
    if m_hist is not None:
        out["late_hist"] = [int(x) for x in m_hist.group(1).split(",")]
    m_pol = _LOOP_POLICY_RE.search(text)
    if m_pol is not None:
        out["loop_policy"] = m_pol.group(1)
    return out


def _blank_fault_entry(name, code, label):
    return {
        "name": name,
        "code": code,
        "label": label,
        "active": False,
        "error": None,
        "stages": {s: "pending" for s in STAGES},
        "reached_ms": {s: None for s in STAGES},
    }


class FlightLoop:
    """50 Hz flight loop feeding telemetry/proposals and tracking fault stages."""

    def __init__(self, bridge, sim, rate_hz=50, runs_dir=None, target=None):
        self.bridge = bridge
        self.sim = sim
        self.target = target
        self.rate_hz = float(rate_hz)
        self.dt = 1.0 / self.rate_hz
        self._scenario = SCENARIOS["square_mission"]
        self.runs_dir = Path(runs_dir) if runs_dir is not None else DEFAULT_RUNS_DIR

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread = None

        self._t_start = time.monotonic()
        self._path = deque(maxlen=400)
        self._events = deque(maxlen=80)
        self._timeline = deque(maxlen=200)
        self._timeline.append({"state": "INIT", "t_start_ms": 0})

        self._seen_decisions = 0
        self._seen_statuses = 0
        self._last_state = None
        self._state_since = None
        self._last_gate_sig = None
        self._last_rx_time = None
        self._last_proposed = None
        self._last_telemetry = None
        self._delayed_frame = None

        self._sent_proposals = {}
        self._latest_decision_obj = None
        self._latest_decision_t_us = None
        self._last_gate_pair = None
        self._telem_tx_times = deque(maxlen=200)
        self._decision_rx_times = deque(maxlen=200)
        self._status_rx_times = deque(maxlen=200)
        self._last_rej_counts = {}

        self._rejects = 0
        self._restarts = None
        self._processes = None
        self._cached_status_text = None
        self._cached_status_fields = {}
        self._stress_enabled = None

        self._gps_override_until = None
        self._geofence_override_until = None
        self._telem_loss_until = None
        self._comm_drop_until = None
        self._invalid_cmd_until = None
        self._inf_cmd_until = None
        self._extreme_cmd_until = None

        self._faults = {
            name: _blank_fault_entry(name, code, label)
            for name, code, label in FAULT_SPECS
        }
        self._fault_ctx = {}
        self._fault_ticks = deque(maxlen=40)
        self._suite = self._blank_suite()
        self._suite_phase = None
        self._suite_deadline = None
        self._rec_file = None
        self._rec_name = None
        self._rec_path = None
        self._rec_started_at = None
        self._rec_start_time = None
        self._rec_last_write = 0.0
        self._suite_auto_rec = False
        self._install_bridge_hook()

    def _install_bridge_hook(self):
        orig_dispatch = self.bridge._dispatch

        def _wrapped_dispatch(data, addr=None):
            orig_dispatch(data, addr)
            try:
                header, _ = ngproto.decode(data)
            except ngproto.NgError:
                return
            now = time.monotonic()
            if header.msg_type == ngproto.MSG_DECISION:
                with self.bridge._cv:
                    dec = self.bridge.latest_decision
                with self._lock:
                    self._latest_decision_obj = dec
                    self._latest_decision_t_us = header.t_us
                    self._decision_rx_times.append(now)
                    self._last_rx_time = now
                    prop = self._sent_proposals.get(header.t_us)
                    if prop is None:
                        src = read_target_label(self.bridge.latest_status)
                        if src and (src == "qnx" or src.startswith("qnx-")):
                            prop = {"label": "on-target estimator"}
                    if prop is not None or (dec is not None and dec.action != ACT_PASS):
                        self._last_gate_pair = (dec, prop)
            elif header.msg_type == ngproto.MSG_STATUS:
                with self._lock:
                    self._status_rx_times.append(now)
                    self._last_rx_time = now

        self.bridge._dispatch = _wrapped_dispatch

    def _record_sent_proposal(self, frame, prop_dict):
        if not frame:
            return
        try:
            header, _ = ngproto.decode(frame)
        except ngproto.NgError:
            return
        self._sent_proposals[header.t_us] = prop_dict
        if len(self._sent_proposals) > 200:
            oldest = next(iter(self._sent_proposals))
            del self._sent_proposals[oldest]

    @staticmethod
    def _blank_suite():
        return {
            "running": False,
            "stopped": False,
            "done": False,
            "index": 0,
            "total": len(FAULT_SPECS),
            "current": None,
            "passed": 0,
            "wait_message": None,
            "results": [],
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._t_start = time.monotonic()
        with self._lock:
            self._timeline.clear()
            self._timeline.append({"state": "INIT", "t_start_ms": 0})
            self._last_state = None
            self._fault_ticks.clear()
            self._suite = self._blank_suite()
            self._suite_phase = None
            self._suite_deadline = None
        self._thread = threading.Thread(
            target=self._run, name="flight-loop", daemon=True
        )
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        self.stop_recording()

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    # ------------------------------------------------------------------
    # Fault & operator controls
    # ------------------------------------------------------------------

    def trigger_fault(self, name):
        """Start a fault injection; raises KeyError if unknown."""
        if name not in self._faults:
            raise KeyError(name)
        now = time.monotonic()
        with self._lock:
            spec = next(s for s in FAULT_SPECS if s[0] == name)
            entry = _blank_fault_entry(*spec)
            entry["active"] = True
            entry["stages"]["requested"] = "reached"
            entry["reached_ms"]["requested"] = 0
            self._faults[name] = entry

            with self.bridge._cv:
                d_start = len(self.bridge.decisions)
                s_start = len(self.bridge.statuses)
                latest_fields = _parse_status_fields(self.bridge.latest_status)

            detect_timeout, recovery_timeout = FAULT_TIMEOUTS.get(name, (2.5, 6.5))
            rejected_frames_start = 0
            if self.target is not None and hasattr(self.target, "_counters"):
                rejected_frames_start = self.target._counters.get("rejected_frames", 0)
            self._fault_ctx[name] = {
                "started_at": now,
                "d_start": d_start,
                "s_start": s_start,
                "resp_idx": None,
                "detect_deadline": now + detect_timeout,
                "recovery_deadline": now + recovery_timeout,
                "dup_rej_start": latest_fields.get("dup_rej", 0),
                "old_rej_start": latest_fields.get("old_rej", 0),
                "crc_rej_start": latest_fields.get("crc_rej", 0),
                "bad_rej_start": latest_fields.get("bad_rej", 0),
                "rejected_frames_start": rejected_frames_start,
                "rx_ok_start": latest_fields.get("rx_ok", 0),
                "loop_seq_start": latest_fields.get("loop_seq"),
                "state_start": self._last_state,
            }
            self._fault_ticks.append(
                {
                    "code": spec[1],
                    "name": name,
                    "t_ms": max(0, int(round((now - self._t_start) * 1000))),
                }
            )
            self._add_event("fault", f"{spec[1]} {name} requested")

            try:
                self._inject_fault(name, now, entry)
                if entry["stages"]["injected"] == "reached":
                    entry["reached_ms"]["injected"] = max(
                        0, int(round((time.monotonic() - now) * 1000))
                    )
            except Exception as exc:
                entry["stages"]["injected"] = "failed"
                entry["error"] = str(exc)
                entry["active"] = False
                self._add_event("error", f"{spec[1]} inject failed: {exc}")

            return dict(entry)

    def _inject_fault(self, name, now, entry):
        if name == "gps_degrade":
            self._gps_override_until = now + 1.8
            entry["stages"]["injected"] = "reached"
        elif name == "geofence_breach":
            self._geofence_override_until = now + 2.0
            entry["stages"]["injected"] = "reached"
        elif name == "telemetry_loss":
            self._telem_loss_until = now + 0.85
            entry["stages"]["injected"] = "reached"
        elif name == "comm_interrupt":
            self._comm_drop_until = now + 0.85
            entry["stages"]["injected"] = "reached"
        elif name == "packet_delay":
            frame = self.bridge.last_proposal_frame
            if frame is None:
                raise RuntimeError("no proposal frame to delay")
            self._delayed_frame = (now + 0.15, frame)
            self.bridge.injected["delayed"] += 1
            entry["stages"]["injected"] = "reached"
        elif name == "packet_out_of_order":
            base = self.bridge.telemetry_seq
            t = self.bridge.t_us
            telemetry = self._last_telemetry
            if telemetry is None:
                raise RuntimeError("no telemetry available to reorder")
            frame_a = self.bridge.send_telemetry(telemetry, t_us=t, seq=base + 2)
            frame_b = self.bridge.send_telemetry(telemetry, t_us=t, seq=base + 1)
            if not frame_a or not frame_b:
                raise RuntimeError("failed to send out-of-order telemetry")
            entry["stages"]["injected"] = "reached"
        elif name == "packet_duplicate":
            frame = self.bridge.inject_duplicate()
            if frame is None:
                raise RuntimeError("no proposal frame to duplicate")
            entry["stages"]["injected"] = "reached"
        elif name == "bad_version":
            frame = self.bridge.send_proposal(Proposal(vx=1.0), send=False)
            if frame is None:
                raise RuntimeError("failed to build proposal frame")
            self.bridge.inject_bad_version(frame)
            entry["stages"]["injected"] = "reached"
        elif name == "bad_crc":
            frame = self.bridge.send_proposal(Proposal(vx=1.0), send=False)
            if frame is None:
                raise RuntimeError("failed to build proposal frame")
            self.bridge.inject_bad_crc(frame)
            entry["stages"]["injected"] = "reached"
        elif name == "truncated_frame":
            self.bridge.inject_truncated()
            entry["stages"]["injected"] = "reached"
        elif name == "duplicate_proposal":
            base = self.bridge.proposal_seq
            t = self.bridge.t_us
            frame = self.bridge.send_proposal(Proposal(vx=1.0), t_us=t, seq=base)
            if not frame:
                raise RuntimeError("failed to send duplicate proposal")
            self.bridge.send_frame(frame)
            entry["stages"]["injected"] = "reached"
        elif name == "invalid_command":
            self._invalid_cmd_until = now + 0.30
            frame = self.bridge.inject_nonfinite()
            if not frame:
                raise RuntimeError("failed to send NaN proposal")
            # The on-target estimator also emits proposals; inject there too
            # (same path as host.tests.fault_runner) so detection is reliable.
            self.bridge.send_fault("estimator_nan")
            entry["stages"]["injected"] = "reached"
        elif name == "inf_command":
            self._inf_cmd_until = now + 0.30
            frame = self.bridge.inject_inf()
            if not frame:
                raise RuntimeError("failed to send Inf proposal")
            self.bridge.send_fault("estimator_inf")
            entry["stages"]["injected"] = "reached"
        elif name == "extreme_command":
            self._extreme_cmd_until = now + 0.30
            frame = self.bridge.inject_extreme()
            if not frame:
                raise RuntimeError("failed to send extreme proposal")
            entry["stages"]["injected"] = "reached"
        elif name in (
            "estimator_freeze",
            "estimator_crash",
            "worker_restart",
            "safety_rm_crash",
            "estimator_startup_hang",
            "safety_rm_stall",
        ):
            frame = self.bridge.send_fault(name)
            if not frame:
                raise RuntimeError(f"failed to send {name} frame")
            entry["stages"]["injected"] = "reached"

    def operator_reset(self):
        with self._lock:
            self._gps_override_until = None
            self._geofence_override_until = None
            self._telem_loss_until = None
            self._comm_drop_until = None
            self._invalid_cmd_until = None
            self._inf_cmd_until = None
            self._extreme_cmd_until = None
            self._delayed_frame = None
            self.bridge.send_fault("operator_reset")
            self._add_event("operator", "operator reset sent")

    def set_stress(self, enabled):
        """Toggle CPU stress on a QNX target; raises RuntimeError on stand-in."""
        with self._lock:
            source = read_target_label(self.bridge.latest_status)
            if not source or (source != "qnx" and not source.startswith("qnx-")):
                raise RuntimeError("CPU stress requires a QNX target")
            frame = self.bridge.send_stress(bool(enabled))
            if not frame:
                raise RuntimeError("failed to send CPU stress command")
            self._stress_enabled = bool(enabled)
            self._add_event("operator", f"cpu stress {'on' if enabled else 'off'} sent")
            return True

    def lockout_drill(self):
        """Trigger three worker restarts inside 60 s to reach RECOVERY_LOCKOUT."""
        with self._lock:
            now = time.monotonic()
            t_ms = max(0, int(round((now - self._t_start) * 1000)))
            for _ in range(3):
                frame = self.bridge.send_fault("worker_restart")
                if not frame:
                    raise RuntimeError("failed to send worker_restart frame")
            self._fault_ticks.append(
                {"code": "F14", "name": "worker_restart", "t_ms": t_ms}
            )
            self._add_event("fault", "lockout drill: 3x worker_restart sent")
            return True

    def start_recording(self):
        """Start 10 Hz JSONL snapshot recording to artifacts/runs/<UTC>.jsonl."""
        with self._lock:
            if self._rec_file is not None:
                return self._recording_info(time.monotonic())
            self.runs_dir.mkdir(parents=True, exist_ok=True)
            now_utc = datetime.now(timezone.utc)
            base_stamp = now_utc.strftime("%Y%m%dT%H%M%SZ")
            candidate = self.runs_dir / f"{base_stamp}.jsonl"
            counter = 1
            while candidate.exists():
                candidate = self.runs_dir / f"{base_stamp}_{counter}.jsonl"
                counter += 1
            source = read_target_label(self.bridge.latest_status)
            target_addr = f"{self.bridge.target_addr[0]}:{self.bridge.target_addr[1]}"
            start_iso = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
            header = {
                "type": "header",
                "version": 1,
                "source": source,
                "target": target_addr,
                "target_label": source,
                "start_time": start_iso,
            }
            self._rec_file = candidate.open("w", encoding="utf-8", newline="\n", buffering=1)
            self._rec_file.write(json.dumps(header) + "\n")
            self._rec_name = candidate.name
            self._rec_path = candidate
            self._rec_started_at = time.monotonic()
            self._rec_start_time = start_iso
            self._rec_last_write = 0.0
            return self._recording_info(self._rec_started_at)

    def stop_recording(self):
        """Stop active recording and close the JSONL file."""
        with self._lock:
            info = self._recording_info(time.monotonic())
            if self._rec_file is not None:
                try:
                    self._rec_file.flush()
                    self._rec_file.close()
                finally:
                    self._rec_file = None
                    self._rec_name = None
                    self._rec_path = None
                    self._rec_started_at = None
                    self._rec_start_time = None
                    self._rec_last_write = 0.0
            info["active"] = False
            return info

    def _recording_info(self, now):
        active = self._rec_file is not None
        return {
            "active": active,
            "name": self._rec_name,
            "start_time": self._rec_start_time,
            "elapsed_s": (
                round(max(0.0, now - self._rec_started_at), 1)
                if active and self._rec_started_at is not None
                else None
            ),
        }

    def start_suite(self):
        """Run every bench fault sequentially until completion or stop."""
        with self._lock:
            if self._suite["running"]:
                return self._suite_snapshot()
            self._suite = self._blank_suite()
            self._suite["running"] = True
            self._suite_phase = "wait_normal"
            self._suite_deadline = time.monotonic() + 5.0
            if self._rec_file is None:
                self.start_recording()
                self._suite_auto_rec = True
            else:
                self._suite_auto_rec = False
            self._add_event("operator", "fault suite started")
            return self._suite_snapshot()

    def stop_suite(self):
        """Stop an in-progress fault suite."""
        with self._lock:
            if self._suite["running"]:
                self._suite["running"] = False
                self._suite["stopped"] = True
                self._suite["current"] = None
                self._suite["wait_message"] = None
                self._suite_phase = None
                self._suite_deadline = None
                if self._suite_auto_rec:
                    self.stop_recording()
                    self._suite_auto_rec = False
                self._add_event("operator", "fault suite stopped")
            return self._suite_snapshot()

    def _suite_snapshot(self):
        return {
            "running": self._suite["running"],
            "stopped": self._suite["stopped"],
            "done": self._suite["done"],
            "index": self._suite["index"],
            "total": self._suite["total"],
            "current": self._suite["current"],
            "passed": self._suite["passed"],
            "wait_message": self._suite["wait_message"],
            "results": [dict(r) for r in self._suite["results"]],
        }

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def _run(self):
        next_tick = time.monotonic()
        while not self._stop_event.is_set():
            tick_start = time.monotonic()
            self._step_once(tick_start)

            next_tick += self.dt
            sleep_s = next_tick - time.monotonic()
            if sleep_s < -self.dt:
                next_tick = time.monotonic()
                sleep_s = 0.0
            if sleep_s > 0.0:
                self._stop_event.wait(sleep_s)

    def _step_once(self, now):
        with self._lock:
            self._consume_target_updates(now)
            latest_decision = self.bridge.latest_decision

            # Link lost (no decision for 500 ms): the vehicle must not keep
            # flying the last command; step(None) runs the HOLD fallback.
            decision_stale = (
                not self._decision_rx_times
                or now - self._decision_rx_times[-1] > 0.5
            )
            telemetry = self.sim.step(None if decision_stale else latest_decision)
            if self._gps_override_until is not None:
                if now < self._gps_override_until:
                    telemetry.gps_quality = 20
                else:
                    self._gps_override_until = None
            if self._geofence_override_until is not None:
                if now < self._geofence_override_until:
                    telemetry.pos_n = 60.0
                    telemetry.pos_e = 0.0
                else:
                    self._geofence_override_until = None
            self._last_telemetry = telemetry

            state_label = (
                ngproto.state_name(latest_decision.state)
                if latest_decision is not None
                else "INIT"
            )
            self._path.append(
                {
                    "n": round(telemetry.pos_n, 3),
                    "e": round(telemetry.pos_e, 3),
                    "alt": round(telemetry.alt_m, 2),
                    "state": state_label,
                }
            )

            comm_dropped = (
                self._comm_drop_until is not None and now < self._comm_drop_until
            )
            if self._comm_drop_until is not None and not comm_dropped:
                self._comm_drop_until = None

            telem_dropped = (
                self._telem_loss_until is not None and now < self._telem_loss_until
            )
            if self._telem_loss_until is not None and not telem_dropped:
                self._telem_loss_until = None

            if comm_dropped or telem_dropped:
                self.bridge.inject_drop()
                if comm_dropped:
                    # Advance bridge sender clock during full comm drops so the
                    # stand-in target observes the elapsed gap on resume.
                    self.bridge.t_us += int(round(self.dt * 1_000_000))
            else:
                self.bridge.send_telemetry(telemetry)
                self._telem_tx_times.append(now)

            if not comm_dropped:
                if self._invalid_cmd_until is not None and now < self._invalid_cmd_until:
                    frame = self.bridge.inject_nonfinite()
                    self._last_proposed = {
                        "vx": 1.0,
                        "vy": 0.0,
                        "vz": None,
                        "yaw_rate": 0.0,
                    }
                    self._record_sent_proposal(frame, self._last_proposed)
                elif self._inf_cmd_until is not None and now < self._inf_cmd_until:
                    self._invalid_cmd_until = None
                    frame = self.bridge.inject_inf()
                    self._last_proposed = {
                        "vx": None,
                        "vy": 0.0,
                        "vz": 0.0,
                        "yaw_rate": 0.0,
                    }
                    self._record_sent_proposal(frame, self._last_proposed)
                elif (
                    self._extreme_cmd_until is not None
                    and now < self._extreme_cmd_until
                ):
                    self._invalid_cmd_until = None
                    self._inf_cmd_until = None
                    frame = self.bridge.inject_extreme()
                    self._last_proposed = {
                        "vx": 50.0,
                        "vy": 0.0,
                        "vz": 0.0,
                        "yaw_rate": 0.0,
                    }
                    self._record_sent_proposal(frame, self._last_proposed)
                else:
                    self._invalid_cmd_until = None
                    self._inf_cmd_until = None
                    self._extreme_cmd_until = None
                    scen_tick = self._scenario.at(self.sim.tick)
                    proposal = Proposal(
                        vx=scen_tick.vn, vy=scen_tick.ve, vz=scen_tick.vd
                    )
                    frame = self.bridge.send_proposal(proposal)
                    self._last_proposed = {
                        "vx": round(proposal.vx, 2),
                        "vy": round(proposal.vy, 2),
                        "vz": round(proposal.vz, 2),
                        "yaw_rate": round(proposal.yaw_rate, 2),
                    }
                    self._record_sent_proposal(frame, self._last_proposed)

            if self._delayed_frame is not None and now >= self._delayed_frame[0]:
                _, delayed = self._delayed_frame
                self._delayed_frame = None
                self.bridge.send_frame(delayed)

            self._evaluate_faults(now)
            self._advance_suite(now)
            if self._rec_file is not None and (
                self._rec_last_write == 0.0 or (now - self._rec_last_write) >= 0.1
            ):
                if self._rec_path is not None:
                    try:
                        size = self._rec_path.stat().st_size
                    except OSError:
                        self.stop_recording()
                        self._add_event(
                            "operator",
                            "recording stopped: file unavailable",
                            severity="WARN",
                        )
                        size = None
                    if size is not None and size >= MAX_RECORDING_BYTES:
                        self.stop_recording()
                        self._add_event(
                            "operator",
                            "recording stopped at 50 MB cap",
                            severity="WARN",
                        )
                if self._rec_file is not None:
                    snap = self.snapshot()
                    self._rec_file.write(json.dumps(snap) + "\n")
                    self._rec_last_write = now

    def _advance_suite(self, now):
        if not self._suite["running"]:
            return
        idx = self._suite["index"]
        if idx >= len(FAULT_SPECS):
            self._suite["running"] = False
            self._suite["done"] = True
            self._suite["current"] = None
            self._suite_phase = None
            self._suite_deadline = None
            if self._suite_auto_rec:
                self.stop_recording()
                self._suite_auto_rec = False
            self._add_event(
                "operator",
                f"suite complete: {self._suite['passed']}/{self._suite['total']} passed",
            )
            return

        name, code, label = FAULT_SPECS[idx]
        if self._suite_phase == "wait_restart_clear":
            if (self._restarts is None or self._restarts < 1) and (
                self._last_state == ST_NORMAL
            ) or (self._suite_deadline is not None and now >= self._suite_deadline):
                self._suite_phase = "wait_normal"
                self._suite_deadline = now + 5.0
            else:
                return

        if self._suite_phase == "wait_restart_window":
            if self._restarts is None or self._restarts < 2 or (
                self._suite_deadline is not None and now >= self._suite_deadline
            ):
                self._suite["wait_message"] = None
                self._suite_phase = "wait_normal"
                self._suite_deadline = now + 5.0
            else:
                rem = max(1, int(round(self._suite_deadline - now))) if self._suite_deadline else 60
                self._suite["wait_message"] = f"waiting for restart window, {rem} s"
                return

        if self._suite_phase == "wait_normal":
            if self._last_state == ST_NORMAL or (
                self._suite_deadline is not None and now >= self._suite_deadline
            ):
                if name in RESTART_FAULTS and self._restarts is not None:
                    is_stand_in = (
                        read_target_label(self.bridge.latest_status) == "dev-stand-in"
                    )
                    if is_stand_in and self._restarts >= 1:
                        # Stand-in does not age out restarts on a 60 s timer and
                        # counts worker_restart twice; clear before restarting.
                        self.bridge.send_fault("operator_reset")
                        self._suite_phase = "wait_restart_clear"
                        self._suite_deadline = now + 2.0
                        return
                    if not is_stand_in and self._restarts >= 2:
                        self._suite_phase = "wait_restart_window"
                        self._suite_deadline = now + 65.0
                        self._suite["wait_message"] = "waiting for restart window, 65 s"
                        return
                self._suite["wait_message"] = None
                self._suite["current"] = name
                self._suite_phase = "wait_fault"
                self.trigger_fault(name)
            return

        if self._suite_phase == "wait_fault":
            entry = self._faults[name]
            if entry["active"]:
                return
            passed = (
                all(entry["stages"][s] == "reached" for s in STAGES)
                and not entry["error"]
            )
            self._suite["results"].append(
                {
                    "name": name,
                    "code": code,
                    "label": label,
                    "detect_ms": entry["reached_ms"]["detected"],
                    "respond_ms": entry["reached_ms"]["response"],
                    "recover_ms": entry["reached_ms"]["recovery"],
                    "passed": passed,
                    "error": entry["error"],
                }
            )
            if passed:
                self._suite["passed"] += 1
            self._suite["index"] = idx + 1
            self._suite["current"] = None
            if self._suite["index"] >= len(FAULT_SPECS):
                self._suite["running"] = False
                self._suite["done"] = True
                self._suite_phase = None
                self._suite_deadline = None
                if self._suite_auto_rec:
                    self.stop_recording()
                    self._suite_auto_rec = False
                self._add_event(
                    "operator",
                    f"suite complete: {self._suite['passed']}/{self._suite['total']} passed",
                )
            else:
                self._suite_phase = "wait_normal"
                self._suite_deadline = now + 5.0

    def _consume_target_updates(self, now):
        with self.bridge._cv:
            new_decisions = self.bridge.decisions[self._seen_decisions :]
            self._seen_decisions = len(self.bridge.decisions)
            new_statuses = self.bridge.statuses[self._seen_statuses :]
            self._seen_statuses = len(self.bridge.statuses)

        if new_decisions or new_statuses:
            self._last_rx_time = now

        for status_text in new_statuses:
            fields = _parse_status_fields(status_text)
            self._cached_status_text = status_text
            self._cached_status_fields = fields
            if "restarts" in fields:
                self._restarts = fields["restarts"]
            procs = _parse_processes(status_text)
            if procs is not None:
                self._processes = procs
            for key, cause_label in (
                ("dup_rej", "duplicate frame"),
                ("old_rej", "stale frame"),
                ("crc_rej", "bad CRC frame"),
            ):
                if key in fields:
                    prev_val = self._last_rej_counts.get(key)
                    if prev_val is not None and fields[key] > prev_val:
                        self._add_event(
                            "reject",
                            f"{cause_label}, rejected",
                            severity="WARN",
                        )
                    self._last_rej_counts[key] = fields[key]

        latest_status = self.bridge.latest_status
        if latest_status is self._cached_status_text:
            latest_status_fields = self._cached_status_fields
        else:
            latest_status_fields = _parse_status_fields(latest_status)
            self._cached_status_text = latest_status
            self._cached_status_fields = latest_status_fields
        for dec in new_decisions:
            if dec.state != self._last_state:
                state_str = ngproto.state_name(dec.state)
                if self._last_state is not None:
                    if state_str in ("FAILSAFE", "RECOVERY_LOCKOUT"):
                        severity = "ALARM"
                    elif state_str == "DEGRADED":
                        severity = "WARN"
                    else:
                        severity = "INFO"
                    cause = self._transition_cause(
                        dec, self._last_state, dec.state, latest_status_fields
                    )
                    if dec.state == ST_NORMAL:
                        action_desc = "passing commands"
                    elif dec.state == ST_DEGRADED:
                        action_desc = "clamping limits"
                    else:
                        action_desc = {
                            ACT_HOLD: "holding position",
                            ACT_LAND: "landing",
                            ACT_RTL: "returning to launch",
                            ACT_DISARM: "disarming",
                        }.get(dec.action, "holding position")
                    msg = f"{cause}, {state_str} entered, {action_desc}"
                    self._add_event(
                        "transition",
                        msg,
                        severity=severity,
                        state=state_str,
                    )
                self._last_state = dec.state
                self._state_since = now
                if not self._timeline or self._timeline[-1]["state"] != state_str:
                    self._timeline.append(
                        {
                            "state": state_str,
                            "t_start_ms": max(0, int(round((now - self._t_start) * 1000))),
                        }
                    )

            if dec.action in (ACT_CLAMP, ACT_HOLD, ACT_LAND, ACT_RTL, ACT_DISARM):
                self._rejects += 1
                reason_code = ngproto.reason_name(dec.reason)
                dec_state_name = ngproto.state_name(dec.state)
                if reason_code == "STATE" and dec.state in (ST_INIT, ST_FAILSAFE, ST_LOCKOUT):
                    base_text = f"gate holding while {dec_state_name}"
                    self._add_gate_event(
                        base_text,
                        display_base=base_text,
                        state=dec_state_name,
                        severity="INFO",
                    )
                else:
                    reason_txt = human_reason(reason_code)
                    act_name = ngproto.action_name(dec.action)
                    base_text = (
                        f"{act_name} · {reason_txt}"
                        if reason_code != "NONE"
                        else act_name
                    )
                    act_past = {
                        ACT_CLAMP: "clamped command",
                        ACT_HOLD: "held position",
                        ACT_LAND: "landed",
                        ACT_RTL: "returned to launch",
                        ACT_DISARM: "disarmed",
                    }.get(dec.action, act_name.lower())
                    display_base = (
                        f"{reason_txt}, {act_past}"
                        if reason_code != "NONE"
                        else f"command rejected, {act_past}"
                    )
                    self._add_gate_event(
                        base_text,
                        display_base=display_base,
                        state=dec_state_name,
                    )

    def _transition_cause(self, dec, from_state, to_state, status_fields):
        reason_code = ngproto.reason_name(dec.reason)
        if to_state == ST_NORMAL:
            return (
                "recovery hold complete"
                if from_state in (ST_DEGRADED, ST_FAILSAFE)
                else "all checks met"
            )
        if to_state == ST_DEGRADED:
            if from_state == ST_FAILSAFE:
                return "recovery hold complete"
            if reason_code in ("GPS", "CONF"):
                return human_reason(reason_code)
            if status_fields.get("gps") is not None and status_fields["gps"] < 50:
                return human_reason("GPS")
            if status_fields.get("conf") is not None and status_fields["conf"] < 60:
                return human_reason("CONF")
            if self._last_telemetry is not None:
                if self._last_telemetry.gps_quality < 50:
                    return human_reason("GPS")
                if self._last_telemetry.nav_confidence < 60:
                    return human_reason("CONF")
            return "sensor degraded"
        if reason_code not in (
            "NONE",
            "STATE",
            "NONFINITE",
            "STALE_PROPOSAL",
            "SPEED",
            "ATTITUDE",
            "YAW",
        ):
            return human_reason(reason_code)
        if to_state == ST_LOCKOUT or (
            status_fields.get("restarts") is not None
            and status_fields["restarts"] >= 3
        ):
            return human_reason("LOCKOUT")
        if (
            status_fields.get("telem_age_ms") is not None
            and status_fields["telem_age_ms"] > 500
        ):
            return human_reason("TELEM_STALE")
        if (
            status_fields.get("hb_age_ms") is not None
            and status_fields["hb_age_ms"] > 250
        ):
            return human_reason("HB_STALE")
        if status_fields.get("est") == EST_FAILED:
            return human_reason("EST_FAILED")
        if status_fields.get("worker_alive") == 0:
            return human_reason("WORKER_CRASH")
        return "restart limit reached" if to_state == ST_LOCKOUT else "safety fault"

    def _evaluate_faults(self, now):
        active_items = [
            (name, entry, self._fault_ctx.get(name))
            for name, entry in self._faults.items()
            if entry["active"] and self._fault_ctx.get(name) is not None
        ]
        if not active_items:
            return

        min_d = min(ctx["d_start"] for _, _, ctx in active_items)
        min_s = min(ctx["s_start"] for _, _, ctx in active_items)
        with self.bridge._cv:
            d_base = max(min_d, self.bridge.decisions.base)
            s_base = max(min_s, self.bridge.statuses.base)
            decisions = self.bridge.decisions[d_base:]
            statuses = self.bridge.statuses[s_base:]

        for name, entry, ctx in active_items:
            stages = entry["stages"]
            d_off = max(0, ctx["d_start"] - d_base)
            s_off = max(0, ctx["s_start"] - s_base)
            new_decs = decisions[d_off:]
            new_stats = statuses[s_off:]

            if stages["detected"] == "pending":
                if self._has_detected(name, new_decs, new_stats, ctx):
                    stages["detected"] = "reached"
                    entry["reached_ms"]["detected"] = max(
                        0, int(round((now - ctx["started_at"]) * 1000))
                    )
                elif now > ctx["detect_deadline"]:
                    self._fail_fault(entry, "detected", "no target detection within timeout")
                    continue

            if stages["detected"] == "reached" and stages["response"] == "pending":
                resp_offset = self._find_response(name, new_decs, new_stats, ctx)
                if resp_offset is not None:
                    stages["response"] = "reached"
                    entry["reached_ms"]["response"] = max(
                        0, int(round((now - ctx["started_at"]) * 1000))
                    )
                    ctx["resp_idx"] = ctx["d_start"] + resp_offset
                elif now > ctx["detect_deadline"]:
                    self._fail_fault(entry, "response", "no target response within timeout")
                    continue

            if stages["response"] == "reached" and stages["recovery"] == "pending":
                resp_abs = (ctx["resp_idx"] + 1) if ctx["resp_idx"] is not None else ctx["d_start"]
                after_resp = decisions[max(0, resp_abs - d_base):]
                if self._has_recovered(name, after_resp):
                    stages["recovery"] = "reached"
                    entry["reached_ms"]["recovery"] = max(
                        0, int(round((now - ctx["started_at"]) * 1000))
                    )
                    entry["active"] = False
                    self._add_event("recovery", f"{entry['code']} {name} recovered")
                elif now > ctx["recovery_deadline"]:
                    self._fail_fault(entry, "recovery", "recovery timed out")

    def _fail_fault(self, entry, stage, reason):
        entry["stages"][stage] = "failed"
        entry["active"] = False
        entry["error"] = reason
        self._add_event("error", f"{entry['code']} {entry['name']}: {reason}")

    def _has_detected(self, name, new_decs, new_stats, ctx=None):
        if name in ("invalid_command", "inf_command"):
            return any(d.reason == R_NONFINITE for d in new_decs)
        if name == "extreme_command":
            return any(d.reason == R_SPEED for d in new_decs)
        if name in ("packet_duplicate", "duplicate_proposal"):
            dup_start = (ctx or {}).get("dup_rej_start", 0)
            return any(
                _parse_status_fields(s).get("dup_rej", dup_start) > dup_start
                for s in new_stats
            )
        if name in ("packet_delay", "packet_out_of_order"):
            old_start = (ctx or {}).get("old_rej_start", 0)
            return any(
                _parse_status_fields(s).get("old_rej", old_start) > old_start
                for s in new_stats
            )
        if name == "bad_crc":
            crc_start = (ctx or {}).get("crc_rej_start", 0)
            if any(
                _parse_status_fields(s).get("crc_rej", crc_start) > crc_start
                for s in new_stats
            ):
                return True
            target = self.target
            if target is not None and hasattr(target, "_counters"):
                start = (ctx or {}).get("rejected_frames_start", 0)
                return target._counters.get("rejected_frames", 0) > start
            return False
        if name in ("bad_version", "truncated_frame"):
            bad_start = (ctx or {}).get("bad_rej_start", 0)
            if any(
                _parse_status_fields(s).get("bad_rej", bad_start) > bad_start
                for s in new_stats
            ):
                return True
            target = self.target
            if target is not None and hasattr(target, "_counters"):
                start = (ctx or {}).get("rejected_frames_start", 0)
                return target._counters.get("rejected_frames", 0) > start
            return False
        if name == "gps_degrade":
            if any(d.state == ST_DEGRADED or d.reason == R_GPS for d in new_decs):
                return True
            return any(
                "state=DEGRADED" in s or _parse_status_fields(s).get("gps", 100) < 50
                for s in new_stats
            )
        if name in ("telemetry_loss", "comm_interrupt"):
            return any(
                d.state == ST_FAILSAFE or d.reason == R_TELEM_STALE for d in new_decs
            ) or any("state=FAILSAFE" in s for s in new_stats)
        if name == "geofence_breach":
            return any(
                d.state == ST_FAILSAFE or d.reason == R_GEOFENCE for d in new_decs
            ) or any("state=FAILSAFE" in s for s in new_stats)
        if name in ("estimator_freeze", "estimator_startup_hang"):
            return any(
                d.state == ST_FAILSAFE or d.reason in (R_EST_FAILED, R_HB_STALE)
                for d in new_decs
            ) or any(
                "state=FAILSAFE" in s or _parse_status_fields(s).get("est") == EST_FAILED
                for s in new_stats
            )
        if name == "estimator_crash":
            return any(
                d.state == ST_FAILSAFE or d.reason == R_WORKER_CRASH for d in new_decs
            ) or any(
                "state=FAILSAFE" in s or _parse_status_fields(s).get("worker_alive") == 0
                for s in new_stats
            )
        if name == "worker_restart":
            return any(
                d.state in (ST_FAILSAFE, ST_LOCKOUT)
                or d.reason in (R_WORKER_CRASH, R_LOCKOUT)
                for d in new_decs
            ) or any(
                "state=FAILSAFE" in s or "state=RECOVERY_LOCKOUT" in s
                for s in new_stats
            )
        if name in ("safety_rm_crash", "safety_rm_stall"):
            # A new safety_rm instance restarts loop_seq, so any drop
            # between consecutive STATUS lines (or below the start) is it.
            prev = (ctx or {}).get("loop_seq_start")
            for s in new_stats:
                fields = _parse_status_fields(s)
                if "state=INIT" in s:
                    return True
                seq = fields.get("loop_seq")
                if seq is not None:
                    if prev is not None and seq < prev:
                        return True
                    prev = seq
            # The respawned instance starts in INIT or FAILSAFE; either one
            # after the injection is the target reacting to the stall.
            return any(d.state in (ST_INIT, ST_FAILSAFE) for d in new_decs)
        return False

    def _find_response(self, name, new_decs, new_stats=None, ctx=None):
        if name in (
            "packet_duplicate",
            "packet_delay",
            "packet_out_of_order",
            "bad_version",
            "bad_crc",
            "truncated_frame",
            "duplicate_proposal",
        ):
            state_start = (ctx or {}).get("state_start", ST_NORMAL)
            if self._has_detected(name, new_decs, new_stats or [], ctx) and all(
                d.state == state_start for d in new_decs
            ):
                return len(new_decs)
            return None
        if name in ("safety_rm_crash", "safety_rm_stall"):
            seq_start = (ctx or {}).get("loop_seq_start")
            for i, d in enumerate(new_decs):
                if d.state in (ST_INIT, ST_FAILSAFE):
                    return i
            prev = seq_start
            for s in (new_stats or []):
                fields = _parse_status_fields(s)
                seq = fields.get("loop_seq")
                if "state=INIT" in s or (
                    prev is not None and seq is not None and seq < prev
                ):
                    return len(new_decs)
                if seq is not None:
                    prev = seq
            return None
        for i, d in enumerate(new_decs):
            if name in ("invalid_command", "inf_command") and d.action == ACT_HOLD:
                return i
            if name == "extreme_command" and d.action == ACT_CLAMP:
                return i
            if name == "gps_degrade" and d.state == ST_DEGRADED:
                return i
            if name in (
                "telemetry_loss",
                "comm_interrupt",
                "estimator_freeze",
                "estimator_crash",
                "estimator_startup_hang",
                "geofence_breach",
            ) and d.state == ST_FAILSAFE and d.action == ACT_HOLD:
                return i
            if name == "worker_restart" and d.action == ACT_HOLD:
                return i
        return None

    def _has_recovered(self, name, after_resp):
        if name in ("invalid_command", "inf_command", "extreme_command"):
            return any(d.action == ACT_PASS for d in after_resp)
        return any(d.state == ST_NORMAL for d in after_resp)

    def _add_event(self, kind, text, severity="INFO", state=None, display_text=None):
        t_s = round(time.monotonic() - self._t_start, 1)
        self._events.appendleft(
            {
                "t_s": t_s,
                "kind": kind,
                "severity": severity,
                "state": state,
                "text": text,
                "display": display_text or text,
            }
        )

    def _add_gate_event(self, base_text, display_base=None, state=None, severity="WARN"):
        t_s = round(time.monotonic() - self._t_start, 1)
        disp = display_base or base_text
        # Collapse into the most recent same-reason gate event. A non-gate event
        # (e.g. a state/telemetry line emitted between two decisions processed in
        # different loop ticks) must not split a burst; distinct gate reasons do.
        match = None
        for ev in self._events:
            if ev.get("kind") == "gate":
                if ev.get("base_text") == base_text and abs(t_s - float(ev.get("t_s", t_s))) <= 1.0:
                    match = ev
                break
            # Non-gate event: keep scanning for the nearest gate event.
        if match is not None:
            match["count"] += 1
            match["t_s"] = t_s
            match["text"] = f"{base_text} x{match['count']}"
            match["display"] = f"{disp} x{match['count']}"
            try:
                self._events.remove(match)
            except ValueError:
                pass
            self._events.appendleft(match)
        else:
            self._events.appendleft(
                {
                    "t_s": t_s,
                    "kind": "gate",
                    "severity": severity,
                    "state": state,
                    "base_text": base_text,
                    "count": 1,
                    "text": base_text,
                    "display": disp,
                }
            )

    # ------------------------------------------------------------------
    # Snapshot for SSE
    # ------------------------------------------------------------------

    def snapshot(self):
        now = time.monotonic()
        with self._lock:
            dec = self.bridge.latest_decision
            status_text = self.bridge.latest_status
            telem = self._last_telemetry
            if status_text is self._cached_status_text:
                status_fields = self._cached_status_fields
            else:
                status_fields = _parse_status_fields(status_text)
                self._cached_status_text = status_text
                self._cached_status_fields = status_fields

            source = read_target_label(status_text)
            state_name_str = ngproto.state_name(dec.state) if dec is not None else None
            reason_str = ngproto.reason_name(dec.reason) if dec is not None else None
            action_str = ngproto.action_name(dec.action) if dec is not None else None
            since_s = (
                round(now - self._state_since, 1)
                if self._state_since is not None
                else None
            )

            telem_age_ms = status_fields.get("telem_age_ms")
            hb_age_ms = status_fields.get("hb_age_ms")
            hold_ms = status_fields.get("hold_ms")
            link_ms = (
                int((now - self._last_rx_time) * 1000)
                if self._last_rx_time is not None
                else None
            )

            if self._last_gate_pair is not None:
                gate_dec, gate_proposed = self._last_gate_pair
            elif dec is not None:
                gate_dec = dec
                gate_proposed = (
                    self._sent_proposals.get(self._latest_decision_t_us)
                    if dec is self._latest_decision_obj
                    else None
                )
                if (
                    gate_proposed is None
                    and source
                    and (source == "qnx" or source.startswith("qnx-"))
                ):
                    gate_proposed = {"label": "on-target estimator"}
            else:
                gate_dec = None
                gate_proposed = None

            gate_reason_str = (
                ngproto.reason_name(gate_dec.reason)
                if gate_dec is not None
                else None
            )
            gate_action_str = (
                ngproto.action_name(gate_dec.action)
                if gate_dec is not None
                else None
            )
            accepted = (
                {
                    "vx": round(gate_dec.vx, 2),
                    "vy": round(gate_dec.vy, 2),
                    "vz": round(gate_dec.vz, 2),
                    "yaw_rate": round(gate_dec.yaw_rate, 2),
                }
                if gate_dec is not None
                else None
            )

            def _stream_stats(times, tx=False):
                if not times:
                    return {"hz": 0.0, "age_ms": None, "stale": False, "tx": tx}
                age_ms = max(0, int(round((now - times[-1]) * 1000)))
                cutoff = now - 1.0
                recent = [t for t in times if t >= cutoff]
                if now - times[0] >= 1.0:
                    hz = float(len(recent))
                elif len(recent) >= 2:
                    hz = round(
                        (len(recent) - 1) / max(0.05, recent[-1] - recent[0]), 1
                    )
                elif len(recent) == 1:
                    hz = 1.0
                else:
                    hz = 0.0
                return {
                    "hz": hz,
                    "age_ms": age_ms,
                    "stale": age_ms > 500,
                    "tx": tx,
                }

            streams = {
                "telem": _stream_stats(self._telem_tx_times, tx=True),
                "decision": _stream_stats(self._decision_rx_times, tx=False),
                "status": _stream_stats(self._status_rx_times, tx=False),
            }

            est_val = status_fields.get(
                "est", telem.estimator_health if telem is not None else None
            )
            est_label = (
                {0: "OK", 1: "DEGRADED", 2: "FAILED"}.get(est_val, "UNKNOWN")
                if est_val is not None
                else None
            )

            faults_copy = {
                k: {
                    "name": v["name"],
                    "code": v["code"],
                    "label": v["label"],
                    "active": v["active"],
                    "error": v["error"],
                    "elapsed_s": (
                        round(max(0.0, now - self._fault_ctx[k]["started_at"]), 1)
                        if v["active"] and k in self._fault_ctx
                        else None
                    ),
                    "stages": dict(v["stages"]),
                    "reached_ms": dict(v["reached_ms"]),
                }
                for k, v in self._faults.items()
            }

            uptime_ms = max(0, int(round((now - self._t_start) * 1000)))
            window_start = max(0, uptime_ms - 10_000)
            timeline_out = []
            prior = None
            for seg in self._timeline:
                if seg["t_start_ms"] <= window_start:
                    prior = seg
                else:
                    if prior is not None:
                        timeline_out.append(
                            {"state": prior["state"], "t_start_ms": window_start}
                        )
                        prior = None
                    timeline_out.append(dict(seg))
            if prior is not None:
                timeline_out.append(
                    {"state": prior["state"], "t_start_ms": window_start}
                )
            if not timeline_out:
                timeline_out.append(
                    {"state": state_name_str or "INIT", "t_start_ms": window_start}
                )

            worker_alive = (
                bool(status_fields["worker_alive"])
                if "worker_alive" in status_fields
                else None
            )

            next_state = None
            if dec is not None:
                if dec.state == ST_FAILSAFE:
                    next_state = "DEGRADED"
                elif dec.state == ST_DEGRADED:
                    next_state = "NORMAL"
                elif dec.state == ST_LOCKOUT:
                    next_state = "FAILSAFE"

            fallback_str = None
            if dec is not None and dec.state in (ST_FAILSAFE, ST_LOCKOUT):
                fallback_str = (
                    ngproto.action_name(dec.action)
                    if dec.action in (ACT_HOLD, ACT_LAND, ACT_RTL, ACT_DISARM)
                    else ngproto.action_name(self.sim.fallback_action)
                )

            drone = (
                {
                    "n": round(telem.pos_n, 3),
                    "e": round(telem.pos_e, 3),
                    "alt": round(telem.alt_m, 2),
                    "vn": round(telem.vel_n, 2),
                    "ve": round(telem.vel_e, 2),
                }
                if telem is not None
                else None
            )

            return {
                "state": {
                    "name": state_name_str,
                    "reason": reason_str,
                    "reason_text": human_reason(reason_str),
                    "fallback": fallback_str,
                    "since_s": since_s,
                    "uptime_s": round(now - self._t_start, 1),
                },
                "source": source,
                "target_addr": f"{self.bridge.target_addr[0]}:{self.bridge.target_addr[1]}",
                "uptime_ms": uptime_ms,
                "link_ms": link_ms,
                "streams": streams,
                "next_state": next_state,
                "restarts": self._restarts,
                "restart_window_max": 3,
                "timeline": timeline_out,
                "fault_ticks": [
                    dict(t) for t in self._fault_ticks if t["t_ms"] >= window_start
                ],
                "realtime": {
                    "loop_p50_us": status_fields.get("loop_p50_us"),
                    "loop_p95_us": status_fields.get("loop_p95_us"),
                    "loop_p99_us": status_fields.get(
                        "loop_p99_us", status_fields.get("p99_exec_us")
                    ),
                    "loop_max_us": status_fields.get(
                        "loop_max_us", status_fields.get("max_exec_us")
                    ),
                    "p99_exec_ns": status_fields.get("p99_exec_ns"),
                    "max_exec_ns": status_fields.get("max_exec_ns"),
                    "loop_miss": status_fields.get(
                        "loop_miss", status_fields.get("misses")
                    ),
                    "min_per_us": status_fields.get("min_per_us"),
                    "max_per_us": status_fields.get("max_per_us"),
                    "max_late_us": status_fields.get("max_late_us"),
                    "late_hist": status_fields.get("late_hist"),
                    "loop_prio": status_fields.get("loop_prio"),
                    "loop_policy": status_fields.get("loop_policy"),
                    "loop_seq": status_fields.get("loop_seq"),
                    "window_ticks": status_fields.get("window_ticks"),
                    "stress": (
                        bool(status_fields["stress"])
                        if "stress" in status_fields
                        else self._stress_enabled
                    ),
                    "budget_us": 10000,
                },
                "suite": self._suite_snapshot(),
                "recording": self._recording_info(now),
                "recovery": {
                    "telem_age_ms": telem_age_ms,
                    "telem_ok": (telem_age_ms <= 500) if telem_age_ms is not None else None,
                    "worker_alive": worker_alive,
                    "hb_age_ms": hb_age_ms,
                    "hb_ok": (hb_age_ms <= 250) if hb_age_ms is not None else None,
                    "hold_ms": hold_ms,
                    "hold_target_ms": 1000,
                },
                "processes": self._processes,
                "health": {
                    "telem_age_ms": telem_age_ms,
                    "hb_age_ms": hb_age_ms,
                    "gps_quality": status_fields.get(
                        "gps", telem.gps_quality if telem is not None else None
                    ),
                    "nav_confidence": status_fields.get(
                        "conf", telem.nav_confidence if telem is not None else None
                    ),
                    "estimator_health": est_label,
                    "flight_mode": (
                        ngproto.mode_name(telem.flight_mode)
                        if telem is not None
                        else None
                    ),
                    "alt_m": round(telem.alt_m, 1) if telem is not None else None,
                    "worker_alive": worker_alive,
                },
                "gate": {
                    "proposed": gate_proposed,
                    "accepted": accepted,
                    "action": gate_action_str,
                    "reason": gate_reason_str,
                    "reason_text": human_reason(gate_reason_str),
                },
                "faults": faults_copy,
                "metrics": {
                    "restarts": self._restarts,
                    "rejects": self._rejects,
                },
                "events": [
                    {
                        "t_s": ev["t_s"],
                        "kind": ev["kind"],
                        "severity": ev.get("severity", "INFO"),
                        "state": ev.get("state"),
                        "text": ev["text"],
                        "display": ev.get("display", ev["text"]),
                    }
                    for ev in self._events
                ],
                "path": list(self._path),
                "drone": drone,
            }
