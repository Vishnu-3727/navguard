"""Background 50 Hz flight loop driving the simulator, bridge, and fault state."""

from collections import deque
import json
import math
import re
import threading
import time

from host import ngproto
from host.dev.fake_target import DEV_BANNER
from host.ngproto import (
    ACT_CLAMP,
    ACT_DISARM,
    ACT_HOLD,
    ACT_LAND,
    ACT_PASS,
    ACT_RTL,
    EST_FAILED,
    Proposal,
    R_EST_FAILED,
    R_GPS,
    R_HB_STALE,
    R_LOCKOUT,
    R_NONFINITE,
    R_SPEED,
    R_TELEM_STALE,
    R_WORKER_CRASH,
    ST_DEGRADED,
    ST_FAILSAFE,
    ST_LOCKOUT,
    ST_NORMAL,
)
from host.simulator.scenarios import SCENARIOS

FAULT_SPECS = (
    ("gps_degrade", "F01", "gps degrade"),
    ("telemetry_loss", "F02", "telem loss"),
    ("estimator_freeze", "F03", "est freeze"),
    ("estimator_crash", "F04", "est crash"),
    ("invalid_command", "F05", "invalid cmd"),
    ("extreme_command", "F07", "extreme cmd"),
    ("packet_duplicate", "F08", "pkt dup"),
    ("packet_delay", "F10", "pkt delay"),
    ("comm_interrupt", "F11", "comm drop"),
    ("worker_restart", "F14", "wkr restart"),
)

FAULT_NAMES = tuple(spec[0] for spec in FAULT_SPECS)
STAGES = ("requested", "injected", "detected", "response", "recovery")

_TARGET_RE = re.compile(r"(?:^|\s)target=(\S+)")
_PROCESSES_RE = re.compile(r"(?:^|\s)processes=(\[[^\n]*\])")
_KV_INT_RE = {
    "gps": re.compile(r"(?:^|\s)gps=(\d+)"),
    "conf": re.compile(r"(?:^|\s)conf=(\d+)"),
    "est": re.compile(r"(?:^|\s)est=(\d+)"),
    "worker_alive": re.compile(r"(?:^|\s)worker_alive=(\d+)"),
    "restarts": re.compile(r"(?:^|\s)restarts=(\d+)"),
}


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


def read_target_label(latest_status):
    """Extract target label only from the target's own STATUS self-report."""
    if not latest_status:
        return None
    match = _TARGET_RE.search(latest_status)
    if match is not None:
        return match.group(1)
    if DEV_BANNER in latest_status:
        return "dev-stand-in"
    return "unknown-target"


def _parse_status_fields(text):
    if not text:
        return {}
    out = {}
    for key, regex in _KV_INT_RE.items():
        m = regex.search(text)
        if m is not None:
            out[key] = int(m.group(1))
    return out


def _percentile(sorted_vals, pct):
    if not sorted_vals:
        return None
    idx = int(math.ceil((pct / 100.0) * len(sorted_vals))) - 1
    idx = max(0, min(len(sorted_vals) - 1, idx))
    return sorted_vals[idx]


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

    def __init__(self, bridge, sim, rate_hz=50):
        self.bridge = bridge
        self.sim = sim
        self.rate_hz = float(rate_hz)
        self.dt = 1.0 / self.rate_hz
        self._scenario = SCENARIOS["square_mission"]

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread = None

        self._t_start = time.monotonic()
        self._path = deque(maxlen=400)
        self._events = deque(maxlen=80)
        self._loop_us = deque(maxlen=250)
        self._timeline = deque(maxlen=200)
        self._timeline.append({"state": "INIT", "t_start_ms": 0})

        self._seen_decisions = 0
        self._seen_statuses = 0
        self._last_state = None
        self._state_since = None
        self._healthy_since = None
        self._last_gate_sig = None
        self._last_rx_time = None
        self._last_proposed = None
        self._last_telemetry = None
        self._last_telem_tx = None
        self._last_prop_tx = None

        self._misses = 0
        self._rejects = 0
        self._restarts = None
        self._processes = None

        self._gps_override_until = None
        self._telem_loss_until = None
        self._comm_drop_until = None
        self._invalid_cmd_until = None
        self._extreme_cmd_until = None

        self._faults = {
            name: _blank_fault_entry(name, code, label)
            for name, code, label in FAULT_SPECS
        }
        self._fault_ctx = {}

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
        self._thread = threading.Thread(
            target=self._run, name="flight-loop", daemon=True
        )
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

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

            self._fault_ctx[name] = {
                "started_at": now,
                "d_start": d_start,
                "s_start": s_start,
                "resp_idx": None,
                "detect_deadline": now + 2.5,
                "recovery_deadline": now + 6.5,
            }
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
        elif name == "telemetry_loss":
            self._telem_loss_until = now + 0.85
            entry["stages"]["injected"] = "reached"
        elif name == "comm_interrupt":
            self._comm_drop_until = now + 0.85
            entry["stages"]["injected"] = "reached"
        elif name == "packet_delay":
            frame = self.bridge.inject_delay(delay_s=0.15)
            if frame is None:
                raise RuntimeError("no proposal frame to delay")
            entry["stages"]["injected"] = "reached"
        elif name == "packet_duplicate":
            frame = self.bridge.inject_duplicate()
            if frame is None:
                raise RuntimeError("no proposal frame to duplicate")
            entry["stages"]["injected"] = "reached"
        elif name == "invalid_command":
            self._invalid_cmd_until = now + 0.30
            frame = self.bridge.inject_nonfinite()
            if not frame:
                raise RuntimeError("failed to send NaN proposal")
            self._last_prop_tx = now
            entry["stages"]["injected"] = "reached"
        elif name == "extreme_command":
            self._extreme_cmd_until = now + 0.30
            frame = self.bridge.inject_extreme()
            if not frame:
                raise RuntimeError("failed to send extreme proposal")
            self._last_prop_tx = now
            entry["stages"]["injected"] = "reached"
        elif name in ("estimator_freeze", "estimator_crash", "worker_restart"):
            frame = self.bridge.send_fault(name)
            if not frame:
                raise RuntimeError(f"failed to send {name} frame")
            entry["stages"]["injected"] = "reached"

    def operator_reset(self):
        with self._lock:
            self._gps_override_until = None
            self._telem_loss_until = None
            self._comm_drop_until = None
            self._invalid_cmd_until = None
            self._extreme_cmd_until = None
            self.bridge.send_fault("operator_reset")
            self._add_event("operator", "operator reset sent")

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------

    def _run(self):
        next_tick = time.monotonic()
        prev_start = next_tick
        while not self._stop_event.is_set():
            tick_start = time.monotonic()
            loop_dt_us = int((tick_start - prev_start) * 1_000_000)
            prev_start = tick_start
            if self.sim.tick > 0:
                self._loop_us.append(loop_dt_us)
                if loop_dt_us > int(self.dt * 1_500_000):
                    self._misses += 1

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

            if latest_decision is not None and latest_decision.action in (
                ACT_HOLD,
                ACT_LAND,
                ACT_RTL,
                ACT_DISARM,
            ):
                self.sim.apply_fallback(latest_decision.action)

            telemetry = self.sim.step(latest_decision)
            if self._gps_override_until is not None:
                if now < self._gps_override_until:
                    telemetry.gps_quality = 20
                else:
                    self._gps_override_until = None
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
            else:
                self.bridge.send_telemetry(telemetry)
                self._last_telem_tx = now

            if not comm_dropped:
                if self._invalid_cmd_until is not None and now < self._invalid_cmd_until:
                    self.bridge.inject_nonfinite()
                    self._last_proposed = {
                        "vx": 1.0,
                        "vy": 0.0,
                        "vz": None,
                        "yaw_rate": 0.0,
                    }
                    self._last_prop_tx = now
                elif (
                    self._extreme_cmd_until is not None
                    and now < self._extreme_cmd_until
                ):
                    self._invalid_cmd_until = None
                    self.bridge.inject_extreme()
                    self._last_proposed = {
                        "vx": 50.0,
                        "vy": 0.0,
                        "vz": 0.0,
                        "yaw_rate": 0.0,
                    }
                    self._last_prop_tx = now
                else:
                    self._invalid_cmd_until = None
                    self._extreme_cmd_until = None
                    scen_tick = self._scenario.at(self.sim.tick)
                    proposal = Proposal(
                        vx=scen_tick.vn, vy=scen_tick.ve, vz=scen_tick.vd
                    )
                    self.bridge.send_proposal(proposal)
                    self._last_proposed = {
                        "vx": round(proposal.vx, 2),
                        "vy": round(proposal.vy, 2),
                        "vz": round(proposal.vz, 2),
                        "yaw_rate": round(proposal.yaw_rate, 2),
                    }
                    self._last_prop_tx = now

            self._evaluate_faults(now)
            self._update_recovery_hold(now)

    def _update_recovery_hold(self, now):
        if self._last_state not in (ST_FAILSAFE, ST_DEGRADED):
            self._healthy_since = None
            return

        status_fields = _parse_status_fields(self.bridge.latest_status)
        telem = self._last_telemetry
        telem_age_ms = (
            int((now - self._last_telem_tx) * 1000)
            if self._last_telem_tx is not None
            else None
        )
        hb_age_ms = (
            int((now - self._last_prop_tx) * 1000)
            if self._last_prop_tx is not None
            else None
        )
        worker_alive = (
            bool(status_fields["worker_alive"])
            if "worker_alive" in status_fields
            else None
        )
        est_val = status_fields.get(
            "est", telem.estimator_health if telem is not None else None
        )
        gps = status_fields.get(
            "gps", telem.gps_quality if telem is not None else None
        )
        conf = status_fields.get(
            "conf", telem.nav_confidence if telem is not None else None
        )

        telem_ok = telem_age_ms is not None and telem_age_ms <= 500
        hb_ok = hb_age_ms is not None and hb_age_ms <= 250
        worker_ok = worker_alive is True
        est_ok = est_val is None or est_val != EST_FAILED
        healthy = telem_ok and hb_ok and worker_ok and est_ok

        if self._last_state == ST_DEGRADED:
            gps_ok = gps is None or gps >= 50
            conf_ok = conf is None or conf >= 60
            healthy = healthy and gps_ok and conf_ok

        if healthy:
            if self._healthy_since is None:
                self._healthy_since = now
        else:
            self._healthy_since = None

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
            if "restarts" in fields:
                self._restarts = fields["restarts"]
            procs = _parse_processes(status_text)
            if procs is not None:
                self._processes = procs

        for dec in new_decisions:
            if dec.state != self._last_state:
                state_str = ngproto.state_name(dec.state)
                if self._last_state is not None:
                    msg = (
                        f"{ngproto.state_name(self._last_state)}->"
                        f"{state_str} "
                        f"{ngproto.reason_name(dec.reason)}"
                    )
                    self._add_event("transition", msg)
                self._last_state = dec.state
                self._state_since = now
                self._healthy_since = None
                self._timeline.append(
                    {
                        "state": state_str,
                        "t_start_ms": max(0, int(round((now - self._t_start) * 1000))),
                    }
                )

            if dec.action in (ACT_HOLD, ACT_CLAMP):
                self._rejects += 1
                base_text = (
                    f"{ngproto.action_name(dec.action)} "
                    f"{ngproto.reason_name(dec.reason)}"
                )
                self._add_gate_event(base_text)

    def _evaluate_faults(self, now):
        with self.bridge._cv:
            decisions = list(self.bridge.decisions)
            statuses = list(self.bridge.statuses)

        for name, entry in self._faults.items():
            if not entry["active"]:
                continue
            ctx = self._fault_ctx.get(name)
            if ctx is None:
                continue

            stages = entry["stages"]
            new_decs = decisions[ctx["d_start"] :]
            new_stats = statuses[ctx["s_start"] :]

            if stages["detected"] == "pending":
                if self._has_detected(name, new_decs, new_stats):
                    stages["detected"] = "reached"
                    entry["reached_ms"]["detected"] = max(
                        0, int(round((now - ctx["started_at"]) * 1000))
                    )
                elif now > ctx["detect_deadline"]:
                    self._fail_fault(entry, "detected", "no target detection within timeout")
                    continue

            if stages["detected"] == "reached" and stages["response"] == "pending":
                resp_offset = self._find_response(name, new_decs)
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
                after_resp = decisions[(ctx["resp_idx"] or ctx["d_start"]) + 1 :]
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

    def _has_detected(self, name, new_decs, new_stats):
        if name == "invalid_command":
            return any(d.reason == R_NONFINITE for d in new_decs)
        if name == "extreme_command":
            return any(d.reason == R_SPEED for d in new_decs)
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
        if name == "estimator_freeze":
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
        return False

    def _find_response(self, name, new_decs):
        for i, d in enumerate(new_decs):
            if name == "invalid_command" and d.action == ACT_HOLD:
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
            ) and d.state == ST_FAILSAFE and d.action == ACT_HOLD:
                return i
            if name == "worker_restart" and d.action == ACT_HOLD:
                return i
        return None

    def _has_recovered(self, name, after_resp):
        if name in ("invalid_command", "extreme_command"):
            return any(d.action == ACT_PASS for d in after_resp)
        return any(d.state == ST_NORMAL for d in after_resp)

    def _add_event(self, kind, text):
        t_s = round(time.monotonic() - self._t_start, 1)
        self._events.appendleft({"t_s": t_s, "kind": kind, "text": text})

    def _add_gate_event(self, base_text):
        t_s = round(time.monotonic() - self._t_start, 1)
        if (
            self._events
            and self._events[0]["kind"] == "gate"
            and self._events[0].get("base_text") == base_text
        ):
            ev = self._events[0]
            ev["count"] += 1
            ev["t_s"] = t_s
            ev["text"] = f"{base_text} x{ev['count']}"
        else:
            self._events.appendleft(
                {
                    "t_s": t_s,
                    "kind": "gate",
                    "base_text": base_text,
                    "count": 1,
                    "text": base_text,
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
            status_fields = _parse_status_fields(status_text)

            source = read_target_label(status_text)
            state_name_str = ngproto.state_name(dec.state) if dec is not None else None
            reason_str = ngproto.reason_name(dec.reason) if dec is not None else None
            action_str = ngproto.action_name(dec.action) if dec is not None else None
            since_s = (
                round(now - self._state_since, 1)
                if self._state_since is not None
                else None
            )

            telem_age_ms = (
                int((now - self._last_telem_tx) * 1000)
                if self._last_telem_tx is not None
                else None
            )
            hb_age_ms = (
                int((now - self._last_prop_tx) * 1000)
                if self._last_prop_tx is not None
                else None
            )
            link_ms = (
                int((now - self._last_rx_time) * 1000)
                if self._last_rx_time is not None
                else None
            )

            sorted_us = sorted(self._loop_us)
            loop_ms = round(sorted_us[-1] / 1000.0, 1) if sorted_us else None

            accepted = (
                {
                    "vx": round(dec.vx, 2),
                    "vy": round(dec.vy, 2),
                    "vz": round(dec.vz, 2),
                    "yaw_rate": round(dec.yaw_rate, 2),
                }
                if dec is not None
                else None
            )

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
            if dec is not None and dec.state == ST_NORMAL:
                hold_ms = 1000
            elif dec is not None and dec.state in (ST_FAILSAFE, ST_DEGRADED):
                hold_ms = (
                    min(1000, max(0, int(round((now - self._healthy_since) * 1000))))
                    if self._healthy_since is not None
                    else 0
                )
            else:
                hold_ms = 0

            next_state = None
            if dec is not None:
                if dec.state == ST_FAILSAFE:
                    next_state = "DEGRADED"
                elif dec.state == ST_DEGRADED:
                    next_state = "NORMAL"
                elif dec.state == ST_LOCKOUT:
                    next_state = "FAILSAFE"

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
                    "fallback": ngproto.action_name(self.sim.fallback_action),
                    "since_s": since_s,
                    "uptime_s": round(now - self._t_start, 1),
                },
                "source": source,
                "target_addr": f"{self.bridge.target_addr[0]}:{self.bridge.target_addr[1]}",
                "uptime_ms": uptime_ms,
                "link_ms": link_ms,
                "loop_ms": loop_ms,
                "next_state": next_state,
                "restarts": self._restarts,
                "restart_window_max": 3,
                "timeline": timeline_out,
                "recovery": {
                    "telem_age_ms": telem_age_ms,
                    "telem_ok": telem_age_ms is not None and telem_age_ms <= 500,
                    "worker_alive": worker_alive,
                    "hb_age_ms": hb_age_ms,
                    "hb_ok": hb_age_ms is not None and hb_age_ms <= 250,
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
                    "proposed": self._last_proposed,
                    "accepted": accepted,
                    "action": action_str,
                    "reason": reason_str,
                },
                "faults": faults_copy,
                "metrics": {
                    "p50_us": _percentile(sorted_us, 50),
                    "p95_us": _percentile(sorted_us, 95),
                    "p99_us": _percentile(sorted_us, 99),
                    "max_us": max(sorted_us) if sorted_us else None,
                    "misses": self._misses,
                    "restarts": self._restarts,
                    "rejects": self._rejects,
                },
                "events": [
                    {"t_s": ev["t_s"], "kind": ev["kind"], "text": ev["text"]}
                    for ev in self._events
                ],
                "path": list(self._path),
                "drone": drone,
            }
