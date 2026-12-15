"""F01-F22 fault definitions, execution, recovery checks and the JSON report.

The definitions are data: id, injection, expected state/action/reason, the
recovery path the design requires and a per-fault detection timeout.
``run_faults`` drives a ``QnxBridge`` (and, for the local stand-in, the
``FakeTarget`` object) and returns one result dict per fault.

Every fault is checked end to end: the injection happens, the target detects
it, the expected state/action/reason appears, unsafe input is rejected and the
recovery path matches ``qnx/safety_rm/state_machine.c``:

* FAILSAFE may only leave through DEGRADED after at least 1000 ms of healthy
  input, and only reach NORMAL after a further 1000 ms. It never jumps
  straight to NORMAL.
* DEGRADED returns to NORMAL after 1000 ms of healthy input.
* Frame rejects and command holds require no state change.
* RECOVERY_LOCKOUT only leaves through an operator reset (to FAILSAFE).

``detect_ms`` and ``recovery_ms`` are recorded per test. Times come from the
sender monotonic clock the runner drives (microseconds), so a run is
deterministic and the numbers describe the simulated timeline, not wall time.

Every result carries a ``target`` label taken only from the target's own
STATUS self-report (the stand-in reports ``target=dev-stand-in``); there is no
option to label a run as something other than the target that answered.

Usage:
    python host/tests/fault_runner.py --dry-list
    python host/tests/fault_runner.py                 # local dev stand-in
    python -m host.tests.fault_runner                 # same, as a module
    python -m host.tests.fault_runner --target 192.168.1.20:47910
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    # Allow ``python host/tests/fault_runner.py`` as well as ``-m``.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from host import ngproto
from host.bridge.qnx_bridge import QnxBridge
from host.dev.fake_target import FakeTarget
from host.tests.remote_target import RemoteTarget
from host.ngproto import (
    DEV_BANNER,
    E_CRC,
    E_SHORT,
    E_VERSION,
    MODE_MISSION,
    Proposal,
    ST_DEGRADED,
    ST_FAILSAFE,
    ST_LOCKOUT,
    ST_NORMAL,
    Telemetry,
)

RESULTS_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "results"

# Recovery design (qnx/common/ng_config.h NG_RECOVERY_HOLD_NS) in microseconds.
RECOVERY_HOLD_US = 1_000_000
STEP_US = 100_000
STEP_US_REMOTE = 20_000
FAULT_ID_EST_STARTUP_HANG = 12
FAULT_ID_RM_STALL = 13

STATE_NORMAL = ngproto.state_name(ST_NORMAL)
STATE_DEGRADED = ngproto.state_name(ST_DEGRADED)
STATE_FAILSAFE = ngproto.state_name(ST_FAILSAFE)
STATE_LOCKOUT = ngproto.state_name(ST_LOCKOUT)

ACTION_VALUES = {name: value for value, name in ngproto.ACTION_NAMES.items()}
REASON_VALUES = {name: value for value, name in ngproto.REASON_NAMES.items()}


@dataclass(frozen=True)
class Fault:
    id: str
    name: str
    injection: str
    expected_state: str
    expected_action: str
    expected_reason: str
    timeout_s: float = 2.0
    reason_source: str = "decision"  # decision | transition | counter
    recovery: str = "unchanged"  # unchanged | degraded | failsafe | operator


FAULTS = (
    # In DEGRADED the gate either passes a command already within the degraded
    # limits (the dev stand-in sends 1 m/s) or clamps it to them (the QNX
    # estimator flies at 3 m/s, above the 2 m/s degraded limit). Both mean
    # the degraded limits are applied; HOLD would be wrong.
    Fault("F01", "gps_degradation", "gps_quality drops to 40",
          "DEGRADED", "PASS|CLAMP", "GPS",
          reason_source="transition", recovery="degraded"),
    Fault("F02", "telemetry_timeout", "host stops telemetry for 600 ms",
          "FAILSAFE", "HOLD", "TELEM_STALE",
          reason_source="transition", recovery="failsafe"),
    Fault("F03", "estimator_heartbeat_timeout",
          "worker heartbeat stops for 300 ms",
          "FAILSAFE", "HOLD", "HB_STALE",
          reason_source="transition", recovery="failsafe"),
    Fault("F04", "estimator_crash", "worker reported dead",
          "FAILSAFE", "HOLD", "WORKER_CRASH",
          reason_source="transition", recovery="failsafe"),
    Fault("F05", "nan_command", "NaN vz in a proposal",
          "NORMAL", "HOLD", "NONFINITE"),
    Fault("F06", "infinity_command", "+Inf vx in a proposal",
          "NORMAL", "HOLD", "NONFINITE"),
    Fault("F07", "extreme_velocity", "50 m/s horizontal proposal",
          "NORMAL", "CLAMP", "SPEED"),
    Fault("F08", "duplicate_telemetry", "same telemetry seq twice",
          "NORMAL", "REJECT", "DUPLICATE", reason_source="counter"),
    Fault("F09", "out_of_order_telemetry", "telemetry n+2 then n+1",
          "NORMAL", "REJECT", "OLD", reason_source="counter"),
    Fault("F10", "stale_telemetry",
          "newer seq, sender t_us 600 ms older",
          "NORMAL", "REJECT", "STALE", reason_source="counter"),
    Fault("F11", "udp_link_interruption", "host sends nothing for 1000 ms",
          "FAILSAFE", "HOLD", "TELEM_STALE",
          reason_source="transition", recovery="failsafe"),
    Fault("F12", "repeated_worker_crashes", "3 crashes inside the window",
          "RECOVERY_LOCKOUT", "HOLD", "LOCKOUT",
          timeout_s=4.0, reason_source="transition", recovery="operator"),
    Fault("F13", "recovery_lockout", "3000 ms healthy while locked out",
          "RECOVERY_LOCKOUT", "HOLD", "LOCKOUT",
          timeout_s=6.0, reason_source="transition", recovery="operator"),
    Fault("F14", "worker_restart", "one crash, worker alive again",
          "FAILSAFE", "HOLD", "WORKER_CRASH",
          timeout_s=4.0, reason_source="transition", recovery="failsafe"),
    Fault("F15", "invalid_protocol_version", "frame version set to 2",
          "ANY", "REJECT", "NG_E_VERSION", reason_source="counter"),
    Fault("F16", "bad_crc", "one CRC byte flipped",
          "ANY", "REJECT", "NG_E_CRC", reason_source="counter"),
    Fault("F17", "truncated_datagram", "10-byte datagram",
          "ANY", "REJECT", "NG_E_SHORT", reason_source="counter"),
    Fault("F18", "duplicate_proposal", "same proposal seq twice",
          "NORMAL", "REJECT", "DUPLICATE", reason_source="counter"),
    Fault("F19", "safety_rm_restart", "supervisor SIGKILLs safety_rm",
          "NORMAL", "PASS|CLAMP", "NONE",
          timeout_s=6.0, reason_source="restart", recovery="restart"),
    Fault("F20", "worker_hang_restart",
          "hung worker fails heartbeat; supervisor kills and respawns",
          "FAILSAFE", "HOLD", "HB_STALE",
          timeout_s=6.0, reason_source="transition", recovery="failsafe"),
    Fault("F21", "safety_rm_stall",
          "safety_rm SIGSTOPped; supervisor stall check kills and respawns",
          "NORMAL", "PASS|CLAMP", "NONE",
          timeout_s=6.0, reason_source="restart", recovery="restart"),
    Fault("F22", "geofence_breach",
          "telemetry 60 m north of home for 2 s",
          "FAILSAFE", "HOLD", "GEOFENCE",
          reason_source="transition", recovery="failsafe"),
)


def format_dry_list():
    lines = []
    for fault in FAULTS:
        lines.append(
            f"{fault.id}  injection={fault.injection:<36} "
            f"expect={fault.expected_state}/{fault.expected_action}/"
            f"{fault.expected_reason}  recovery={fault.recovery:<9} "
            f"timeout={fault.timeout_s:.1f}s"
        )
    return "\n".join(lines)


def read_target_label(bridge):
    """The target label, from the target's own STATUS self-report only."""
    status = bridge.latest_status
    if status is None:
        status = bridge.wait_status(lambda s: True, timeout=1.0)
    return ngproto.read_target_label(status) or "unknown-target"


class FaultRunner:
    def __init__(self, bridge, target=None):
        self.bridge = bridge
        self.target = target
        self.is_remote = bool(getattr(target, "is_remote", False))
        self.t_us = bridge.t_us
        self._t_origin = self.t_us
        self._mono_origin = time.monotonic_ns()
        self._d_index = 0
        self._t_index = 0
        self._state_before = None
        self._transitions_before = 0
        self._fault_entry_us = None
        if self.is_remote and self.target is not None:
            self.target.keepalive = self._keepalive

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def tick(self, step_us=None):
        if self.is_remote:
            if step_us is None:
                step_us = STEP_US_REMOTE
            time.sleep(step_us / 1_000_000.0)
            real_us = (
                self._t_origin
                + (time.monotonic_ns() - self._mono_origin) // 1000
            )
            self.t_us = max(self.t_us + 1, real_us)
            self.target.refresh()
            return self.t_us
        if step_us is None:
            step_us = STEP_US
        self.t_us += step_us
        return self.t_us

    def _advance(self, us):
        if self.is_remote:
            time.sleep(us / 1_000_000.0)
            real_us = (
                self._t_origin
                + (time.monotonic_ns() - self._mono_origin) // 1000
            )
            self.t_us = max(self.t_us + 1, real_us)
            self.target.refresh()
            return self.t_us
        self.t_us += us
        return self.t_us

    def _keepalive(self):
        """Send one healthy telemetry frame (no proposal) to keep remote link fresh."""
        real_us = (
            self._t_origin
            + (time.monotonic_ns() - self._mono_origin) // 1000
        )
        self.t_us = max(self.t_us + 1, real_us)
        self.bridge.send_telemetry(self.healthy_telemetry(), t_us=self.t_us)
        self.target.refresh()

    @staticmethod
    def healthy_telemetry(**overrides):
        values = dict(alt_m=10.0, gps_quality=95, nav_confidence=95,
                      estimator_health=0, flight_mode=MODE_MISSION)
        values.update(overrides)
        return Telemetry(**values)

    def healthy_step(self, step_us=None):
        """Send one healthy telemetry + proposal pair and wait for replies."""
        if self.is_remote:
            if step_us is None:
                step_us = STEP_US_REMOTE
            t = self.tick(step_us)
            want = len(self.bridge.decisions) + 1
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            self.bridge.wait_decisions(want, timeout=0.1)
            self.target.refresh()
            return t
        if step_us is None:
            step_us = STEP_US
        t = self.tick(step_us)
        want = len(self.bridge.decisions) + 2
        self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        self.bridge.wait_decisions(want, timeout=0.6)
        return t

    def warmup(self, ticks=30):
        if self.is_remote:
            start = len(self.bridge.decisions)
            for _ in range(ticks):
                self.healthy_step()
            deadline = time.monotonic() + 3.0
            while (
                self.target.state != ST_NORMAL
                and time.monotonic() < deadline
            ):
                self.healthy_step()
            self.bridge.wait_decision(
                lambda d: d.state == ST_NORMAL, timeout=1.0, start=start
            )
            return
        start = len(self.bridge.decisions)
        for _ in range(ticks):
            t = self.tick()
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        self.bridge.wait_decisions(start + 2 * ticks, timeout=2.0)
        # Keep feeding healthy ticks until NORMAL: on a slow machine the
        # recovery hold may not have completed after the first batch.
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if self.bridge.wait_decision(
                lambda d: d.state == ST_NORMAL, timeout=0.2, start=start
            ) is not None:
                return
            t = self.tick()
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)

    def ensure_normal(self, max_wait_s=6.0):
        """In remote mode, reset from LOCKOUT / non-zero restarts and wait for NORMAL."""
        if not self.is_remote:
            return
        self.target.refresh()
        if self.target.state == ST_LOCKOUT:
            self._remote_operator_reset()
        elif self.target.restarts_in_window > 0:
            self.bridge.send_fault("operator_reset")
            self.target.wait_until(
                lambda: self.target.restarts_in_window == 0,
                timeout=1.5,
            )
        deadline = time.monotonic() + float(max_wait_s)
        while (
            self.target.state != ST_NORMAL
            and time.monotonic() < deadline
        ):
            self.healthy_step()

    def _sync(self):
        self._d_index = len(self.bridge.decisions)
        if self.is_remote:
            self.target.refresh()
        self._t_index = (len(self.target.transitions)
                         if self.target is not None else 0)

    def _drain(self):
        decisions = list(self.bridge.decisions[self._d_index:])
        self._d_index = len(self.bridge.decisions)
        if self.target is None:
            return decisions, []
        if self.is_remote:
            self.target.refresh()
        transitions = list(self.target.transitions[self._t_index:])
        self._t_index = len(self.target.transitions)
        return decisions, transitions

    def _wait(self, predicate, timeout_s, keep_telem=True):
        deadline = time.monotonic() + float(timeout_s)
        last_keepalive = time.monotonic()
        while True:
            hit = predicate(*self._drain())
            if hit is not None:
                return hit
            now = time.monotonic()
            if now >= deadline:
                return None
            if keep_telem and self.is_remote:
                if (now - last_keepalive) >= 0.02:
                    self._keepalive()
                    last_keepalive = time.monotonic()
                else:
                    time.sleep(0.005)
            else:
                time.sleep(0.005)

    def _count(self, key):
        return self.target.stats[key] if self.target is not None else 0

    @staticmethod
    def _inconclusive(detail):
        return {"inconclusive": True, "detail": detail}

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------

    def _detect_transition(self, fault, keep_telem=True):
        want_state = ngproto.STATE_VALUES[fault.expected_state]
        want_reason = None
        if fault.reason_source == "transition":
            want_reason = REASON_VALUES[fault.expected_reason]
        d_start = self._d_index

        def predicate(decisions, transitions):
            transition = None
            for candidate in transitions:
                if candidate.to_state == want_state and (
                    want_reason is None or candidate.reason == want_reason
                ):
                    transition = candidate
                    break
            if transition is None and want_reason is not None \
                    and self.target is not None:
                return None
            decision = None
            for candidate in decisions:
                if candidate.state == want_state:
                    decision = candidate
                    break
            if transition is None and decision is None:
                return None
            return {"transition": transition, "decision": decision}

        timeout_s = max(fault.timeout_s, 4.0) if self.is_remote else fault.timeout_s
        hit = self._wait(predicate, timeout_s, keep_telem=keep_telem)
        if hit is not None:
            hit["detect_mono_ns"] = time.monotonic_ns()
        if hit is not None and hit["decision"] is None:
            # The decision for the transition frame may be in flight (or
            # arrived in an earlier _wait batch before the transition frame).
            deadline = time.monotonic() + 0.5
            last_keepalive = time.monotonic()
            while time.monotonic() < deadline:
                for decision in reversed(self.bridge.decisions[d_start:]):
                    if decision.state == want_state:
                        hit["decision"] = decision
                        break
                if hit["decision"] is not None:
                    break
                if keep_telem and self.is_remote and (time.monotonic() - last_keepalive) >= 0.02:
                    self._keepalive()
                    last_keepalive = time.monotonic()
                else:
                    time.sleep(0.005)
        return hit

    def _detect_decision(self, fault):
        want_actions = (
            None if fault.expected_action == "ANY"
            else {ACTION_VALUES[a] for a in fault.expected_action.split("|")}
        )
        want_reason = REASON_VALUES[fault.expected_reason]

        def predicate(decisions, _transitions):
            for decision in decisions:
                if ((want_actions is None or decision.action in want_actions)
                        and decision.reason == want_reason):
                    return {"transition": None, "decision": decision}
            return None

        timeout_s = max(fault.timeout_s, 4.0) if self.is_remote else fault.timeout_s
        hit = self._wait(predicate, timeout_s)
        if hit is not None:
            hit["detect_mono_ns"] = time.monotonic_ns()
        return hit

    def _observe_transition(self, fault, hit, inject_us, inject_mono_ns=None):
        self._fault_entry_us = None
        detect_us = self.t_us
        if hit is not None:
            detect_us = hit.get("detect_us", detect_us)
        if hit is None:
            return {
                "detected": False,
                "inject_us": inject_us,
                "detect_us": detect_us,
                "inject_mono_ns": inject_mono_ns,
                "detect_mono_ns": time.monotonic_ns(),
                "observed": {
                    "state": None, "action": None, "reason": None,
                    "detail": (f"no {fault.expected_state}/"
                               f"{fault.expected_reason} within "
                               f"{fault.timeout_s:.1f} s"),
                },
            }

        detect_mono_ns = hit.get("detect_mono_ns") or time.monotonic_ns()
        transition = hit["transition"]
        decision = hit["decision"]
        if transition is not None:
            if transition.t_ns is not None:
                self._fault_entry_us = transition.t_ns // 1000
            state = ngproto.state_name(transition.to_state)
        else:
            state = ngproto.state_name(decision.state)
        action = ngproto.action_name(decision.action) if decision else None

        reason_unobservable = False
        if fault.reason_source == "transition":
            if transition is not None:
                reason = ngproto.reason_name(transition.reason)
            elif self.target is None:
                # The wire protocol carries the gate reason only; the
                # transition reason is internal to the target.
                reason = None
                reason_unobservable = True
            else:
                reason = None
        elif decision is not None:
            reason = ngproto.reason_name(decision.reason)
        else:
            reason = None

        detail = []
        if transition is not None:
            detail.append(
                f"transition={ngproto.state_name(transition.from_state)}"
                f"->{state}/{ngproto.reason_name(transition.reason)}"
            )
        if decision is not None:
            detail.append(
                f"decision={state}/{action}/"
                f"{ngproto.reason_name(decision.reason)}"
            )
        return {
            "detected": True,
            "inject_us": inject_us,
            "detect_us": detect_us,
            "inject_mono_ns": inject_mono_ns,
            "detect_mono_ns": detect_mono_ns,
            "reason_unobservable": reason_unobservable,
            "observed": {
                "state": state, "action": action, "reason": reason,
                "detail": " ".join(detail),
            },
        }

    def _observe_decision(self, fault, hit, inject_us, inject_mono_ns=None):
        detect_us = self.t_us
        if hit is None:
            return {
                "detected": False,
                "inject_us": inject_us,
                "detect_us": detect_us,
                "inject_mono_ns": inject_mono_ns,
                "detect_mono_ns": time.monotonic_ns(),
                "observed": {
                    "state": None, "action": None, "reason": None,
                    "detail": (f"no {fault.expected_action}/"
                               f"{fault.expected_reason} within "
                               f"{fault.timeout_s:.1f} s"),
                },
            }
        detect_mono_ns = hit.get("detect_mono_ns") or time.monotonic_ns()
        decision = hit["decision"]
        state = ngproto.state_name(decision.state)
        action = ngproto.action_name(decision.action)
        reason = ngproto.reason_name(decision.reason)
        return {
            "detected": True,
            "inject_us": inject_us,
            "detect_us": detect_us,
            "inject_mono_ns": inject_mono_ns,
            "detect_mono_ns": detect_mono_ns,
            "observed": {
                "state": state, "action": action, "reason": reason,
                "detail": f"decision={state}/{action}/{reason}",
            },
        }

    # ------------------------------------------------------------------
    # Counter checks (frame/sequence rejects)
    # ------------------------------------------------------------------

    def _counter_check(self, key, before, timeout, expected_detail=None):
        if self.target is None:
            return {"inconclusive": True,
                    "detail": "needs the in-process dev stand-in counters"}
        self.target.wait_until(
            lambda: self.target.stats[key] > before, timeout=timeout
        )
        after = self.target.stats[key]
        ok = after > before
        if expected_detail is not None:
            ok = ok and self.target.last_reject == expected_detail
        return {
            "counter_ok": ok,
            "detail": f"{key} {before} -> {after}",
        }

    def _counter_result(self, fault, key, before, expected_detail=None,
                        inject_us=None):
        check = self._counter_check(
            key, before, fault.timeout_s, expected_detail
        )
        detect_us = self.t_us
        if check.get("inconclusive"):
            return self._inconclusive(check["detail"])
        ok = bool(check["counter_ok"])
        detail = check["detail"]
        if expected_detail is not None and self.target is not None:
            detail += (
                f" last_reject="
                f"{ngproto.ERROR_NAMES.get(self.target.last_reject, '?')}"
            )
        return {
            "detected": ok,
            "inject_us": self.t_us if inject_us is None else inject_us,
            "detect_us": detect_us,
            "observed": {
                "state": "REJECTED" if ok else "NOT_REJECTED",
                "action": fault.expected_action,
                "reason": fault.expected_reason if ok else None,
                "detail": detail,
            },
        }

    # ------------------------------------------------------------------
    # F01-F18
    # ------------------------------------------------------------------

    def _run_f01(self, fault):
        t = self.tick()
        inject_mono_ns = time.monotonic_ns()
        self.bridge.send_telemetry(
            self.healthy_telemetry(gps_quality=40), t_us=t
        )
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        return self._observe_transition(
            fault, self._detect_transition(fault), t,
            inject_mono_ns=inject_mono_ns,
        )

    def _run_f02(self, fault):
        inject_us = self.t_us
        inject_mono_ns = time.monotonic_ns()
        self._advance(600_000)
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)
        return self._observe_transition(
            fault, self._detect_transition(fault, keep_telem=False), inject_us,
            inject_mono_ns=inject_mono_ns,
        )

    def _run_f03(self, fault):
        inject_us = self.t_us
        if self.is_remote:
            inject_mono_ns = time.monotonic_ns()
            self.bridge.send_fault("estimator_freeze", t_us=inject_us)
            return self._observe_transition(
                fault,
                self._detect_transition(fault, keep_telem=True),
                inject_us,
                inject_mono_ns=inject_mono_ns,
            )
        inject_mono_ns = time.monotonic_ns()
        self._advance(300_000)
        self.bridge.send_telemetry(self.healthy_telemetry(), t_us=self.t_us)
        return self._observe_transition(
            fault, self._detect_transition(fault), inject_us,
            inject_mono_ns=inject_mono_ns,
        )

    def _run_f04(self, fault):
        if self.target is None:
            return self._inconclusive(
                "needs the in-process dev stand-in worker controls"
            )
        t = self.tick()
        inject_mono_ns = time.monotonic_ns()
        self.target.set_worker_alive(False)
        try:
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            hit = self._detect_transition(fault, keep_telem=self.is_remote)
        finally:
            self.target.set_worker_alive(True)
        return self._observe_transition(
            fault, hit, t, inject_mono_ns=inject_mono_ns
        )

    def _run_estimator_fault(self, fault, remote_fault_name, dev_inject):
        t = self.tick()
        if self.is_remote:
            inject_mono_ns = time.monotonic_ns()
            self.bridge.send_fault(remote_fault_name, t_us=t)
            observed = self._observe_decision(
                fault, self._detect_decision(fault), t,
                inject_mono_ns=inject_mono_ns,
            )
            observed["observed"]["detail"] += " source=qnx-estimator"
            return observed
        inject_mono_ns = time.monotonic_ns()
        dev_inject(t)
        return self._observe_decision(
            fault, self._detect_decision(fault), t,
            inject_mono_ns=inject_mono_ns,
        )

    def _run_f05(self, fault):
        return self._run_estimator_fault(
            fault, "estimator_nan",
            lambda t: self.bridge.inject_nonfinite(t_us=t),
        )

    def _run_f06(self, fault):
        return self._run_estimator_fault(
            fault, "estimator_inf",
            lambda t: self.bridge.inject_inf(t_us=t),
        )

    def _run_f07(self, fault):
        return self._run_estimator_fault(
            fault, "estimator_extreme",
            lambda t: self.bridge.send_proposal(Proposal(vx=50.0), t_us=t),
        )

    def _run_f08(self, fault):
        before = self._count("duplicate_rejected")
        base = self.bridge.telemetry_seq
        t = self.tick()
        frame = self.bridge.send_telemetry(
            self.healthy_telemetry(), t_us=t, seq=base
        )
        self.bridge.send_frame(frame)
        return self._counter_result(
            fault, "duplicate_rejected", before, inject_us=t
        )

    def _run_f09(self, fault):
        before = self._count("old_rejected")
        base = self.bridge.telemetry_seq
        t = self.tick()
        telemetry = self.healthy_telemetry()
        self.bridge.send_telemetry(telemetry, t_us=t, seq=base + 2)
        self.bridge.send_telemetry(telemetry, t_us=t, seq=base + 1)
        return self._counter_result(fault, "old_rejected", before, inject_us=t)

    def _run_f10(self, fault):
        if self.target is not None and self.target.last_telem_us is not None:
            stale_us = self.target.last_telem_us - 600_000
        else:
            stale_us = self.t_us - 600_000
        before = self._count("stale_rejected")
        seq = self.bridge.telemetry_seq
        self.bridge.send_telemetry(
            self.healthy_telemetry(), t_us=stale_us, seq=seq
        )
        return self._counter_result(
            fault, "stale_rejected", before, inject_us=self.t_us
        )

    def _run_f11(self, fault):
        inject_us = self.t_us
        inject_mono_ns = time.monotonic_ns()
        self._advance(1_000_000)
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)
        return self._observe_transition(
            fault, self._detect_transition(fault, keep_telem=False), inject_us,
            inject_mono_ns=inject_mono_ns,
        )

    def _run_f12(self, fault):
        if self.target is None:
            return self._inconclusive(
                "needs the in-process dev stand-in restart controls"
            )
        if self.is_remote:
            t = self.t_us
            inject_mono_ns = time.monotonic_ns()
            self.target.set_restarts(3, step_fn=self.healthy_step)
            return self._observe_transition(
                fault, self._detect_transition(fault, keep_telem=True), t,
                inject_mono_ns=inject_mono_ns,
            )
        self.target.set_restarts(3)
        t = self.tick()
        inject_mono_ns = time.monotonic_ns()
        self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
        return self._observe_transition(
            fault, self._detect_transition(fault), t,
            inject_mono_ns=inject_mono_ns,
        )

    def _run_f13(self, fault):
        if self.target is None:
            return self._inconclusive(
                "needs the in-process dev stand-in restart controls"
            )
        if self.is_remote:
            t = self.t_us
            inject_mono_ns = time.monotonic_ns()
            self.target.set_restarts(3, step_fn=self.healthy_step)
            hit = self._detect_transition(fault, keep_telem=True)
        else:
            self.target.set_restarts(3)
            t = self.tick()
            inject_mono_ns = time.monotonic_ns()
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            hit = self._detect_transition(fault)
        observed = self._observe_transition(
            fault, hit, t, inject_mono_ns=inject_mono_ns
        )

        held = True
        if hit is not None:
            hold_start = self.t_us
            while self.t_us - hold_start < 3_000_000:
                self.healthy_step()
                decisions, transitions = self._drain()
                if transitions or any(d.state != ST_LOCKOUT
                                      for d in decisions):
                    held = False
                    break
        observed["lockout_held"] = held
        if hit is not None:
            observed["observed"]["detail"] += (
                f" lockout_held={held} for 3000 ms healthy"
            )
        return observed

    def _run_f14(self, fault):
        if self.target is None:
            return self._inconclusive(
                "needs the in-process dev stand-in worker controls"
            )
        t = self.tick()
        inject_mono_ns = time.monotonic_ns()
        self.target.set_worker_alive(False)
        try:
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            hit = self._detect_transition(fault, keep_telem=self.is_remote)
        finally:
            self.target.set_worker_alive(True)
            # The supervisor restarts the worker once: counter = 1.
            self.target.set_restarts(1)
        if self.is_remote and hit is not None:
            self.target.wait_until(
                lambda: (
                    self.target.restarts_in_window >= 1
                    and self.target.worker_alive == 1
                ),
                timeout=1.5,
            )
        observed = self._observe_transition(
            fault, hit, t, inject_mono_ns=inject_mono_ns
        )
        observed["restart_count"] = self.target.restarts_in_window
        return observed

    def _run_f15(self, fault):
        before = self._count("rejected_frames")
        t = self.tick()
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=t, send=False
        )
        self.bridge.inject_bad_version(frame)
        return self._counter_result(
            fault, "rejected_frames", before,
            expected_detail=E_VERSION, inject_us=t,
        )

    def _run_f16(self, fault):
        before = self._count("rejected_frames")
        t = self.tick()
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=t, send=False
        )
        self.bridge.inject_bad_crc(frame)
        return self._counter_result(
            fault, "rejected_frames", before,
            expected_detail=E_CRC, inject_us=t,
        )

    def _run_f17(self, fault):
        before = self._count("rejected_frames")
        t = self.tick()
        self.bridge.inject_truncated()
        return self._counter_result(
            fault, "rejected_frames", before,
            expected_detail=E_SHORT, inject_us=t,
        )

    def _run_f18(self, fault):
        before = self._count("duplicate_rejected")
        base = self.bridge.proposal_seq
        t = self.tick()
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=t, seq=base
        )
        self.bridge.send_frame(frame)
        return self._counter_result(
            fault, "duplicate_rejected", before, inject_us=t
        )

    @staticmethod
    def _read_loop_seq(status_text):
        if not status_text:
            return None
        raw = ngproto.parse_kv(status_text).get("loop_seq")
        if raw is None:
            return None
        try:
            return int(raw)
        except ValueError:
            return None

    def _run_f19(self, fault):
        before_loop_seq = self._read_loop_seq(self.bridge.latest_status)
        if before_loop_seq is None:
            for _ in range(10):
                self.healthy_step()
                before_loop_seq = self._read_loop_seq(self.bridge.latest_status)
                if before_loop_seq is not None:
                    break

        s_idx = len(self.bridge.statuses)
        d_idx = len(self.bridge.decisions)
        inject_mono = time.monotonic()
        inject_us = self.t_us
        self.bridge.send_fault("safety_rm_crash", t_us=inject_us)

        new_instance_seen = False
        after_loop_seq = None
        restart_latency_ms = None
        clock_source = "host-clock"
        normal_reached = False
        normal_mono = None
        last_normal_decision = None

        deadline = inject_mono + float(fault.timeout_s)
        while time.monotonic() < deadline:
            time.sleep(0.02)
            step = STEP_US_REMOTE if self.is_remote else STEP_US
            t = self.tick(step)
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            if self.is_remote and self.target is not None:
                self.target.refresh()

            new_statuses = self.bridge.statuses[s_idx:]
            s_idx = len(self.bridge.statuses)
            for status_text in new_statuses:
                pairs = ngproto.parse_kv(status_text)
                seq_val = self._read_loop_seq(status_text)
                if (
                    not new_instance_seen
                    and seq_val is not None
                    and before_loop_seq is not None
                    and seq_val < before_loop_seq
                ):
                    new_instance_seen = True
                    after_loop_seq = seq_val
                    restart_mono = time.monotonic()
                    try:
                        t_us_val = int(pairs["t_us"]) if "t_us" in pairs else None
                    except ValueError:
                        t_us_val = None
                    try:
                        fault_t_us = int(pairs["fault_t_us"]) if "fault_t_us" in pairs else 0
                    except ValueError:
                        fault_t_us = 0
                    if (
                        self.is_remote
                        and fault_t_us > 0
                        and t_us_val is not None
                        and t_us_val >= fault_t_us
                    ):
                        restart_latency_ms = (t_us_val - fault_t_us) / 1000.0
                        clock_source = "target-clock"
                    else:
                        restart_latency_ms = (restart_mono - inject_mono) * 1000.0
                        clock_source = "host-clock"
                if new_instance_seen and pairs.get("state") == STATE_NORMAL:
                    if not normal_reached:
                        normal_reached = True
                        normal_mono = time.monotonic()

            new_decisions = self.bridge.decisions[d_idx:]
            d_idx = len(self.bridge.decisions)
            if new_instance_seen:
                for dec in new_decisions:
                    if dec.state == ST_NORMAL:
                        last_normal_decision = dec
                        if not normal_reached:
                            normal_reached = True
                            normal_mono = time.monotonic()

            if new_instance_seen and normal_reached:
                break

        end_mono = normal_mono if normal_mono is not None else time.monotonic()
        time_to_normal_ms = (end_mono - inject_mono) * 1000.0
        detect_ms_val = restart_latency_ms if restart_latency_ms is not None else (
            (time.monotonic() - inject_mono) * 1000.0
        )
        detail = (
            f"loop_seq={before_loop_seq}->{after_loop_seq} "
            f"restart={detect_ms_val:.0f} ms ({clock_source}) "
            f"normal={time_to_normal_ms:.0f} ms"
        )
        action_str = (
            ngproto.action_name(last_normal_decision.action)
            if last_normal_decision is not None
            else ("PASS" if normal_reached else None)
        )
        return {
            "detected": new_instance_seen,
            "inject_us": inject_us,
            "detect_us": inject_us + int(round(detect_ms_val * 1000.0)),
            "restart_latency_ms": restart_latency_ms,
            "time_to_normal_ms": time_to_normal_ms,
            "clock_source": clock_source,
            "before_loop_seq": before_loop_seq,
            "after_loop_seq": after_loop_seq,
            "normal_reached": normal_reached,
            "observed": {
                "state": STATE_NORMAL if normal_reached else None,
                "action": action_str,
                "reason": "NONE" if normal_reached else None,
                "detail": detail,
            },
            "recovery": {
                "required": "new instance -> INIT -> NORMAL within 6 s",
                "ok": bool(new_instance_seen and normal_reached),
                "recovery_ms": time_to_normal_ms,
                "path": ["INIT", "NORMAL"] if normal_reached else [],
                "detail": detail,
            },
        }

    def _run_f20(self, fault):
        if self.target is None:
            return self._inconclusive(
                "needs the in-process dev stand-in or RemoteTarget controls"
            )

        if self.is_remote:
            self.target.refresh()
        before_restarts = self.target.restarts_in_window or 0
        s_idx = len(self.bridge.statuses)

        inject_us = self.t_us
        inject_mono_ns = time.monotonic_ns()
        self.bridge.send_fault("estimator_startup_hang", t_us=inject_us)

        if self.is_remote:
            hit = self._detect_transition(fault, keep_telem=True)
        else:
            hit = None
            steps = 0
            while steps < 20:
                t = self.tick()
                want = len(self.bridge.decisions) + 1
                self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
                self.bridge.wait_decisions(want, timeout=0.5)
                steps += 1
                new_tr = self.target.transitions[self._t_index:]
                new_dec = self.bridge.decisions[self._d_index:]
                tr_hit = next(
                    (
                        tr for tr in new_tr
                        if tr.to_state == ST_FAILSAFE
                        and tr.reason == ngproto.R_HB_STALE
                    ),
                    None,
                )
                dec_hit = next(
                    (d for d in new_dec if d.state == ST_FAILSAFE),
                    None,
                )
                if tr_hit is not None and dec_hit is not None:
                    hit = {
                        "transition": tr_hit,
                        "decision": dec_hit,
                        "detect_mono_ns": time.monotonic_ns(),
                    }
                    self._t_index = len(self.target.transitions)
                    self._d_index = len(self.bridge.decisions)
                    break

        observed = self._observe_transition(
            fault, hit, inject_us, inject_mono_ns=inject_mono_ns
        )

        respawn_ok = False
        first_healthy_ms = None
        first_healthy_clock = "host-clock"
        after_restarts = self.target.restarts_in_window or 0

        respawn_deadline = time.monotonic() + 4.0
        last_keepalive = time.monotonic()
        while time.monotonic() < respawn_deadline:
            if self.is_remote:
                self.target.refresh()
            new_statuses = self.bridge.statuses[s_idx:]
            s_idx = len(self.bridge.statuses)
            for status_text in new_statuses:
                pairs = ngproto.parse_kv(status_text)
                if not pairs or pairs.get("event") == "transition":
                    continue
                try:
                    w_alive = (
                        int(pairs["worker_alive"])
                        if "worker_alive" in pairs else None
                    )
                    restarts_val = (
                        int(pairs["restarts"])
                        if "restarts" in pairs else None
                    )
                    hb_age_val = (
                        int(pairs["hb_age_ms"])
                        if "hb_age_ms" in pairs else None
                    )
                    t_us_val = (
                        int(pairs["t_us"]) if "t_us" in pairs else None
                    )
                    fault_t_us = (
                        int(pairs["fault_t_us"])
                        if "fault_t_us" in pairs else 0
                    )
                    fault_id_val = (
                        int(pairs["fault_id"])
                        if "fault_id" in pairs else 0
                    )
                except ValueError:
                    continue
                if (
                    w_alive == 1
                    and restarts_val is not None
                    and restarts_val >= before_restarts + 1
                    and hb_age_val is not None
                    and hb_age_val <= 250
                ):
                    healthy_mono_ns = time.monotonic_ns()
                    after_restarts = restarts_val
                    respawn_ok = True
                    if self.is_remote:
                        if (
                            fault_id_val == FAULT_ID_EST_STARTUP_HANG
                            and fault_t_us > 0
                            and t_us_val is not None
                            and t_us_val >= fault_t_us
                        ):
                            first_healthy_ms = (t_us_val - fault_t_us) / 1000.0
                            first_healthy_clock = "target-clock"
                        else:
                            first_healthy_ms = (
                                (healthy_mono_ns - inject_mono_ns) / 1_000_000.0
                            )
                            first_healthy_clock = "host-clock"
                    else:
                        first_healthy_ms = (
                            (t_us_val - inject_us) / 1000.0
                            if t_us_val is not None
                            else (self.t_us - inject_us) / 1000.0
                        )
                        first_healthy_clock = "sim-clock"
                    break
            if respawn_ok:
                break

            if self.is_remote:
                now = time.monotonic()
                if (now - last_keepalive) >= 0.02:
                    self._keepalive()
                    last_keepalive = time.monotonic()
                else:
                    time.sleep(0.005)
            else:
                t = self.tick()
                want = len(self.bridge.decisions) + 1
                self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
                self.bridge.wait_decisions(want, timeout=0.5)

        if not respawn_ok:
            after_restarts = self.target.restarts_in_window or 0

        if not self.is_remote:
            self._t_index = len(self.target.transitions)
            self._d_index = len(self.bridge.decisions)

        restart_delta = after_restarts - before_restarts
        observed["_inject_mono_ns"] = inject_mono_ns
        observed["max_total_ms"] = 6000.0
        observed["respawn_ok"] = respawn_ok
        observed["restart_delta"] = restart_delta
        observed["first_healthy_status_ms"] = first_healthy_ms
        observed["first_healthy_clock"] = first_healthy_clock
        fh_str = (
            f"{first_healthy_ms:.1f} ms"
            if first_healthy_ms is not None else "none"
        )
        observed["observed"]["detail"] += (
            f" restarts={before_restarts}->{after_restarts}"
            f" first_healthy_status={fh_str} ({first_healthy_clock})"
        )
        return observed

    def _run_f21(self, fault):
        before_loop_seq = self._read_loop_seq(self.bridge.latest_status)
        if before_loop_seq is None:
            for _ in range(10):
                self.healthy_step()
                before_loop_seq = self._read_loop_seq(self.bridge.latest_status)
                if before_loop_seq is not None:
                    break

        s_idx = len(self.bridge.statuses)
        d_idx = len(self.bridge.decisions)
        inject_mono = time.monotonic()
        inject_us = self.t_us
        self.bridge.send_fault("safety_rm_stall", t_us=inject_us)

        last_status_mono = inject_mono
        max_status_gap_ms = 0.0
        new_instance_seen = False
        after_loop_seq = None
        stall_to_new_ms = None
        clock_source = "host-clock"
        normal_reached = False
        normal_mono = None
        last_normal_decision = None

        deadline = inject_mono + float(fault.timeout_s)
        while time.monotonic() < deadline:
            time.sleep(0.02)
            step = STEP_US_REMOTE if self.is_remote else STEP_US
            t = self.tick(step)
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            if self.is_remote and self.target is not None:
                self.target.refresh()

            now_mono = time.monotonic()
            new_statuses = self.bridge.statuses[s_idx:]
            s_idx = len(self.bridge.statuses)
            if not new_statuses and not new_instance_seen:
                gap_ms = (now_mono - last_status_mono) * 1000.0
                if gap_ms > max_status_gap_ms:
                    max_status_gap_ms = gap_ms

            for status_text in new_statuses:
                pairs = ngproto.parse_kv(status_text)
                seq_val = self._read_loop_seq(status_text)
                if not new_instance_seen:
                    gap_ms = (now_mono - last_status_mono) * 1000.0
                    if gap_ms > max_status_gap_ms:
                        max_status_gap_ms = gap_ms
                    if (
                        seq_val is not None
                        and before_loop_seq is not None
                        and seq_val < before_loop_seq
                    ):
                        new_instance_seen = True
                        after_loop_seq = seq_val
                        restart_mono = now_mono
                        try:
                            t_us_val = int(pairs["t_us"]) if "t_us" in pairs else None
                        except ValueError:
                            t_us_val = None
                        try:
                            fault_t_us = (
                                int(pairs["fault_t_us"]) if "fault_t_us" in pairs else 0
                            )
                        except ValueError:
                            fault_t_us = 0
                        try:
                            fault_id_val = (
                                int(pairs["fault_id"]) if "fault_id" in pairs else 0
                            )
                        except ValueError:
                            fault_id_val = 0
                        if (
                            self.is_remote
                            and fault_id_val == FAULT_ID_RM_STALL
                            and fault_t_us > 0
                            and t_us_val is not None
                            and t_us_val >= fault_t_us
                        ):
                            stall_to_new_ms = (t_us_val - fault_t_us) / 1000.0
                            clock_source = "target-clock"
                        else:
                            stall_to_new_ms = (restart_mono - inject_mono) * 1000.0
                            clock_source = "host-clock"
                    else:
                        last_status_mono = now_mono
                if new_instance_seen and pairs.get("state") == STATE_NORMAL:
                    if not normal_reached:
                        normal_reached = True
                        normal_mono = time.monotonic()

            new_decisions = self.bridge.decisions[d_idx:]
            d_idx = len(self.bridge.decisions)
            if new_instance_seen:
                for dec in new_decisions:
                    if dec.state == ST_NORMAL:
                        last_normal_decision = dec
                        if not normal_reached:
                            normal_reached = True
                            normal_mono = time.monotonic()

            if new_instance_seen and normal_reached:
                break

        status_stopped = max_status_gap_ms >= 200.0
        end_mono = normal_mono if normal_mono is not None else time.monotonic()
        time_to_normal_ms = (end_mono - inject_mono) * 1000.0
        detect_ms_val = (
            stall_to_new_ms
            if stall_to_new_ms is not None
            else (time.monotonic() - inject_mono) * 1000.0
        )
        detail = (
            f"loop_seq={before_loop_seq}->{after_loop_seq} "
            f"status_gap={max_status_gap_ms:.0f} ms "
            f"stall_to_new={detect_ms_val:.0f} ms ({clock_source}) "
            f"normal={time_to_normal_ms:.0f} ms"
        )
        action_str = (
            ngproto.action_name(last_normal_decision.action)
            if last_normal_decision is not None
            else ("PASS" if normal_reached else None)
        )
        ok = bool(new_instance_seen and status_stopped and normal_reached)
        return {
            "detected": bool(new_instance_seen and status_stopped),
            "inject_us": inject_us,
            "detect_us": inject_us + int(round(detect_ms_val * 1000.0)),
            "stall_to_new_instance_ms": stall_to_new_ms,
            "status_gap_ms": max_status_gap_ms,
            "status_stopped": status_stopped,
            "time_to_normal_ms": time_to_normal_ms,
            "clock_source": clock_source,
            "before_loop_seq": before_loop_seq,
            "after_loop_seq": after_loop_seq,
            "normal_reached": normal_reached,
            "observed": {
                "state": STATE_NORMAL if normal_reached else None,
                "action": action_str,
                "reason": "NONE" if normal_reached else None,
                "detail": detail,
            },
            "recovery": {
                "required": "STATUS stops -> new instance -> INIT -> NORMAL within 6 s",
                "ok": ok,
                "recovery_ms": time_to_normal_ms,
                "path": ["INIT", "NORMAL"] if normal_reached else [],
                "detail": detail,
            },
        }

    def _run_f22(self, fault):
        inject_us = self.t_us
        inject_mono_ns = time.monotonic_ns()
        # Send telemetry 60 m north of home for ~2 s, then return to normal path.
        # Detect during injection so latency is measured from the first transition,
        # but keep sending the breach for the full 2 s so recovery starts only after
        # the breach ends.
        end_us = self.t_us + 2_000_000
        want_state = ngproto.STATE_VALUES[fault.expected_state]
        want_reason = REASON_VALUES[fault.expected_reason]
        d_start = self._d_index
        hit = None
        while self.t_us < end_us:
            t = self.tick()
            bad = self.healthy_telemetry()
            bad.pos_n = 60.0
            bad.pos_e = 0.0
            sent_before = len(self.bridge.decisions)
            self.bridge.send_telemetry(bad, t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            if not self.is_remote:
                # Simulated time: wait for this tick's decisions so the burst
                # cannot outrun the target and miss the first transition.
                self.bridge.wait_decisions(sent_before + 2, timeout=0.5)
            decisions, transitions = self._drain()
            if hit is None:
                transition = None
                for candidate in transitions:
                    if (candidate.to_state == want_state
                            and candidate.reason == want_reason):
                        transition = candidate
                        break
                if transition is None and want_reason is not None \
                        and self.target is not None:
                    # Transition reason is authoritative when target exposes it.
                    pass
                else:
                    decision = None
                    for candidate in decisions:
                        if candidate.state == want_state:
                            decision = candidate
                            break
                    if transition is not None or decision is not None:
                        detect_us = self.t_us
                        if transition is not None and transition.t_ns is not None:
                            detect_us = transition.t_ns // 1000
                        hit = {
                            "transition": transition,
                            "decision": decision,
                            "detect_us": detect_us,
                            "detect_mono_ns": time.monotonic_ns(),
                        }
        if hit is None:
            hit = self._detect_transition(fault, keep_telem=False)
        elif hit["decision"] is None:
            # The decision for the transition frame may arrive after the
            # transition record; keep draining briefly (same as _detect_transition).
            deadline = time.monotonic() + 0.5
            last_keepalive = time.monotonic()
            while time.monotonic() < deadline:
                self._drain()
                for decision in reversed(self.bridge.decisions[d_start:]):
                    if decision.state == want_state:
                        hit["decision"] = decision
                        break
                if hit["decision"] is not None:
                    break
                if self.is_remote and (time.monotonic() - last_keepalive) >= 0.02:
                    self._keepalive()
                    last_keepalive = time.monotonic()
                else:
                    time.sleep(0.005)
        return self._observe_transition(
            fault, hit, inject_us, inject_mono_ns=inject_mono_ns
        )

    # ------------------------------------------------------------------
    # Recovery verification
    # ------------------------------------------------------------------

    def _drive_healthy_until(self, want, budget_us, forbid=()):
        start = self.t_us
        seen = []
        while True:
            self.healthy_step()
            decisions, transitions = self._drain()

            # Transitions carry the exact simulated time they happened, so
            # recovery latency does not depend on when the runner drains the
            # decision that preceded them.
            for transition in transitions:
                name = ngproto.state_name(transition.to_state)
                seen.append(name)
                target_t_us = transition.t_ns // 1000
                hit_us = self.t_us if self.is_remote else target_t_us
                if name in forbid:
                    return {"ok": False, "state": name, "t_us": hit_us,
                            "target_t_us": target_t_us,
                            "seen": seen,
                            "detail": f"entered forbidden state {name}"}
                if name in want:
                    return {"ok": True, "state": name, "t_us": hit_us,
                            "target_t_us": target_t_us,
                            "seen": seen, "detail": f"reached {name}"}
            for decision in decisions:
                name = ngproto.state_name(decision.state)
                seen.append(name)
                if self.target is None:
                    # A remote target exposes no transition list: the best
                    # available evidence is the decision stream.
                    if name in forbid:
                        return {"ok": False, "state": name,
                                "t_us": self.t_us, "seen": seen,
                                "detail": f"entered forbidden state {name}"}
                    if name in want:
                        return {"ok": True, "state": name,
                                "t_us": self.t_us, "seen": seen,
                                "detail": f"reached {name}"}
            if self.t_us - start >= budget_us:
                last = seen[-1] if seen else None
                return {"ok": False, "state": last, "t_us": self.t_us,
                        "seen": seen,
                        "detail": f"no {'/'.join(sorted(want))} within "
                                  f"{budget_us // 1000} ms"}

    def _recover_unchanged(self):
        if self.target is None:
            return {
                "required": "no state change", "ok": True,
                "recovery_ms": 0.0,
                "detail": "transitions are not observable remotely; "
                          "no recovery is expected",
            }
        if self.is_remote:
            self.target.refresh()
        changes = self.target.transitions[self._transitions_before:]
        state = ngproto.state_name(self.target.state)
        ok = not changes and self.target.state == self._state_before
        return {
            "required": "no state change", "ok": ok, "recovery_ms": 0.0,
            "detail": f"state={state} transitions={len(changes)}",
        }

    def _recover_degraded_remote(self, result):
        degraded_us = self._fault_entry_us
        if not result["ok"]:
            target_t_us = result.get("target_t_us")
            recovery_ms = (
                (target_t_us - degraded_us) / 1000.0
                if target_t_us is not None and degraded_us is not None
                else 0.0
            )
            return {
                "required": "DEGRADED -> NORMAL",
                "ok": False,
                "recovery_ms": recovery_ms,
                "path": ["NORMAL"],
                "detail": result["detail"],
            }

        normal_us = result.get("target_t_us")
        if degraded_us is None or normal_us is None:
            missing = []
            if degraded_us is None:
                missing.append("DEGRADED entry")
            if normal_us is None:
                missing.append("NORMAL entry")
            return {
                "required": "DEGRADED -> NORMAL",
                "ok": False,
                "recovery_ms": 0.0,
                "path": ["NORMAL"],
                "detail": (
                    f"missing target transition time ({', '.join(missing)})"
                ),
            }

        hold_us = normal_us - degraded_us
        elapsed_ms = hold_us / 1000.0
        ok = hold_us >= RECOVERY_HOLD_US
        detail = f"{result['detail']} after {elapsed_ms:.0f} ms healthy"
        if not ok:
            detail += f" (needs >= {RECOVERY_HOLD_US // 1000} ms)"
        return {
            "required": "DEGRADED -> NORMAL",
            "ok": ok,
            "recovery_ms": elapsed_ms,
            "path": ["NORMAL"],
            "detail": detail,
        }

    def _recover_degraded(self):
        clear_us = self.t_us
        budget_us = 4_000_000 if self.is_remote else 3_000_000
        result = self._drive_healthy_until(
            {STATE_NORMAL}, budget_us, forbid={STATE_FAILSAFE}
        )
        if self.is_remote:
            return self._recover_degraded_remote(result)
        elapsed_ms = (result["t_us"] - clear_us) / 1000.0
        ok = result["ok"] and \
            (result["t_us"] - clear_us) >= RECOVERY_HOLD_US
        detail = result["detail"]
        if result["ok"]:
            detail += f" after {elapsed_ms:.0f} ms healthy"
            if not ok:
                detail += f" (needs >= {RECOVERY_HOLD_US // 1000} ms)"
        return {
            "required": "DEGRADED -> NORMAL", "ok": ok,
            "recovery_ms": elapsed_ms, "path": ["NORMAL"],
            "detail": detail,
        }

    def _recover_failsafe_remote(self):
        fault_entry_us = self._fault_entry_us
        budget_us = 5_000_000
        first = self._drive_healthy_until(
            {STATE_DEGRADED}, budget_us, forbid={STATE_NORMAL}
        )
        if not first["ok"]:
            first_t_us = first.get("target_t_us")
            recovery_ms = (
                (first_t_us - fault_entry_us) / 1000.0
                if first_t_us is not None and fault_entry_us is not None
                else 0.0
            )
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL",
                "ok": False,
                "recovery_ms": recovery_ms,
                "path": [],
                "detail": first["detail"],
            }

        degraded_us = first.get("target_t_us")
        if fault_entry_us is None or degraded_us is None:
            missing = []
            if fault_entry_us is None:
                missing.append("fault-state entry")
            if degraded_us is None:
                missing.append("DEGRADED entry")
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL",
                "ok": False,
                "recovery_ms": 0.0,
                "path": ["DEGRADED"] if degraded_us is not None else [],
                "detail": (
                    f"missing target transition time ({', '.join(missing)})"
                ),
            }

        hold1_us = degraded_us - fault_entry_us
        hold1_ms = hold1_us / 1000.0
        if hold1_us < RECOVERY_HOLD_US:
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL",
                "ok": False,
                "recovery_ms": hold1_ms,
                "path": ["DEGRADED"],
                "detail": (
                    f"DEGRADED after only {hold1_ms:.0f} ms "
                    f"(needs >= {RECOVERY_HOLD_US // 1000} ms)"
                ),
            }

        second = self._drive_healthy_until(
            {STATE_NORMAL}, budget_us, forbid={STATE_FAILSAFE}
        )
        if not second["ok"]:
            second_t_us = second.get("target_t_us")
            recovery_ms = (
                (second_t_us - fault_entry_us) / 1000.0
                if second_t_us is not None
                else hold1_ms
            )
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL",
                "ok": False,
                "recovery_ms": recovery_ms,
                "path": ["DEGRADED"],
                "detail": second["detail"],
            }

        normal_us = second.get("target_t_us")
        if normal_us is None:
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL",
                "ok": False,
                "recovery_ms": hold1_ms,
                "path": ["DEGRADED"],
                "detail": "missing target transition time (NORMAL entry)",
            }

        hold2_us = normal_us - degraded_us
        hold2_ms = hold2_us / 1000.0
        ok = hold1_us >= RECOVERY_HOLD_US and hold2_us >= RECOVERY_HOLD_US
        detail = (
            f"DEGRADED after {hold1_ms:.0f} ms, "
            f"NORMAL after a further {hold2_ms:.0f} ms"
        )
        if not ok:
            detail += (
                f" (needs >= {RECOVERY_HOLD_US // 1000} ms in DEGRADED)"
            )
        return {
            "required": "FAILSAFE -> DEGRADED -> NORMAL",
            "ok": ok,
            "recovery_ms": (normal_us - fault_entry_us) / 1000.0,
            "path": ["DEGRADED", "NORMAL"],
            "detail": detail,
        }

    def _recover_failsafe(self):
        if self.is_remote:
            return self._recover_failsafe_remote()
        clear_us = (
            self._fault_entry_us
            if self._fault_entry_us is not None
            else self.t_us
        )
        budget_us = 4_000_000
        first = self._drive_healthy_until(
            {STATE_DEGRADED}, budget_us, forbid={STATE_NORMAL}
        )
        if not first["ok"]:
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL", "ok": False,
                "recovery_ms": (first["t_us"] - clear_us) / 1000.0,
                "path": [], "detail": first["detail"],
            }
        degraded_us = first["t_us"]
        if degraded_us - clear_us < RECOVERY_HOLD_US:
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL", "ok": False,
                "recovery_ms": (degraded_us - clear_us) / 1000.0,
                "path": ["DEGRADED"],
                "detail": (f"DEGRADED after only "
                           f"{(degraded_us - clear_us) / 1000.0:.0f} ms "
                           f"(needs >= {RECOVERY_HOLD_US // 1000} ms)"),
            }

        second = self._drive_healthy_until(
            {STATE_NORMAL}, budget_us, forbid={STATE_FAILSAFE}
        )
        if not second["ok"]:
            return {
                "required": "FAILSAFE -> DEGRADED -> NORMAL", "ok": False,
                "recovery_ms": (second["t_us"] - clear_us) / 1000.0,
                "path": ["DEGRADED"], "detail": second["detail"],
            }
        normal_us = second["t_us"]
        second_ms = (normal_us - degraded_us) / 1000.0
        ok = second_ms >= (RECOVERY_HOLD_US / 1000.0)
        detail = (
            f"DEGRADED after {(degraded_us - clear_us) / 1000.0:.0f} ms, "
            f"NORMAL after a further {second_ms:.0f} ms"
        )
        if not ok:
            detail += (f" (needs >= {RECOVERY_HOLD_US // 1000} ms in "
                       f"DEGRADED)")
        return {
            "required": "FAILSAFE -> DEGRADED -> NORMAL", "ok": ok,
            "recovery_ms": (normal_us - clear_us) / 1000.0,
            "path": ["DEGRADED", "NORMAL"], "detail": detail,
        }

    @staticmethod
    def _is_operator_reset_transition(transition):
        return (
            transition is not None
            and transition.to_state == ST_FAILSAFE
            and transition.reason == ngproto.R_OPERATOR
        )

    def _wait_quarantine_worker(self, timeout_s=4.0):
        """Wait until STATUS proves the quarantine worker is alive with fresh data."""
        start = time.monotonic()
        saw_stale = False

        def worker_ready():
            nonlocal saw_stale
            hb = self.target.hb_age_ms
            alive = self.target.worker_alive
            if hb is not None and hb >= 150:
                saw_stale = True
            fresh = alive == 1 and hb is not None and hb < 100
            if saw_stale and fresh:
                return True
            if (time.monotonic() - start) >= 1.5 and fresh:
                return True
            return False

        return self.target.wait_until(worker_ready, timeout=timeout_s)

    def _remote_operator_reset(self):
        """Wait for quarantine worker readiness, then send operator_reset (1 retry)."""
        self._wait_quarantine_worker(timeout_s=4.0)
        attempts = 1
        transition = self.target.operator_reset()
        if not self._is_operator_reset_transition(transition):
            self.target.wait_until(lambda: False, timeout=1.0)
            attempts = 2
            transition = self.target.operator_reset()
        return transition, attempts

    def _recover_operator(self):
        if self.target is None:
            return {
                "required": "operator reset -> FAILSAFE", "ok": False,
                "recovery_ms": 0.0,
                "detail": "needs the in-process dev stand-in",
            }
        if self.is_remote:
            transition, attempts = self._remote_operator_reset()
        else:
            # The supervisor restart window has elapsed; without clearing it the
            # very next step would immediately re-enter LOCKOUT.
            self.target.set_restarts(0)
            transition = self.target.operator_reset()
            attempts = None
        reset_ok = self._is_operator_reset_transition(transition)
        attempts_tag = f" (attempts={attempts})" if attempts is not None else ""
        if not reset_ok:
            return {
                "required": "operator reset -> FAILSAFE", "ok": False,
                "recovery_ms": 0.0,
                "detail": f"operator reset did not enter FAILSAFE/OPERATOR"
                          f"{attempts_tag}: {transition!r}",
            }
        self._fault_entry_us = (
            transition.t_ns // 1000
            if getattr(transition, "t_ns", None) is not None
            else (None if self.is_remote else self.t_us)
        )
        inner = self._recover_failsafe()
        return {
            "required": "operator reset -> FAILSAFE -> DEGRADED -> NORMAL",
            "ok": inner["ok"],
            "recovery_ms": inner["recovery_ms"],
            "path": ["FAILSAFE"] + inner.get("path", []),
            "detail": (f"operator reset -> FAILSAFE/OPERATOR{attempts_tag}; "
                       f"{inner['detail']}"),
            "operator_reset": True,
        }

    def _recover(self, fault):
        if fault.recovery == "unchanged":
            return self._recover_unchanged()
        if fault.recovery == "degraded":
            return self._recover_degraded()
        if fault.recovery == "failsafe":
            return self._recover_failsafe()
        if fault.recovery == "operator":
            return self._recover_operator()
        raise ValueError(f"unknown recovery kind: {fault.recovery}")

    # ------------------------------------------------------------------
    # Execution and evaluation
    # ------------------------------------------------------------------

    def execute(self, fault):
        self._sync()
        self._fault_entry_us = None
        self._transitions_before = (
            self.target.transition_count if self.target is not None else 0
        )
        if self.target is not None:
            self._state_before = self.target.state
        else:
            latest = self.bridge.latest_decision
            self._state_before = latest.state if latest is not None else None

        handler = getattr(self, f"_run_{fault.id.lower()}")
        observed = handler(fault)
        if observed.get("inconclusive"):
            return observed

        inject_mono_ns = observed.pop("_inject_mono_ns", None)
        try:
            if "recovery" not in observed:
                observed["recovery"] = self._recover(fault)
        finally:
            if self.target is not None:
                self.target.set_worker_alive(True)
                self.target.set_restarts(0)
        if "max_total_ms" in observed:
            if self.is_remote and inject_mono_ns is not None:
                observed["total_to_normal_ms"] = (
                    (time.monotonic_ns() - inject_mono_ns) / 1_000_000.0
                )
            elif observed.get("inject_us") is not None:
                observed["total_to_normal_ms"] = (
                    (self.t_us - observed["inject_us"]) / 1000.0
                )
        return observed

    def evaluate(self, fault, observed):
        is_counter = fault.reason_source == "counter"
        if observed.get("inconclusive"):
            return {
                "observed": {"state": None, "action": None, "reason": None,
                             "detail": observed.get("detail", "")},
                "outcome": "inconclusive",
                "detect_ms": "n/a (counter)" if is_counter else 0.0,
                "recovery": {"required": fault.recovery, "ok": None,
                             "detail": "not exercised"},
                "recovery_ms": 0.0,
            }

        recovery = observed.get("recovery") or {
            "ok": False, "detail": "no recovery check ran", "recovery_ms": 0.0
        }
        inject_us = observed.get("inject_us")
        detect_us = observed.get("detect_us")
        inject_mono_ns = observed.get("inject_mono_ns")
        detect_mono_ns = observed.get("detect_mono_ns")
        if is_counter:
            detect_ms = "n/a (counter)"
        elif (
            self.is_remote
            and inject_mono_ns is not None
            and detect_mono_ns is not None
        ):
            detect_ms = max(
                0.0, (detect_mono_ns - inject_mono_ns) / 1_000_000.0
            )
        elif inject_us is None or detect_us is None:
            detect_ms = 0.0
        else:
            detect_ms = max(0, detect_us - inject_us) / 1000.0
        recovery_ms = float(recovery.get("recovery_ms") or 0.0)

        info = observed["observed"]
        if is_counter:
            detection_ok = bool(observed.get("detected"))
            outcome_detail = info.get("detail", "")
            assertions_ok = detection_ok
        elif fault.reason_source == "restart":
            detection_ok = bool(observed.get("detected"))
            normal_ok = bool(observed.get("normal_reached"))
            outcome_detail = info.get("detail", "")
            assertions_ok = detection_ok and normal_ok
        else:
            state_ok = (fault.expected_state == "ANY"
                        or info["state"] == fault.expected_state)
            action_ok = (fault.expected_action == "ANY"
                         or info["action"] in fault.expected_action.split("|"))
            reason_ok = info["reason"] == fault.expected_reason
            if info["reason"] is None and observed.get("reason_unobservable"):
                reason_ok = True
            extra_ok = observed.get("lockout_held", True)
            restart_count = observed.get("restart_count")
            if restart_count is not None:
                extra_ok = extra_ok and restart_count == 1
            if "respawn_ok" in observed:
                extra_ok = extra_ok and bool(observed["respawn_ok"])
            if "restart_delta" in observed:
                extra_ok = extra_ok and observed["restart_delta"] == 1
            if "max_total_ms" in observed:
                total_ms = observed.get("total_to_normal_ms")
                extra_ok = extra_ok and (
                    total_ms is not None
                    and total_ms <= observed["max_total_ms"]
                )
            detection_ok = bool(observed.get("detected"))
            outcome_detail = info.get("detail", "")
            outcome_detail += (
                f" state_ok={state_ok} action_ok={action_ok}"
                f" reason_ok={reason_ok} extra_ok={extra_ok}"
            )
            assertions_ok = (
                detection_ok and state_ok and action_ok
                and reason_ok and extra_ok
            )

        ok = assertions_ok and recovery.get("ok", False)
        detail = outcome_detail
        if is_counter:
            detail += f" detect={detect_ms}"
        elif self.is_remote:
            detail += f" detect={detect_ms:.0f} ms (host-observed)"
        else:
            detail += f" detect={detect_ms:.0f} ms"
        if recovery.get("detail"):
            detail += f" recovery={recovery['detail']}"
        eval_out = {
            "observed": {
                "state": info.get("state"),
                "action": info.get("action"),
                "reason": info.get("reason"),
                "detail": detail,
            },
            "outcome": "pass" if ok else "fail",
            "detect_ms": detect_ms,
            "recovery": recovery,
            "recovery_ms": recovery_ms,
        }
        if "first_healthy_status_ms" in observed:
            eval_out["first_healthy_status_ms"] = observed[
                "first_healthy_status_ms"
            ]
        if "stall_to_new_instance_ms" in observed:
            eval_out["stall_to_new_instance_ms"] = observed[
                "stall_to_new_instance_ms"
            ]
        return eval_out


def run_faults(bridge, target=None, faults=None):
    runner = FaultRunner(bridge, target=target)
    selected = FAULTS if faults is None else faults
    label = None
    results = []
    for fault in selected:
        try:
            runner.warmup()
            if label is None:
                label = read_target_label(bridge)
            observed = runner.execute(fault)
            result = runner.evaluate(fault, observed)
        except Exception as exc:  # keep the remaining faults running
            result = {
                "observed": {"state": None, "action": None, "reason": None,
                             "detail": f"error: {exc!r}"},
                "outcome": "fail",
                "detect_ms": 0.0,
                "recovery": {"required": fault.recovery, "ok": False,
                             "detail": "test raised"},
                "recovery_ms": 0.0,
            }
        if runner.is_remote and (
            runner.target.restarts_in_window > 0
            or runner.target.state == ST_LOCKOUT
            or runner.target.state != ST_NORMAL
        ):
            runner.ensure_normal(max_wait_s=6.0)
        entry = {
            "id": fault.id,
            "name": fault.name,
            "injection": fault.injection,
            "expected": {
                "state": fault.expected_state,
                "action": fault.expected_action,
                "reason": fault.expected_reason,
                "timeout_s": fault.timeout_s,
                "recovery": fault.recovery,
            },
            "reason_source": fault.reason_source,
            "observed": result["observed"],
            "detect_ms": result["detect_ms"],
            "recovery": result["recovery"],
            "recovery_ms": result["recovery_ms"],
            "outcome": result["outcome"],
            "target": label or "unknown-target",
        }
        if "first_healthy_status_ms" in result:
            entry["first_healthy_status_ms"] = result[
                "first_healthy_status_ms"
            ]
        if "stall_to_new_instance_ms" in result:
            entry["stall_to_new_instance_ms"] = result[
                "stall_to_new_instance_ms"
            ]
        results.append(entry)
    return results


def write_results(results, label, directory=None, mode="dev"):
    directory = Path(directory) if directory is not None else RESULTS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    path = directory / f"{now.strftime('%Y%m%dT%H%M%S_%fZ')}.json"
    document = {
        "generated": now.isoformat(),
        "target": label,
        "mode": mode,
        "fault_count": len(results),
        "passed": sum(1 for r in results if r["outcome"] == "pass"),
        "results": results,
    }
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="NavGuard F01-F22 fault runner with recovery checks"
    )
    parser.add_argument(
        "--target",
        help="host:port of the safety island (default: local dev stand-in)",
    )
    parser.add_argument(
        "--only",
        help="comma-separated fault IDs to run, e.g. F01,F05",
    )
    parser.add_argument(
        "--dry-list", action="store_true",
        help="print F01-F22 with expected outcomes and exit",
    )
    args = parser.parse_args(argv)

    if args.dry_list:
        print(format_dry_list())
        return 0

    selected_faults = FAULTS
    if args.only:
        wanted = [s.strip().upper() for s in args.only.split(",") if s.strip()]
        known = {f.id for f in FAULTS}
        unknown = [fid for fid in wanted if fid not in known]
        if unknown:
            parser.error(f"unknown fault id(s): {', '.join(unknown)}")
        wanted_set = set(wanted)
        selected_faults = [f for f in FAULTS if f.id in wanted_set]

    target = None
    if args.target in (None, "dev", "dev-stand-in"):
        mode = "dev"
        target = FakeTarget()
        target.start()
        bridge = QnxBridge(
            target_host="127.0.0.1", target_port=47910,
            bind_host="127.0.0.1", listen_port=47911,
        )
        print(f"{DEV_BANNER} fault run (not QNX)", flush=True)
    else:
        mode = "remote"
        host, _, port = args.target.partition(":")
        if not host or not port:
            parser.error("--target must be host:port")
        bridge = QnxBridge(
            target_host=host, target_port=int(port),
            bind_host="0.0.0.0", listen_port=47911,
        )
        target = RemoteTarget(bridge)

    bridge.start()
    try:
        results = run_faults(bridge, target=target, faults=selected_faults)
        label = read_target_label(bridge)
    finally:
        bridge.stop()
        if target is not None:
            target.stop()

    path = write_results(results, label, mode=mode)
    passed = sum(1 for r in results if r["outcome"] == "pass")
    print(f"{label}: {passed}/{len(results)} passed -> {path}")
    for result in results:
        observed = result["observed"]
        det_val = result["detect_ms"]
        det_str = det_val if isinstance(det_val, str) else f"{det_val:.0f}ms"
        print(
            f"{result['id']} {result['outcome']:<12} "
            f"state={observed['state']} action={observed['action']} "
            f"reason={observed['reason']} "
            f"detect={det_str} "
            f"recovery={result['recovery_ms']:.0f}ms "
            f"[{result['recovery']['detail']}] {observed['detail']}"
        )
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
