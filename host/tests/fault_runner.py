"""F01-F15 fault definitions and the host-side fault runner.

The definitions are data: id, injection, expected state/action/reason and a
per-fault timeout. ``run_faults`` drives a ``QnxBridge`` (and, for the local
stand-in, the ``FakeTarget`` object) and returns one result dict per fault.

Every result carries a ``target`` label. Runs against ``host/dev/fake_target.py``
are labelled ``dev-stand-in`` so their output can never be mistaken for QNX
evidence. The CLI writes the JSON document to ``artifacts/results/``.

Usage:
    python -m host.tests.fault_runner --dry-list
    python -m host.tests.fault_runner                 # local dev stand-in
    python -m host.tests.fault_runner --target 192.168.1.20:47910
"""

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from host import ngproto
from host.bridge.qnx_bridge import QnxBridge
from host.dev.fake_target import DEV_BANNER, FakeTarget
from host.ngproto import (
    ACT_CLAMP,
    ACT_HOLD,
    E_CRC,
    E_SHORT,
    E_VERSION,
    MODE_MISSION,
    Proposal,
    R_CONF,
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
    Telemetry,
)

RESULTS_DIR = Path(__file__).resolve().parents[2] / "artifacts" / "results"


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


FAULTS = (
    Fault("F01", "telemetry_stale", "telemetry stops for 600 ms",
          "FAILSAFE", "HOLD", "TELEM_STALE", reason_source="transition"),
    Fault("F02", "heartbeat_stale", "worker heartbeat stops for 300 ms",
          "FAILSAFE", "HOLD", "HB_STALE", reason_source="transition"),
    Fault("F03", "gps_degraded", "gps_quality drops to 40",
          "DEGRADED", "PASS", "GPS", reason_source="transition"),
    Fault("F04", "nav_confidence_low", "nav_confidence drops to 40",
          "DEGRADED", "PASS", "CONF", reason_source="transition"),
    Fault("F05", "nan_proposal", "NaN in proposal vz",
          "NORMAL", "HOLD", "NONFINITE"),
    Fault("F06", "inf_proposal", "+Inf in proposal vx",
          "NORMAL", "HOLD", "NONFINITE"),
    Fault("F07", "extreme_speed", "50 m/s horizontal proposal",
          "NORMAL", "CLAMP", "SPEED"),
    Fault("F08", "duplicate_proposal", "same proposal sequence sent twice",
          "NORMAL", "REJECT", "DUPLICATE", reason_source="counter"),
    Fault("F09", "reordered_proposal", "sequence n+2 sent before n+1",
          "NORMAL", "REJECT", "OLD", reason_source="counter"),
    Fault("F10", "bad_version", "frame version set to 2",
          "ANY", "REJECT", "NG_E_VERSION", reason_source="counter"),
    Fault("F11", "bad_crc", "one CRC byte flipped",
          "ANY", "REJECT", "NG_E_CRC", reason_source="counter"),
    Fault("F12", "truncated_datagram", "10-byte datagram",
          "ANY", "REJECT", "NG_E_SHORT", reason_source="counter"),
    Fault("F13", "estimator_failed", "estimator_health = 2",
          "FAILSAFE", "HOLD", "EST_FAILED", reason_source="transition"),
    Fault("F14", "worker_crash", "worker marked not alive",
          "FAILSAFE", "HOLD", "WORKER_CRASH", reason_source="transition"),
    Fault("F15", "restart_lockout", "3 worker restarts in the window",
          "RECOVERY_LOCKOUT", "HOLD", "LOCKOUT", reason_source="transition"),
)


def format_dry_list():
    lines = []
    for fault in FAULTS:
        lines.append(
            f"{fault.id}  injection={fault.injection:<36} "
            f"expect={fault.expected_state}/{fault.expected_action}/"
            f"{fault.expected_reason}  timeout={fault.timeout_s:.1f}s"
        )
    return "\n".join(lines)


class FaultRunner:
    def __init__(self, bridge, target=None, label="dev-stand-in"):
        self.bridge = bridge
        self.target = target
        self.label = label
        self.t_us = bridge.t_us

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def tick(self, step_us=100_000):
        self.t_us += step_us
        return self.t_us

    @staticmethod
    def healthy_telemetry(**overrides):
        values = dict(alt_m=10.0, gps_quality=95, nav_confidence=95,
                      estimator_health=0, flight_mode=MODE_MISSION)
        values.update(overrides)
        return Telemetry(**values)

    def warmup(self, ticks=30):
        start = len(self.bridge.decisions)
        for _ in range(ticks):
            t = self.tick()
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        self.bridge.wait_decisions(start + 2 * ticks, timeout=2.0)

    def mark(self):
        transitions = self.target.transition_count if self.target else 0
        return {"decisions": len(self.bridge.decisions), "transitions": transitions}

    def wait_transition(self, mark, timeout):
        if self.target is None:
            return None
        self.target.wait_until(
            lambda: self.target.transition_count > mark["transitions"],
            timeout=timeout,
        )
        if self.target.transition_count > mark["transitions"]:
            return self.target.last_transition
        return None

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

    # ------------------------------------------------------------------
    # F01-F15
    # ------------------------------------------------------------------

    def _run_f01(self, fault):
        mark = self.mark()
        self.t_us += 600_000
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.t_us)
        decision = self.bridge.wait_decision(
            lambda d: d.state == ST_FAILSAFE,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision,
                "transition": self.wait_transition(mark, fault.timeout_s)}

    def _run_f02(self, fault):
        mark = self.mark()
        self.t_us += 300_000
        self.bridge.send_telemetry(self.healthy_telemetry(), t_us=self.t_us)
        decision = self.bridge.wait_decision(
            lambda d: d.state == ST_FAILSAFE,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision,
                "transition": self.wait_transition(mark, fault.timeout_s)}

    def _run_f03(self, fault):
        mark = self.mark()
        t = self.tick()
        self.bridge.send_telemetry(
            self.healthy_telemetry(gps_quality=40), t_us=t
        )
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        decision = self.bridge.wait_decision(
            lambda d: d.state == ST_DEGRADED,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision,
                "transition": self.wait_transition(mark, fault.timeout_s)}

    def _run_f04(self, fault):
        mark = self.mark()
        t = self.tick()
        self.bridge.send_telemetry(
            self.healthy_telemetry(nav_confidence=40), t_us=t
        )
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        decision = self.bridge.wait_decision(
            lambda d: d.state == ST_DEGRADED,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision,
                "transition": self.wait_transition(mark, fault.timeout_s)}

    def _run_f05(self, fault):
        mark = self.mark()
        self.bridge.inject_nonfinite(t_us=self.tick())
        decision = self.bridge.wait_decision(
            lambda d: d.action == ACT_HOLD and d.reason == R_NONFINITE,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision}

    def _run_f06(self, fault):
        mark = self.mark()
        self.bridge.inject_inf(t_us=self.tick())
        decision = self.bridge.wait_decision(
            lambda d: d.action == ACT_HOLD and d.reason == R_NONFINITE,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision}

    def _run_f07(self, fault):
        mark = self.mark()
        self.bridge.send_proposal(Proposal(vx=50.0), t_us=self.tick())
        decision = self.bridge.wait_decision(
            lambda d: d.action == ACT_CLAMP and d.reason == R_SPEED,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision}

    def _run_f08(self, fault):
        stats = self.target.stats if self.target else None
        before = stats["duplicate_rejected"] if stats else 0
        base = self.bridge.proposal_seq
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=self.tick(), seq=base
        )
        self.bridge.send_frame(frame)
        return self._counter_check(
            "duplicate_rejected", before, fault.timeout_s
        )

    def _run_f09(self, fault):
        stats = self.target.stats if self.target else None
        before = stats["stale_rejected"] if stats else 0
        base = self.bridge.proposal_seq
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.tick(),
                                  seq=base + 2)
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=self.tick(),
                                  seq=base + 1)
        return self._counter_check("stale_rejected", before, fault.timeout_s)

    def _run_f10(self, fault):
        stats = self.target.stats if self.target else None
        before = stats["rejected_frames"] if stats else 0
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=self.tick(), send=False
        )
        self.bridge.inject_bad_version(frame)
        return self._counter_check(
            "rejected_frames", before, fault.timeout_s, expected_detail=E_VERSION
        )

    def _run_f11(self, fault):
        stats = self.target.stats if self.target else None
        before = stats["rejected_frames"] if stats else 0
        frame = self.bridge.send_proposal(
            Proposal(vx=1.0), t_us=self.tick(), send=False
        )
        self.bridge.inject_bad_crc(frame)
        return self._counter_check(
            "rejected_frames", before, fault.timeout_s, expected_detail=E_CRC
        )

    def _run_f12(self, fault):
        stats = self.target.stats if self.target else None
        before = stats["rejected_frames"] if stats else 0
        self.bridge.inject_truncated()
        return self._counter_check(
            "rejected_frames", before, fault.timeout_s, expected_detail=E_SHORT
        )

    def _run_f13(self, fault):
        mark = self.mark()
        t = self.tick()
        self.bridge.send_telemetry(
            self.healthy_telemetry(estimator_health=2), t_us=t
        )
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        decision = self.bridge.wait_decision(
            lambda d: d.state == ST_FAILSAFE,
            timeout=fault.timeout_s, start=mark["decisions"],
        )
        return {"decision": decision,
                "transition": self.wait_transition(mark, fault.timeout_s)}

    def _run_f14(self, fault):
        if self.target is None:
            return {"inconclusive": True,
                    "detail": "needs the in-process dev stand-in controls"}
        mark = self.mark()
        try:
            self.target.set_worker_alive(False)
            t = self.tick()
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            decision = self.bridge.wait_decision(
                lambda d: d.state == ST_FAILSAFE,
                timeout=fault.timeout_s, start=mark["decisions"],
            )
            transition = self.wait_transition(mark, fault.timeout_s)
        finally:
            self.target.set_worker_alive(True)
        return {"decision": decision, "transition": transition}

    def _run_f15(self, fault):
        if self.target is None:
            return {"inconclusive": True,
                    "detail": "needs the in-process dev stand-in controls"}
        mark = self.mark()
        decision = None
        transition = None
        try:
            self.target.set_restarts(3)
            t = self.tick()
            self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
            decision = self.bridge.wait_decision(
                lambda d: d.state == ST_LOCKOUT,
                timeout=fault.timeout_s, start=mark["decisions"],
            )
            transition = self.wait_transition(mark, fault.timeout_s)
        finally:
            self.target.set_restarts(0)
            self.target.operator_reset()
        return {"decision": decision, "transition": transition}

    # ------------------------------------------------------------------
    # Execution and evaluation
    # ------------------------------------------------------------------

    def execute(self, fault):
        handler = getattr(self, f"_run_{fault.id.lower()}")
        return handler(fault)

    def evaluate(self, fault, observed):
        if observed.get("inconclusive"):
            return {
                "observed": {"state": None, "action": None, "reason": None,
                             "detail": observed.get("detail", "")},
                "outcome": "inconclusive",
            }

        if fault.reason_source == "counter":
            ok = bool(observed.get("counter_ok"))
            return {
                "observed": {
                    "state": "REJECTED" if ok else "NOT_REJECTED",
                    "action": fault.expected_action,
                    "reason": fault.expected_reason if ok else None,
                    "detail": observed.get("detail", ""),
                },
                "outcome": "pass" if ok else "fail",
            }

        decision = observed.get("decision")
        transition = observed.get("transition")

        if decision is not None:
            state = ngproto.state_name(decision.state)
            action = ngproto.action_name(decision.action)
            decision_reason = ngproto.reason_name(decision.reason)
        else:
            state = ngproto.state_name(transition.to_state) if transition else None
            action = None
            decision_reason = None

        if fault.reason_source == "transition":
            reason = ngproto.reason_name(transition.reason) if transition else None
        else:
            reason = decision_reason

        state_ok = fault.expected_state == "ANY" or state == fault.expected_state
        action_ok = fault.expected_action == "ANY" or action == fault.expected_action
        reason_ok = reason == fault.expected_reason

        detail = ""
        if transition is not None and decision is not None:
            detail = (
                f"transition={ngproto.state_name(transition.to_state)}/"
                f"{ngproto.reason_name(transition.reason)} "
                f"decision={state}/{action}/{decision_reason}"
            )

        return {
            "observed": {
                "state": state,
                "action": action,
                "reason": reason,
                "detail": detail,
            },
            "outcome": "pass" if (state_ok and action_ok and reason_ok) else "fail",
        }


def run_faults(bridge, target=None, label="dev-stand-in"):
    runner = FaultRunner(bridge, target=target, label=label)
    results = []
    for fault in FAULTS:
        try:
            runner.warmup()
            observed = runner.execute(fault)
            result = runner.evaluate(fault, observed)
        except Exception as exc:  # keep the remaining faults running
            result = {
                "observed": {"state": None, "action": None, "reason": None,
                             "detail": f"error: {exc!r}"},
                "outcome": "fail",
            }
        results.append({
            "id": fault.id,
            "name": fault.name,
            "injection": fault.injection,
            "expected": {
                "state": fault.expected_state,
                "action": fault.expected_action,
                "reason": fault.expected_reason,
                "timeout_s": fault.timeout_s,
            },
            "reason_source": fault.reason_source,
            "observed": result["observed"],
            "outcome": result["outcome"],
            "target": label,
        })
    return results


def write_results(results, label, directory=None):
    directory = Path(directory) if directory is not None else RESULTS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    path = directory / f"{now.strftime('%Y%m%dT%H%M%S_%fZ')}.json"
    document = {
        "generated": now.isoformat(),
        "target": label,
        "fault_count": len(results),
        "passed": sum(1 for r in results if r["outcome"] == "pass"),
        "results": results,
    }
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="NavGuard F01-F15 fault runner")
    parser.add_argument(
        "--target",
        help="host:port of the safety island (default: local dev stand-in)",
    )
    parser.add_argument(
        "--dry-list", action="store_true",
        help="print F01-F15 with expected outcomes and exit",
    )
    parser.add_argument("--label", default=None,
                        help="override the target label written to the JSON")
    args = parser.parse_args(argv)

    if args.dry_list:
        print(format_dry_list())
        return 0

    target = None
    if args.target in (None, "dev", "dev-stand-in"):
        label = args.label or "dev-stand-in"
        target = FakeTarget()
        target.start()
        bridge = QnxBridge(
            target_host="127.0.0.1", target_port=47910,
            bind_host="127.0.0.1", listen_port=47911,
        )
        print(f"{DEV_BANNER} fault run (not QNX)", flush=True)
    else:
        host, _, port = args.target.partition(":")
        if not host or not port:
            parser.error("--target must be host:port")
        label = args.label or args.target
        bridge = QnxBridge(
            target_host=host, target_port=int(port),
            bind_host="0.0.0.0", listen_port=47911,
        )

    bridge.start()
    try:
        results = run_faults(bridge, target=target, label=label)
    finally:
        bridge.stop()
        if target is not None:
            target.stop()

    path = write_results(results, label)
    passed = sum(1 for r in results if r["outcome"] == "pass")
    print(f"{label}: {passed}/{len(results)} passed -> {path}")
    for result in results:
        observed = result["observed"]
        print(
            f"{result['id']} {result['outcome']:<12} "
            f"state={observed['state']} action={observed['action']} "
            f"reason={observed['reason']} {observed['detail']}"
        )
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
