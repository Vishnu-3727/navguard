"""DEV STAND-IN (not QNX) fake safety island for host UI development.

This is **not** the safety core and must never run on the vehicle. It is a
test-only Python port of the thresholds and rules in
``qnx/safety_rm/command_gate.c`` / ``state_machine.c`` so the host bridge,
dashboard and fault runner can be developed without a QNX target.

Every status message it prints or sends carries ``DEV STAND-IN (not QNX)``.
"""

import math
import socket
import threading
import time
from dataclasses import dataclass, replace

from host import ngproto
from host.ngproto import (
    ACT_CLAMP,
    ACT_HOLD,
    ACT_PASS,
    DEV_BANNER,
    EST_FAILED,
    EST_OK,
    MSG_STATUS,
    Proposal,
    R_ATTITUDE,
    R_CONF,
    R_EST_FAILED,
    R_GPS,
    R_HB_STALE,
    R_LOCKOUT,
    R_NONE,
    R_STALE_PROPOSAL,
    R_NONFINITE,
    R_OPERATOR,
    R_STATE,
    R_SPEED,
    R_TELEM_STALE,
    R_WORKER_CRASH,
    R_YAW,
    ST_DEGRADED,
    ST_FAILSAFE,
    ST_INIT,
    ST_LOCKOUT,
    ST_NORMAL,
    STATE_NAMES,
)

# Values copied from qnx/common/ng_config.h.
TELEM_STALE_NS = 500_000_000
HB_STALE_NS = 250_000_000
# qnx/common/ng_config.h NG_PROPOSAL_STALE_NS: a proposal older than 100 ms
# is not usable by the gate (microseconds, matching the wire t_us clock).
PROPOSAL_STALE_US = 100_000
GPS_DEGRADED_BELOW = 50
CONF_DEGRADED_BELOW = 60
MAX_RESTARTS = 3
RECOVERY_HOLD_NS = 1_000_000_000
# qnx/common/ng_config.h NG_STALE_SENDER_US: a sender clock more than 500 ms
# behind the last accepted packet is stale (microseconds; equal is fresh).
STALE_SENDER_US = 500_000
FENCE_RADIUS_M = 40.0
FENCE_ALT_MAX_M = 30.0
FENCE_REENTRY_MARGIN_M = 5.0

# Values copied from qnx/safety_rm/command_gate.c (+ ng_config.h).
LIMITS = {
    ST_NORMAL: (10.0, 3.0, 1.5708, 0.5236),
    ST_DEGRADED: (2.0, 1.0, 0.7854, 0.2618),
}


@dataclass
class Health:
    telem_age_ns: int = 0
    hb_age_ns: int = 0
    gps_quality: int = 0
    nav_confidence: int = 0
    estimator_health: int = EST_OK
    worker_alive: bool = True
    restarts_in_window: int = 0
    fence_dist_m: float = 0.0
    alt_m: float = 0.0


@dataclass
class Transition:
    from_state: int
    to_state: int
    reason: int
    t_ns: int


def gate_check(proposal, state):
    """Port of ng_gate_check: returns (action, reason, clamped Proposal)."""
    values = (
        proposal.vx, proposal.vy, proposal.vz,
        proposal.yaw_rate, proposal.roll, proposal.pitch,
    )
    if not all(math.isfinite(v) for v in values):
        return ACT_HOLD, R_NONFINITE, Proposal()

    if state not in LIMITS:
        return ACT_HOLD, R_STATE, Proposal()

    max_h, max_v, max_yaw, max_att = LIMITS[state]

    if abs(proposal.roll) > 2.0 * max_att or abs(proposal.pitch) > 2.0 * max_att:
        return ACT_HOLD, R_ATTITUDE, Proposal()

    out = replace(proposal)
    why = R_NONE
    clamped = False

    def note(reason):
        nonlocal why
        if why == R_NONE:
            why = reason

    magnitude = math.hypot(proposal.vx, proposal.vy)
    if magnitude > max_h:
        scale = max_h / magnitude
        out.vx = proposal.vx * scale
        out.vy = proposal.vy * scale
        note(R_SPEED)
        clamped = True

    if abs(out.vz) > max_v:
        out.vz = math.copysign(max_v, out.vz)
        note(R_SPEED)
        clamped = True

    if abs(out.yaw_rate) > max_yaw:
        out.yaw_rate = max(-max_yaw, min(max_yaw, out.yaw_rate))
        note(R_YAW)
        clamped = True

    if abs(out.roll) > max_att:
        out.roll = max(-max_att, min(max_att, out.roll))
        note(R_ATTITUDE)
        clamped = True

    if abs(out.pitch) > max_att:
        out.pitch = max(-max_att, min(max_att, out.pitch))
        note(R_ATTITUDE)
        clamped = True

    return (ACT_CLAMP if clamped else ACT_PASS), why, out


class SafetyStateMachine:
    """Port of ng_sm_step / ng_sm_operator_reset from state_machine.c."""

    def __init__(self, fallback=ACT_HOLD):
        self.fallback = fallback
        self.state = ST_INIT
        self.healthy_since_ns = 0
        self.healthy = False
        self.geofence_breach = False

    @staticmethod
    def _fence_bad(health):
        if not math.isfinite(health.fence_dist_m) or not math.isfinite(health.alt_m):
            return True
        if health.fence_dist_m > FENCE_RADIUS_M:
            return True
        if health.alt_m > FENCE_ALT_MAX_M:
            return True
        return False

    @staticmethod
    def _fence_inside_margin(health):
        if not math.isfinite(health.fence_dist_m) or not math.isfinite(health.alt_m):
            return False
        if health.fence_dist_m > (FENCE_RADIUS_M - FENCE_REENTRY_MARGIN_M):
            return False
        if health.alt_m > (FENCE_ALT_MAX_M - FENCE_REENTRY_MARGIN_M):
            return False
        return True

    def _enter(self, to_state, reason, now_ns):
        self.healthy = False
        if self.state == to_state:
            return None
        transition = Transition(self.state, to_state, reason, now_ns)
        self.state = to_state
        return transition

    def _hold_ok(self, healthy_now, now_ns):
        if not healthy_now:
            self.healthy = False
            return False
        if not self.healthy or now_ns < self.healthy_since_ns:
            self.healthy = True
            self.healthy_since_ns = now_ns
            return False
        return (now_ns - self.healthy_since_ns) >= RECOVERY_HOLD_NS

    def step(self, health, now_ns):
        if self.state == ST_LOCKOUT:
            return None
        if health.restarts_in_window >= MAX_RESTARTS:
            return self._enter(ST_LOCKOUT, R_LOCKOUT, now_ns)

        telem_fresh = health.telem_age_ns <= TELEM_STALE_NS
        hb_fresh = health.hb_age_ns <= HB_STALE_NS
        est_ok = health.estimator_health != EST_FAILED
        alive = bool(health.worker_alive)

        if not telem_fresh:
            return self._enter(ST_FAILSAFE, R_TELEM_STALE, now_ns)
        if not hb_fresh:
            return self._enter(ST_FAILSAFE, R_HB_STALE, now_ns)
        if not est_ok:
            return self._enter(ST_FAILSAFE, R_EST_FAILED, now_ns)
        if not alive:
            return self._enter(ST_FAILSAFE, R_WORKER_CRASH, now_ns)

        fence_bad = self._fence_bad(health)
        fence_inside_margin = self._fence_inside_margin(health)
        if fence_bad:
            self.geofence_breach = True
            return self._enter(ST_FAILSAFE, ngproto.R_GEOFENCE, now_ns)

        fully_healthy = (
            health.gps_quality >= GPS_DEGRADED_BELOW
            and health.nav_confidence >= CONF_DEGRADED_BELOW
        )

        if self.state == ST_INIT:
            if self._hold_ok(fully_healthy, now_ns):
                return self._enter(ST_NORMAL, R_NONE, now_ns)
            return None

        if self.state == ST_NORMAL:
            if not fully_healthy:
                why = R_GPS if health.gps_quality < GPS_DEGRADED_BELOW else R_CONF
                return self._enter(ST_DEGRADED, why, now_ns)
            self.healthy = False
            return None

        if self.state == ST_DEGRADED:
            if self._hold_ok(fully_healthy, now_ns):
                return self._enter(ST_NORMAL, R_NONE, now_ns)
            return None

        if self.state == ST_FAILSAFE:
            ok = fence_inside_margin if self.geofence_breach else True
            if self._hold_ok(ok, now_ns):
                self.geofence_breach = False
                return self._enter(ST_DEGRADED, R_NONE, now_ns)
            return None

        return None

    def operator_reset(self, health, now_ns):
        if self.state != ST_LOCKOUT:
            return None
        if health.telem_age_ns > TELEM_STALE_NS:
            return None
        if health.hb_age_ns > HB_STALE_NS:
            return None
        if health.estimator_health == EST_FAILED:
            return None
        if not health.worker_alive:
            return None
        self.geofence_breach = False
        return self._enter(ST_FAILSAFE, R_OPERATOR, now_ns)


_POS_LIMIT_M = 10000.0
_VEL_LIMIT_MPS = 100.0
_ALT_MIN_M = -100.0
_ALT_MAX_M = 5000.0
_QUALITY_MAX = 100
_HEALTH_MAX = 2
_FLIGHT_MODE_MAX = 5


def _telemetry_ranges_ok(t):
    """Port of ng_telemetry_ranges_ok from qnx/telemetry/packet_validation.c."""
    floats = (t.pos_n, t.pos_e, t.pos_d, t.vel_n, t.vel_e, t.vel_d, t.alt_m)
    if not all(math.isfinite(v) for v in floats):
        return ngproto.E_NONFINITE
    if not (-_POS_LIMIT_M <= t.pos_n <= _POS_LIMIT_M
            and -_POS_LIMIT_M <= t.pos_e <= _POS_LIMIT_M
            and -_POS_LIMIT_M <= t.pos_d <= _POS_LIMIT_M):
        return ngproto.E_RANGE
    if not (-_VEL_LIMIT_MPS <= t.vel_n <= _VEL_LIMIT_MPS
            and -_VEL_LIMIT_MPS <= t.vel_e <= _VEL_LIMIT_MPS
            and -_VEL_LIMIT_MPS <= t.vel_d <= _VEL_LIMIT_MPS):
        return ngproto.E_RANGE
    if not (_ALT_MIN_M <= t.alt_m <= _ALT_MAX_M):
        return ngproto.E_RANGE
    if t.gps_quality > _QUALITY_MAX or t.nav_confidence > _QUALITY_MAX:
        return ngproto.E_RANGE
    if t.estimator_health > _HEALTH_MAX:
        return ngproto.E_RANGE
    if t.flight_mode > _FLIGHT_MODE_MAX:
        return ngproto.E_RANGE
    return ngproto.OK


class FakeTarget:
    """DEV STAND-IN (not QNX) UDP safety island stand-in."""

    def __init__(self, bind_host="127.0.0.1", bind_port=47910):
        self.bind_addr = (bind_host, int(bind_port))
        self._sock = None
        self._thread = None
        self._running = threading.Event()
        self._lock = threading.RLock()

        self.sm = SafetyStateMachine()
        self._telem_last_seq = None
        self._prop_last_seq = None
        self.last_telem_us = None
        self.last_proposal_us = None
        self._last_proposal = None
        self._last_telem_rx_mono = None
        self._last_prop_rx_mono = None
        self.last_now_us = 0
        self.worker_alive = True
        self.restarts_in_window = 0
        self._pending_restarts = 0
        self._frozen_until_us = None
        self._crash_until_us = None
        self._hang_kill_us = None
        self._hang_respawn_us = None

        self._gps = 0
        self._conf = 0
        self._est = EST_OK
        self._pos_n = 0.0
        self._pos_e = 0.0
        self._alt_m = 0.0

        self.peer = None
        self.last_transition = None
        self.transition_count = 0
        self.transitions = []
        self.last_decision = None
        self.last_status = None
        self.last_reject = None
        self._decision_seq = 0
        self._status_seq = 0
        self._sent_first_status = False
        self._last_status_us = None
        self._rm_down_until_mono = None

        self._counters = {
            "frames_received": 0,
            "accepted_frames": 0,
            "rejected_frames": 0,
            "duplicate_rejected": 0,
            "old_rejected": 0,
            "stale_rejected": 0,
            "crc_rejected": 0,
            "decisions_sent": 0,
            "statuses_sent": 0,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(self.bind_addr)
        sock.settimeout(0.2)
        self.bind_addr = sock.getsockname()
        self._sock = sock
        self._running.set()
        self._thread = threading.Thread(
            target=self._run, name="fake-target", daemon=True
        )
        self._thread.start()
        print(
            f"{DEV_BANNER} fake target listening on "
            f"{self.bind_addr[0]}:{self.bind_addr[1]}",
            flush=True,
        )

    def stop(self):
        self._running.clear()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._thread is not None:
            self._thread.join(2.0)
            self._thread = None

    def is_alive(self):
        return self._thread is not None and self._thread.is_alive()

    # ------------------------------------------------------------------
    # Introspection / test hooks
    # ------------------------------------------------------------------

    @property
    def stats(self):
        with self._lock:
            return dict(self._counters)

    @property
    def state(self):
        return self.sm.state

    def wait_until(self, predicate, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.005)
        return predicate()

    def set_worker_alive(self, alive):
        with self._lock:
            self.worker_alive = bool(alive)

    def set_restarts(self, count):
        with self._lock:
            self.restarts_in_window = int(count)
            self._pending_restarts = 0
            if int(count) == 0:
                self._hang_kill_us = None
                self._hang_respawn_us = None

    def operator_reset(self):
        with self._lock:
            health = self._health(self.last_now_us)
            transition = self.sm.operator_reset(health, self.last_now_us * 1000)
            if transition is not None:
                self._record_transition(transition)
            return transition

    def _restart_rm(self, down_s):
        self._rm_down_until_mono = time.monotonic() + down_s
        self.sm = SafetyStateMachine()
        self._decision_seq = 0
        self._status_seq = 0
        self._sent_first_status = False
        self._last_status_us = None
        self.last_telem_us = None
        self.last_proposal_us = None
        self._last_proposal = None
        self._last_telem_rx_mono = None
        self._last_prop_rx_mono = None
        self._telem_last_seq = None
        self._prop_last_seq = None
        self.last_now_us = 0
        self._gps = 0
        self._conf = 0
        self._est = EST_OK
        self._pos_n = 0.0
        self._pos_e = 0.0
        self._alt_m = 0.0
        self.worker_alive = True
        self.restarts_in_window = 0
        self._pending_restarts = 0
        self._frozen_until_us = None
        self._crash_until_us = None
        self._hang_kill_us = None
        self._hang_respawn_us = None

    # ------------------------------------------------------------------
    # Receive loop
    # ------------------------------------------------------------------

    def _run(self):
        while self._running.is_set():
            try:
                data, addr = self._sock.recvfrom(65535)
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                break
            self._handle(data, addr)

    def _handle(self, data, addr):
        with self._lock:
            if self._rm_down_until_mono is not None:
                if time.monotonic() < self._rm_down_until_mono:
                    return
                self._rm_down_until_mono = None
            self._counters["frames_received"] += 1
            self.peer = addr
            try:
                header, payload = ngproto.decode(data)
            except ngproto.NgError as exc:
                self._counters["rejected_frames"] += 1
                self.last_reject = exc.code
                if exc.code == ngproto.E_CRC:
                    self._counters["crc_rejected"] += 1
                    self._send_status(self.last_now_us, addr)
                return

            if header.msg_type == ngproto.MSG_TELEMETRY:
                self._on_telemetry(header, payload, addr)
            elif header.msg_type == ngproto.MSG_PROPOSAL:
                self._on_proposal(header, payload, addr)
            elif header.msg_type == ngproto.MSG_FAULT:
                self._on_fault(header, payload, addr)

    def _seq_status(self, kind, seq):
        attr = "_telem_last_seq" if kind == "telemetry" else "_prop_last_seq"
        last = getattr(self, attr)
        if last is None:
            setattr(self, attr, seq)
            return "ok"
        diff = (seq - last) & 0xFFFFFFFF
        if diff == 0:
            return "duplicate"
        if diff < 0x80000000:
            setattr(self, attr, seq)
            return "ok"
        return "old"

    def _on_telemetry(self, header, payload, addr):
        # qnx/telemetry/telemetry_rx.c resets both trackers after a 1 s gap in
        # received frames of this type, so a restarted sender can begin at
        # seq=1 again. The gap is wall time, not sender t_us.
        now_mono = time.monotonic()
        if (
            self._last_telem_rx_mono is not None
            and now_mono - self._last_telem_rx_mono > 1.0
        ):
            self._telem_last_seq = None
            self.last_telem_us = None
        self._last_telem_rx_mono = now_mono

        # Sender-clock freshness first (mirror of ng_freshness_check): a
        # packet stamped more than 500 ms behind the newest accepted telemetry
        # is stale even when its sequence number is newer. Rejected packets
        # never advance the sequence tracker or the accepted timestamp.
        if (
            self.last_telem_us is not None
            and header.t_us < self.last_telem_us
            and self.last_telem_us - header.t_us > STALE_SENDER_US
        ):
            self._counters["stale_rejected"] += 1
            self._send_status(self.last_now_us, addr)
            return

        telemetry = ngproto.decode_telemetry(payload)
        err = _telemetry_ranges_ok(telemetry)
        if err != ngproto.OK:
            self._counters["rejected_frames"] += 1
            self.last_reject = err
            self._send_status(self.last_now_us, addr)
            return

        # Commit the sequence tracker only after range validation, as
        # telemetry_rx.c:495-520 does: a rejected frame must not consume seq.
        status = self._seq_status("telemetry", header.seq)
        if status == "duplicate":
            self._counters["duplicate_rejected"] += 1
            self._send_status(self.last_now_us, addr)
            return
        if status == "old":
            self._counters["old_rejected"] += 1
            self._send_status(self.last_now_us, addr)
            return

        self._counters["accepted_frames"] += 1
        self.last_telem_us = header.t_us
        self.last_now_us = header.t_us
        self._gps = telemetry.gps_quality
        self._conf = telemetry.nav_confidence
        self._pos_n = telemetry.pos_n
        self._pos_e = telemetry.pos_e
        self._alt_m = telemetry.alt_m
        if self._frozen_until_us is not None:
            if header.t_us < self._frozen_until_us:
                self._est = EST_FAILED
            else:
                self._frozen_until_us = None
                self._est = telemetry.estimator_health
        else:
            self._est = telemetry.estimator_health
        if self._crash_until_us is not None and header.t_us >= self._crash_until_us:
            self._crash_until_us = None
            self.worker_alive = True
            # Count each injected restart once, at the worker's comeback.
            self.restarts_in_window += self._pending_restarts
            self._pending_restarts = 0
        self._advance_hang(header.t_us)

        self._advance_state(header.t_us, addr)

        # A telemetry frame carries no command. Mirror ng_safety_tick: only a
        # recent proposal may produce a PASS, and it must pass the gate again
        # against the current state. Otherwise the decision is a hold, never a
        # PASS merely because telemetry arrived.
        if self.sm.state not in (ST_NORMAL, ST_DEGRADED):
            action, reason, clamped = ACT_HOLD, R_STATE, None
        elif (
            self._last_proposal is not None
            and self.last_proposal_us is not None
            and 0 <= header.t_us - self.last_proposal_us <= PROPOSAL_STALE_US
        ):
            action, reason, clamped = gate_check(
                self._last_proposal, self.sm.state
            )
        else:
            action, reason, clamped = ACT_HOLD, R_STALE_PROPOSAL, None
        self._emit_decision(header.t_us, action, reason, clamped, addr)

    def _on_proposal(self, header, payload, addr):
        now_mono = time.monotonic()
        if (
            self._last_prop_rx_mono is not None
            and now_mono - self._last_prop_rx_mono > 1.0
        ):
            self._prop_last_seq = None
            self.last_proposal_us = None
            self._last_proposal = None
        self._last_prop_rx_mono = now_mono

        if (
            self.last_proposal_us is not None
            and header.t_us < self.last_proposal_us
            and self.last_proposal_us - header.t_us > STALE_SENDER_US
        ):
            self._counters["stale_rejected"] += 1
            self._send_status(self.last_now_us, addr)
            return

        status = self._seq_status("proposal", header.seq)
        if status == "duplicate":
            self._counters["duplicate_rejected"] += 1
            self._send_status(self.last_now_us, addr)
            return
        if status == "old":
            self._counters["old_rejected"] += 1
            self._send_status(self.last_now_us, addr)
            return

        proposal = ngproto.decode_proposal(payload)
        self._counters["accepted_frames"] += 1
        self.last_now_us = header.t_us
        self._advance_hang(header.t_us)
        if self._hang_kill_us is None and self._hang_respawn_us is None:
            self.last_proposal_us = header.t_us
            self._last_proposal = proposal

        self._advance_state(header.t_us, addr)

        action, reason, clamped = gate_check(proposal, self.sm.state)
        self._emit_decision(header.t_us, action, reason, clamped, addr)

    def _on_fault(self, header, payload, addr):
        cmd = payload.decode("utf-8", "replace").strip().lower()
        t_us = max(self.last_now_us, header.t_us)
        self.last_now_us = t_us
        self._counters["accepted_frames"] += 1
        if cmd == "estimator_freeze":
            self._frozen_until_us = t_us + 1_500_000
            self._est = EST_FAILED
            self._advance_state(t_us, addr)
            self._send_status(t_us, addr)
            self._emit_decision(t_us, ACT_HOLD, R_EST_FAILED, None, addr)
        elif cmd == "estimator_crash":
            self.worker_alive = False
            self._crash_until_us = t_us + 1_500_000
            self._pending_restarts += 1
            self._advance_state(t_us, addr)
            self._send_status(t_us, addr)
            self._emit_decision(t_us, ACT_HOLD, R_WORKER_CRASH, None, addr)
        elif cmd == "estimator_startup_hang":
            last_hb_us = (
                self.last_proposal_us
                if self.last_proposal_us is not None
                else t_us
            )
            self._hang_kill_us = last_hb_us + 400_000
            self._hang_respawn_us = None
            self._pending_restarts += 1
            self._advance_hang(t_us)
            self._advance_state(t_us, addr)
            self._send_status(t_us, addr)
        elif cmd == "worker_restart":
            self.worker_alive = False
            self._crash_until_us = t_us + 250_000
            # restarts_in_window is advanced once per injection when the
            # worker actually comes back (in _on_telemetry), not here.
            self._pending_restarts += 1
            self._advance_state(t_us, addr)
            self._send_status(t_us, addr)
            reason = R_LOCKOUT if self.sm.state == ST_LOCKOUT else R_WORKER_CRASH
            self._emit_decision(t_us, ACT_HOLD, reason, None, addr)
        elif cmd == "operator_reset":
            if self.sm.state != ST_LOCKOUT:
                self.restarts_in_window = 0
                self._pending_restarts = 0
                self._send_status(t_us, addr)
                return
            health = self._health(t_us)
            transition = self.sm.operator_reset(health, t_us * 1000)
            if transition is not None:
                self.restarts_in_window = 0
                self._pending_restarts = 0
                self._record_transition(transition)
                self._send_status(t_us, addr)
                self._emit_decision(t_us, ACT_HOLD, R_OPERATOR, None, addr)
        elif cmd == "safety_rm_crash":
            self._restart_rm(0.150)
        elif cmd == "safety_rm_stall":
            self._restart_rm(0.300)
        elif cmd in ("cpu_stress_on", "cpu_stress_off"):
            pass

    # ------------------------------------------------------------------
    # State, decisions, status
    # ------------------------------------------------------------------

    def _advance_hang(self, t_us):
        if self._hang_kill_us is not None and t_us > self._hang_kill_us:
            self._hang_kill_us = None
            self.worker_alive = False
            self._hang_respawn_us = t_us + 200_000
        if self._hang_respawn_us is not None and t_us >= self._hang_respawn_us:
            self._hang_respawn_us = None
            self._hang_kill_us = None
            self.worker_alive = True
            self.last_proposal_us = t_us
            self.restarts_in_window += self._pending_restarts
            self._pending_restarts = 0
            self._last_status_us = None

    def _health(self, now_us):
        if self.last_telem_us is None:
            telem_age_ns = 10 ** 12
        else:
            telem_age_ns = max(0, now_us - self.last_telem_us) * 1000
        if self.last_proposal_us is None:
            # qnx/safety_rm/safety_tick.c:39 maps hb_ns == 0 (no heartbeat
            # ever) to UINT64_MAX so the state machine stays stale.
            hb_age_ns = 10 ** 12
        else:
            hb_age_ns = max(0, now_us - self.last_proposal_us) * 1000
        fence_dist_m = math.sqrt(self._pos_n * self._pos_n + self._pos_e * self._pos_e)
        return Health(
            telem_age_ns=telem_age_ns,
            hb_age_ns=hb_age_ns,
            gps_quality=self._gps,
            nav_confidence=self._conf,
            estimator_health=self._est,
            worker_alive=self.worker_alive,
            restarts_in_window=self.restarts_in_window,
            fence_dist_m=fence_dist_m,
            alt_m=self._alt_m,
        )

    def _advance_state(self, t_us, addr):
        health = self._health(t_us)
        transition = self.sm.step(health, t_us * 1000)
        if transition is None:
            if (
                not self._sent_first_status
                or self._last_status_us is None
                or (t_us - self._last_status_us) >= 100_000
            ):
                self._send_status(t_us, addr)
            return
        self._record_transition(transition)
        self._send_status(t_us, addr)

    def _record_transition(self, transition):
        self.transition_count += 1
        self.last_transition = transition
        self.transitions.append(transition)
        text = (
            f"{DEV_BANNER} transition "
            f"{STATE_NAMES.get(transition.from_state, '?')} -> "
            f"{STATE_NAMES.get(transition.to_state, '?')} "
            f"reason={ngproto.reason_name(transition.reason)}"
        )
        print(text, flush=True)

    def _emit_decision(self, t_us, action, reason, clamped, addr):
        if clamped is None:
            vx = vy = vz = yaw_rate = 0.0
        else:
            vx, vy, vz, yaw_rate = (
                clamped.vx, clamped.vy, clamped.vz, clamped.yaw_rate
            )
        decision = ngproto.Decision(
            state=self.sm.state,
            action=action,
            reason=reason,
            vx=vx,
            vy=vy,
            vz=vz,
            yaw_rate=yaw_rate,
            loop_seq=self._decision_seq,
        )
        self._decision_seq += 1
        frame = ngproto.encode_decision(self._decision_seq, t_us, decision)
        self._sendto(frame, addr)
        self._counters["decisions_sent"] += 1
        self.last_decision = decision

    def _send_status(self, t_us, addr):
        health = self._health(t_us)
        telem_age_ms = health.telem_age_ns // 1_000_000
        hb_age_ms = 1000000 if self.last_proposal_us is None else (
            health.hb_age_ns // 1_000_000
        )
        if self.sm.state == ST_NORMAL:
            hold_ms = RECOVERY_HOLD_NS // 1_000_000
        elif self.sm.healthy:
            hold_ms = min(
                RECOVERY_HOLD_NS // 1_000_000,
                max(0, (t_us * 1000 - self.sm.healthy_since_ns) // 1_000_000),
            )
        else:
            hold_ms = 0

        text = (
            f"{DEV_BANNER} target=dev-stand-in "
            f"state={STATE_NAMES.get(self.sm.state, '?')} "
            f"gps={self._gps} conf={self._conf} est={self._est} "
            f"worker_alive={int(self.worker_alive)} "
            f"restarts={self.restarts_in_window} "
            f"telem_age_ms={telem_age_ms} hb_age_ms={hb_age_ms} hold_ms={hold_ms} "
            f"rx_ok={self._counters['accepted_frames']} "
            f"dup_rej={self._counters['duplicate_rejected']} "
            f"old_rej={self._counters['old_rejected']} "
            f"crc_rej={self._counters['crc_rejected']} "
            f"loop_seq={self._decision_seq} "
            f"t_us={t_us}"
        )
        self._status_seq += 1
        frame = ngproto.encode_variable(MSG_STATUS, self._status_seq, t_us, text.encode())
        self._sendto(frame, addr)
        self._counters["statuses_sent"] += 1
        self.last_status = text
        self._sent_first_status = True
        self._last_status_us = t_us
        print(text, flush=True)

    def _sendto(self, frame, addr):
        if self._sock is None or addr is None:
            return
        try:
            self._sock.sendto(frame, addr)
        except OSError:
            pass
