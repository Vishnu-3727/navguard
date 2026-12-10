"""Closed-loop PX4 SITL <-> Px4Adapter <-> QnxBridge safety island demo.

Usage:
    python3 -m host.sitl.px4_demo --target host:port
        [--out artifacts/target_tests/px4_sitl_run] [--duration-scale 1.0]
"""

import argparse
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
import socket
import sys
import threading
import time

from host import ngproto
from host.bridge.qnx_bridge import QnxBridge
from host.sitl import mavlink_min
from host.sitl.px4_adapter import Px4Adapter

logger = logging.getLogger(__name__)

_MAV_MODE_FLAG_SAFETY_ARMED = 0x80
_PLANNER_PERIOD_S = 0.05  # 20 Hz
_SAMPLE_PERIOD_S = 0.10   # 100 ms


# ---------------------------------------------------------------------------
# Pure recording & phase evaluation helpers (no sockets)
# ---------------------------------------------------------------------------


def parse_status_state(status_text):
    """Extract the ``state=`` token from a bridge STATUS string, or ``None``."""
    if not status_text:
        return None
    pairs = ngproto.parse_kv(status_text)
    state = pairs.get("state")
    if state in ngproto.STATE_VALUES:
        return state
    return None


def extract_state_transitions(statuses, initial_state=None):
    """Parse ``state=`` tokens across ``statuses`` and return transition summary."""
    prev_state = initial_state
    transitions = []
    states_seen = []
    for item in statuses:
        if isinstance(item, tuple):
            t_s, text = item[0], item[1]
        else:
            t_s, text = None, item
        cur_state = parse_status_state(text)
        if cur_state is None:
            continue
        if not states_seen or states_seen[-1] != cur_state:
            states_seen.append(cur_state)
        if prev_state is not None and cur_state != prev_state:
            entry = {"from": prev_state, "to": cur_state}
            if t_s is not None:
                entry["t_s"] = round(float(t_s), 4)
            transitions.append(entry)
        prev_state = cur_state
    return {
        "transitions": transitions,
        "states_seen": states_seen,
        "final_state": prev_state,
    }


def _decision_state_name(dec):
    st = dec.get("state") if isinstance(dec, dict) else dec.state
    if st is None:
        return None
    return st if isinstance(st, str) else ngproto.state_name(int(st))


def _decision_action_name(dec):
    act = dec.get("action") if isinstance(dec, dict) else dec.action
    if act is None:
        return None
    return act if isinstance(act, str) else ngproto.action_name(int(act))


def _decision_reason_name(dec):
    rsn = dec.get("reason") if isinstance(dec, dict) else dec.reason
    if rsn is None:
        return None
    return rsn if isinstance(rsn, str) else ngproto.reason_name(int(rsn))


def _decision_horiz_speed(dec):
    if isinstance(dec, dict):
        vx = float(dec.get("vx", 0.0))
        vy = float(dec.get("vy", 0.0))
    else:
        vx = float(dec.vx)
        vy = float(dec.vy)
    return math.hypot(vx, vy)


def _sample_horiz_speed(sample):
    if "horiz_speed" in sample:
        return float(sample["horiz_speed"])
    return math.hypot(float(sample.get("vx", 0.0)), float(sample.get("vy", 0.0)))


def summarize_decisions(decisions):
    """Count decisions by action name and reason name."""
    action_counts = {}
    reason_counts = {}
    for dec in decisions:
        act_name = _decision_action_name(dec)
        rsn_name = _decision_reason_name(dec)
        action_counts[act_name] = action_counts.get(act_name, 0) + 1
        reason_counts[rsn_name] = reason_counts.get(rsn_name, 0) + 1
    return {"action_counts": action_counts, "reason_counts": reason_counts}


def summarize_decision_metrics(decisions):
    """Return CLAMP+SPEED decision count and max decision horizontal speed."""
    clamp_speed_count = 0
    max_horiz_speed = None
    for dec in decisions:
        act_name = _decision_action_name(dec)
        rsn_name = _decision_reason_name(dec)
        if act_name == "CLAMP" and rsn_name == "SPEED":
            clamp_speed_count += 1
        spd = _decision_horiz_speed(dec)
        if max_horiz_speed is None or spd > max_horiz_speed:
            max_horiz_speed = spd
    return {
        "clamp_speed_count": clamp_speed_count,
        "max_decision_horiz_speed_mps": max_horiz_speed,
    }


def summarize_fault_decisions(decisions, fallback_action="HOLD"):
    """Summarize decision counts and max speed inside FAILSAFE and DEGRADED."""
    failsafe_count = 0
    failsafe_fallback_count = 0
    degraded_count = 0
    max_degraded_horiz_speed = None
    for dec in decisions:
        st_name = _decision_state_name(dec)
        act_name = _decision_action_name(dec)
        if st_name == "FAILSAFE":
            failsafe_count += 1
            if act_name == fallback_action:
                failsafe_fallback_count += 1
        elif st_name == "DEGRADED":
            degraded_count += 1
            spd = _decision_horiz_speed(dec)
            if max_degraded_horiz_speed is None or spd > max_degraded_horiz_speed:
                max_degraded_horiz_speed = spd
    return {
        "failsafe_decision_count": failsafe_count,
        "failsafe_hold_count": failsafe_fallback_count,
        "degraded_decision_count": degraded_count,
        "max_degraded_decision_horiz_speed_mps": max_degraded_horiz_speed,
    }


def compute_state_windows(transitions, end_t_s=None):
    """Compute timed ``(start_t, end_t)`` windows and durations from transitions."""
    windows = {}
    active_state = None
    active_start = None
    for tr in transitions:
        t_val = tr.get("t_s")
        if t_val is None:
            continue
        t_s = float(t_val)
        if active_state is not None and active_start is not None:
            windows.setdefault(active_state, []).append((active_start, t_s))
        active_state = tr.get("to")
        active_start = t_s
    if active_state is not None and active_start is not None:
        end_val = (
            float(end_t_s)
            if end_t_s is not None and float(end_t_s) >= active_start
            else None
        )
        windows.setdefault(active_state, []).append((active_start, end_val))

    durations = {}
    for state, spans in windows.items():
        if spans and all(end_t is not None for _start_t, end_t in spans):
            durations[state] = round(
                sum(end_t - start_t for start_t, end_t in spans), 4
            )
    return windows, durations


def _samples_in_windows(samples, spans):
    if not spans:
        return []
    matched = []
    for smp in samples:
        if "t_s" not in smp or smp["t_s"] is None:
            continue
        t_s = float(smp["t_s"])
        for start_t, end_t in spans:
            if t_s >= start_t and (end_t is None or t_s <= end_t):
                matched.append(smp)
                break
    return matched


def sample_from_local_pos(local_pos, t_s):
    """Build a velocity/altitude sample dict from a ``LOCAL_POSITION_NED`` dict."""
    vx = float(local_pos["vx"])
    vy = float(local_pos["vy"])
    vz = float(local_pos["vz"])
    return {
        "t_s": round(float(t_s), 4),
        "vx": vx,
        "vy": vy,
        "vz": vz,
        "horiz_speed": math.hypot(vx, vy),
        "alt_m": float(-local_pos["z"]),
    }


def compute_sample_metrics(samples):
    """Compute summary speed and altitude bounds from recorded samples."""
    if not samples:
        return {
            "sample_count": 0,
            "max_horiz_speed_mps": None,
            "min_alt_m": None,
            "max_alt_m": None,
            "final_alt_m": None,
        }
    speeds = [_sample_horiz_speed(s) for s in samples]
    alts = [float(s["alt_m"]) for s in samples]
    return {
        "sample_count": len(samples),
        "max_horiz_speed_mps": max(speeds),
        "min_alt_m": min(alts),
        "max_alt_m": max(alts),
        "final_alt_m": alts[-1],
    }


def format_px4_version(autopilot_version):
    """Format an ``AUTOPILOT_VERSION`` payload dict, or ``unknown`` if absent."""
    if not autopilot_version or not isinstance(autopilot_version, dict):
        return "unknown"
    sw = autopilot_version.get("flight_sw_version")
    if sw is None:
        return "unknown"
    sw = int(sw)
    major = (sw >> 24) & 0xFF
    minor = (sw >> 16) & 0xFF
    patch = (sw >> 8) & 0xFF
    fw_type = sw & 0xFF
    return f"{major}.{minor}.{patch}.{fw_type}"


def _ack_accepted(entry):
    if not isinstance(entry, dict):
        return False
    ack = entry["ack"] if "ack" in entry else entry
    if not isinstance(ack, dict):
        return False
    return ack.get("result") == mavlink_min.MAV_RESULT_ACCEPTED


def evaluate_phase_a(record):
    """Evaluate phase a: LOCAL_POSITION_NED received and setpoints streamed."""
    got_pos = bool(record.get("got_local_pos", bool(record.get("samples"))))
    proposals = int(record.get("proposals_sent", 0))
    passed = got_pos and proposals > 0
    return {
        "passed": passed,
        "expectation": "LOCAL_POSITION_NED within 30 s and setpoints streamed",
        "observed": f"got_local_pos={got_pos}, proposals={proposals}",
    }


def evaluate_phase_b(record):
    """Evaluate phase b: ARM (400) and OFFBOARD (176) COMMAND_ACK accepted."""
    arm_acks = record.get("arm_acks", [])
    offboard_acks = record.get("offboard_acks", [])
    arm_ok = any(_ack_accepted(a) for a in arm_acks)
    offboard_ok = any(_ack_accepted(a) for a in offboard_acks)
    passed = arm_ok and offboard_ok
    return {
        "passed": passed,
        "expectation": "ARM (400) and OFFBOARD (176) COMMAND_ACK result=0",
        "observed": (
            f"arm_ok={arm_ok} ({len(arm_acks)} attempts), "
            f"offboard_ok={offboard_ok} ({len(offboard_acks)} attempts)"
        ),
    }


def evaluate_phase_c(record):
    """Evaluate phase c: climb to altitude >= 5.0 m within 20 s."""
    metrics = compute_sample_metrics(record.get("samples", []))
    max_alt = metrics["max_alt_m"]
    passed = max_alt is not None and max_alt >= 5.0
    alt_str = f"{max_alt:.2f} m" if max_alt is not None else "n/a"
    return {
        "passed": passed,
        "expectation": "altitude >= 5.0 m within 20 s",
        "observed": f"max_alt={alt_str}",
    }


def evaluate_phase_d(record, min_leg_speed=2.0, expected_legs=4):
    """Evaluate phase d: 3 m/s square yields PASS and >= 2.0 m/s per leg."""
    counts = record.get("action_counts", {})
    pass_count = int(counts.get("PASS", 0))
    other_count = sum(int(v) for k, v in counts.items() if k != "PASS")
    leg_speeds = record.get("leg_max_speeds_mps") or []
    legs_ok = (
        len(leg_speeds) == expected_legs
        and all(s is not None and float(s) >= min_leg_speed for s in leg_speeds)
    )
    passed = pass_count > 0 and other_count == 0 and legs_ok
    if leg_speeds:
        legs_str = "[" + ", ".join(
            f"{float(s):.2f}" if s is not None else "n/a" for s in leg_speeds
        ) + "] m/s"
    else:
        legs_str = "n/a"
    return {
        "passed": passed,
        "expectation": (
            f"all decisions PASS and PX4 horiz_speed >= {min_leg_speed:.1f} m/s "
            f"in each of {expected_legs} legs"
        ),
        "observed": f"PASS={pass_count}, other={other_count}, leg_max_speeds={legs_str}",
    }


def evaluate_phase_e(record, max_h_limit=10.0, speed_margin=0.5):
    """Evaluate phase e: over-limit yields CLAMP(SPEED), dec <= 10.0, PX4 <= 10.5."""
    clamp_speed_count = record.get("clamp_speed_count")
    max_dec_speed = record.get("max_decision_horiz_speed_mps")
    if (clamp_speed_count is None or max_dec_speed is None) and "decisions" in record:
        dm = summarize_decision_metrics(record["decisions"])
        if clamp_speed_count is None:
            clamp_speed_count = dm["clamp_speed_count"]
        if max_dec_speed is None:
            max_dec_speed = dm["max_decision_horiz_speed_mps"]
    clamp_speed_count = int(clamp_speed_count or 0)

    max_speed = record.get("max_horiz_speed_mps")
    if max_speed is None:
        max_speed = record.get("sample_metrics", {}).get("max_horiz_speed_mps")
    if max_speed is None:
        max_speed = compute_sample_metrics(record.get("samples", []))["max_horiz_speed_mps"]

    dec_speed_ok = max_dec_speed is not None and float(max_dec_speed) <= max_h_limit
    px4_limit = max_h_limit + speed_margin
    px4_speed_ok = max_speed is not None and float(max_speed) <= px4_limit
    passed = clamp_speed_count > 0 and dec_speed_ok and px4_speed_ok
    dec_str = f"{float(max_dec_speed):.2f} m/s" if max_dec_speed is not None else "n/a"
    speed_str = f"{float(max_speed):.2f} m/s" if max_speed is not None else "n/a"
    return {
        "passed": passed,
        "expectation": (
            f"CLAMP with SPEED reason, decision horiz_speed <= {max_h_limit:.1f} m/s, "
            f"PX4 max horiz_speed <= {px4_limit:.1f} m/s"
        ),
        "observed": (
            f"CLAMP(SPEED)={clamp_speed_count}, "
            f"max_dec_horiz_speed={dec_str}, max_horiz_speed={speed_str}"
        ),
    }


def evaluate_phase_f(
    record,
    fallback_action="HOLD",
    min_failsafe_speed_drop=1.0,
    max_degraded_decision_speed=2.0,
):
    """Evaluate phase f: fault -> FAILSAFE(HOLD, drop>=1.0) -> DEGRADED(<=2.0) -> NORMAL."""
    transitions = record.get("state_transitions", [])
    states_seen = record.get("states_seen", [])
    final_state = record.get("final_state")
    left_normal = any(
        tr.get("from") == "NORMAL" and tr.get("to") != "NORMAL" for tr in transitions
    ) or any(s != "NORMAL" for s in states_seen)
    returned_to_normal = left_normal and (
        final_state == "NORMAL"
        if final_state is not None
        else any(tr.get("to") == "NORMAL" for tr in transitions)
    )

    windows, durations = compute_state_windows(
        transitions, end_t_s=record.get("duration_s")
    )
    failsafe_duration_s = record.get("failsafe_duration_s")
    if failsafe_duration_s is None:
        failsafe_duration_s = durations.get("FAILSAFE")
    degraded_duration_s = record.get("degraded_duration_s")
    if degraded_duration_s is None:
        degraded_duration_s = durations.get("DEGRADED")

    failsafe_hold_count = record.get("failsafe_hold_count")
    max_degraded_dec_speed = record.get("max_degraded_decision_horiz_speed_mps")
    if "decisions" in record and (
        failsafe_hold_count is None or max_degraded_dec_speed is None
    ):
        fd = summarize_fault_decisions(
            record["decisions"], fallback_action=fallback_action
        )
        if failsafe_hold_count is None:
            failsafe_hold_count = fd["failsafe_hold_count"]
        if max_degraded_dec_speed is None:
            max_degraded_dec_speed = fd["max_degraded_decision_horiz_speed_mps"]
    failsafe_hold_count = int(failsafe_hold_count or 0)

    samples = record.get("samples", [])
    speed_at_fault = record.get("speed_at_fault_mps")
    if speed_at_fault is None and samples:
        speed_at_fault = _sample_horiz_speed(samples[0])
    elif speed_at_fault is not None:
        speed_at_fault = float(speed_at_fault)

    min_failsafe_speed = record.get("min_failsafe_horiz_speed_mps")
    if min_failsafe_speed is None:
        fs_samples = _samples_in_windows(samples, windows.get("FAILSAFE", []))
        if fs_samples:
            min_failsafe_speed = min(_sample_horiz_speed(s) for s in fs_samples)
    elif min_failsafe_speed is not None:
        min_failsafe_speed = float(min_failsafe_speed)

    failsafe_speed_drop = record.get("failsafe_speed_drop_mps")
    if failsafe_speed_drop is None and speed_at_fault is not None and min_failsafe_speed is not None:
        failsafe_speed_drop = speed_at_fault - min_failsafe_speed
    elif failsafe_speed_drop is not None:
        failsafe_speed_drop = float(failsafe_speed_drop)

    fault_to_drop_0_5_s = record.get("fault_to_speed_drop_0_5_s")
    if fault_to_drop_0_5_s is None and speed_at_fault is not None:
        target_speed = speed_at_fault - 0.5
        for smp in samples:
            t_val = smp.get("t_s")
            if t_val is not None and float(t_val) < 0.0:
                continue
            if _sample_horiz_speed(smp) <= target_speed:
                if t_val is not None:
                    fault_to_drop_0_5_s = round(float(t_val), 4)
                break

    max_degraded_px4_speed = record.get("max_degraded_px4_speed_mps")
    if max_degraded_px4_speed is None:
        deg_samples = _samples_in_windows(samples, windows.get("DEGRADED", []))
        if deg_samples:
            max_degraded_px4_speed = max(_sample_horiz_speed(s) for s in deg_samples)
    elif max_degraded_px4_speed is not None:
        max_degraded_px4_speed = float(max_degraded_px4_speed)

    speed_drop_ok = (
        failsafe_speed_drop is not None
        and failsafe_speed_drop >= min_failsafe_speed_drop
    )
    degraded_dec_ok = (
        max_degraded_dec_speed is not None
        and float(max_degraded_dec_speed) <= max_degraded_decision_speed
    )
    passed = (
        left_normal
        and failsafe_hold_count > 0
        and speed_drop_ok
        and degraded_dec_ok
        and returned_to_normal
    )

    fs_dur_str = f"{float(failsafe_duration_s):.2f} s" if failsafe_duration_s is not None else "n/a"
    deg_dur_str = f"{float(degraded_duration_s):.2f} s" if degraded_duration_s is not None else "n/a"
    fault_spd_str = f"{speed_at_fault:.2f} m/s" if speed_at_fault is not None else "n/a"
    min_fs_str = f"{min_failsafe_speed:.2f} m/s" if min_failsafe_speed is not None else "n/a"
    drop_str = f"{failsafe_speed_drop:.2f} m/s" if failsafe_speed_drop is not None else "n/a"
    t_drop_str = f"{float(fault_to_drop_0_5_s):.3f} s" if fault_to_drop_0_5_s is not None else "n/a"
    max_deg_dec_str = (
        f"{float(max_degraded_dec_speed):.2f} m/s"
        if max_degraded_dec_speed is not None
        else "n/a"
    )
    max_deg_px4_str = (
        f"{max_degraded_px4_speed:.2f} m/s"
        if max_degraded_px4_speed is not None
        else "n/a"
    )
    return {
        "passed": passed,
        "expectation": (
            f"leave NORMAL, {fallback_action} in FAILSAFE with PX4 speed drop >= "
            f"{min_failsafe_speed_drop:.1f} m/s, DEGRADED decision horiz_speed <= "
            f"{max_degraded_decision_speed:.1f} m/s, return to NORMAL"
        ),
        "observed": (
            f"left_normal={left_normal}, returned_to_normal={returned_to_normal}, "
            f"failsafe_{fallback_action}={failsafe_hold_count}, "
            f"failsafe_dur={fs_dur_str}, degraded_dur={deg_dur_str}, "
            f"speed_at_fault={fault_spd_str}, min_failsafe_speed={min_fs_str}, "
            f"drop={drop_str}, t_drop_0.5={t_drop_str}, "
            f"max_degraded_dec_speed={max_deg_dec_str}, "
            f"max_degraded_px4_speed={max_deg_px4_str}"
        ),
        "failsafe_duration_s": failsafe_duration_s,
        "degraded_duration_s": degraded_duration_s,
        "speed_at_fault_mps": speed_at_fault,
        "min_failsafe_horiz_speed_mps": min_failsafe_speed,
        "failsafe_speed_drop_mps": (
            round(failsafe_speed_drop, 4) if failsafe_speed_drop is not None else None
        ),
        "fault_to_speed_drop_0_5_s": fault_to_drop_0_5_s,
        "max_degraded_decision_horiz_speed_mps": max_degraded_dec_speed,
        "max_degraded_px4_speed_mps": max_degraded_px4_speed,
    }


def evaluate_phase_g(record):
    """Evaluate phase g: island recovers to NORMAL within 15 s."""
    final_state = record.get("final_state")
    recovered = bool(record.get("recovered_to_normal", final_state == "NORMAL"))
    passed = recovered and (final_state is None or final_state == "NORMAL")
    op_resets = int(record.get("operator_reset_sent", 0))
    return {
        "passed": passed,
        "expectation": "island state returns to NORMAL within 15 s",
        "observed": f"final_state={final_state}, operator_reset_sent={op_resets}",
    }


def evaluate_phase_h(record, min_prior_alt=3.0, max_land_alt=0.3):
    """Evaluate phase h: alt > 3 m earlier, then alt < 0.3 m and disarmed."""
    metrics = compute_sample_metrics(record.get("samples", []))
    min_alt = metrics["min_alt_m"]
    final_alt = metrics["final_alt_m"]

    prior_max_alt = record.get("max_alt_earlier_m")
    if prior_max_alt is None:
        prior_max_alt = metrics["max_alt_m"]
    was_airborne = prior_max_alt is not None and float(prior_max_alt) > min_prior_alt

    if "landed" in record:
        landed = bool(record["landed"])
    else:
        land_alt = final_alt if final_alt is not None else min_alt
        landed = land_alt is not None and float(land_alt) < max_land_alt

    disarm_acks = record.get("disarm_acks", [])
    disarmed = bool(record.get("disarmed", False)) or any(
        _ack_accepted(a) for a in disarm_acks
    )
    disarm_method = record.get("disarm_method")
    if not disarm_method:
        if record.get("auto_disarmed"):
            disarm_method = "auto_disarm"
        elif any(_ack_accepted(a) for a in disarm_acks):
            disarm_method = "command_disarm"
        elif disarmed:
            disarm_method = "disarmed"
        else:
            disarm_method = "not_disarmed"
    passed = was_airborne and landed and disarmed
    prior_str = f"{float(prior_max_alt):.2f} m" if prior_max_alt is not None else "n/a"
    alt_str = (
        f"{final_alt:.2f} m"
        if final_alt is not None
        else (f"{min_alt:.2f} m" if min_alt is not None else "n/a")
    )
    return {
        "passed": passed,
        "expectation": (
            f"prior max_alt > {min_prior_alt:.1f} m, then alt < {max_land_alt:.1f} m and disarmed"
        ),
        "observed": (
            f"prior_max_alt={prior_str}, final_alt={alt_str}, "
            f"was_airborne={was_airborne}, landed={landed}, "
            f"disarmed={disarmed} ({disarm_method})"
        ),
    }


PHASE_EVALUATORS = {
    "a_wait_px4_stream": evaluate_phase_a,
    "b_arm_offboard": evaluate_phase_b,
    "c_climb": evaluate_phase_c,
    "d_square": evaluate_phase_d,
    "e_over_limit": evaluate_phase_e,
    "f_fault": evaluate_phase_f,
    "g_recovery": evaluate_phase_g,
    "h_land_disarm": evaluate_phase_h,
}


def format_summary_txt(report):
    """Format the human-readable single-line-per-phase summary text."""
    phases = report.get("phases", [])
    passed_count = sum(1 for p in phases if p.get("passed"))
    total_count = len(phases)
    overall = "PASS" if (total_count > 0 and passed_count == total_count) else "FAIL"
    lines = [
        "NavGuard PX4 SITL Closed-Loop Run",
        f"px4_version={report.get('px4_version', 'unknown')}",
        "target=<target>",
        f"duration_scale={report.get('duration_scale', 1.0)}",
    ]
    note = report.get("note")
    if note:
        lines.append(f"note={note}")
    lines.extend([
        f"overall={overall} ({passed_count}/{total_count} phases passed)",
        "",
    ])
    for phase in phases:
        status = "PASS" if phase.get("passed") else "FAIL"
        lines.append(
            f"{phase.get('name', '?')}: "
            f"expect={phase.get('expectation', '')} | "
            f"observed={phase.get('observed', '')} | "
            f"{status}"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Live closed-loop runner
# ---------------------------------------------------------------------------


def _parse_host_port(value):
    if ":" not in value:
        raise argparse.ArgumentTypeError("expected host:port")
    host, port_str = value.rsplit(":", 1)
    return host, int(port_str)


def _resolve_ipv4(host):
    return socket.gethostbyname(host)


class Px4DemoRunner:
    """Orchestrates QnxBridge, Px4Adapter, and a 20 Hz untrusted planner."""

    def __init__(
        self,
        target_host,
        target_port,
        listen_addr,
        px4_addr,
        duration_scale=1.0,
        px4_version="unknown",
        note="",
    ):
        self.duration_scale = float(duration_scale)
        self.px4_version = str(px4_version) if px4_version else "unknown"
        self.note = str(note) if note else ""
        resolved_target = _resolve_ipv4(target_host)
        resolved_listen = (_resolve_ipv4(listen_addr[0]), int(listen_addr[1]))
        resolved_px4 = (_resolve_ipv4(px4_addr[0]), int(px4_addr[1]))

        self.bridge = QnxBridge(
            target_host=resolved_target,
            target_port=int(target_port),
            history_limit=20000,
        )
        self.adapter = Px4Adapter(
            self.bridge,
            listen=resolved_listen,
            px4=resolved_px4,
        )

        self._prop_lock = threading.Lock()
        self._proposal = ngproto.Proposal()
        self._phase_proposals = 0
        self._planner_stop = threading.Event()
        self._planner_thread = None
        self._current_state = None

    def set_proposal(self, vx=0.0, vy=0.0, vz=0.0, yaw_rate=0.0):
        with self._prop_lock:
            self._proposal = ngproto.Proposal(
                vx=float(vx),
                vy=float(vy),
                vz=float(vz),
                yaw_rate=float(yaw_rate),
                roll=0.0,
                pitch=0.0,
            )

    def _planner_loop(self):
        next_t = time.monotonic()
        while not self._planner_stop.is_set():
            with self._prop_lock:
                prop = self._proposal
                self._phase_proposals += 1
            self.bridge.send_proposal(prop)
            next_t += _PLANNER_PERIOD_S
            delay = next_t - time.monotonic()
            if delay > 0.0:
                self._planner_stop.wait(delay)
            else:
                next_t = time.monotonic()

    def start(self):
        self.bridge.start()
        self.adapter.start()
        self._planner_stop.clear()
        self._planner_thread = threading.Thread(
            target=self._planner_loop, name="px4-demo-planner", daemon=True
        )
        self._planner_thread.start()

    def stop(self):
        self._planner_stop.set()
        if self._planner_thread is not None:
            self._planner_thread.join(2.0)
            self._planner_thread = None
        self.adapter.stop()
        self.bridge.stop()

    def _scaled(self, seconds, minimum=0.05):
        return max(float(minimum), float(seconds) * self.duration_scale)

    def _begin_phase(self, name):
        wall_utc = datetime.now(timezone.utc).isoformat()
        start_mono = time.monotonic()
        with self._prop_lock:
            self._phase_proposals = 0
        dec_cursor = len(self.bridge.decisions)
        status_cursor = len(self.bridge.statuses)
        logger.info("[%s] phase=%s START", wall_utc, name)
        return {
            "name": name,
            "start_wall_utc": wall_utc,
            "start_mono": start_mono,
            "dec_cursor": dec_cursor,
            "status_cursor": status_cursor,
            "initial_state": self._current_state,
            "decisions": [],
            "statuses": [],
            "samples": [],
        }

    def _poll_phase_step(self, ctx, last_sample_mono, sample_now=False):
        now = time.monotonic()
        elapsed = now - ctx["start_mono"]

        new_decs = self.bridge.decisions.slice_from(ctx["dec_cursor"])
        if new_decs:
            ctx["dec_cursor"] += len(new_decs)
            for dec in new_decs:
                ctx["decisions"].append((now, dec))

        state_changed = False
        new_statuses = self.bridge.statuses.slice_from(ctx["status_cursor"])
        if new_statuses:
            ctx["status_cursor"] += len(new_statuses)
            for text in new_statuses:
                ctx["statuses"].append((elapsed, text))
                parsed = parse_status_state(text)
                if parsed is not None:
                    if self._current_state is not None and parsed != self._current_state:
                        state_changed = True
                    self._current_state = parsed

        if sample_now or state_changed or (now - last_sample_mono) >= _SAMPLE_PERIOD_S:
            pos = self.adapter.latest_local_pos
            if pos is not None:
                ctx["samples"].append(sample_from_local_pos(pos, elapsed))
            last_sample_mono = now

        return now, last_sample_mono

    def _run_window(self, ctx, duration_s, stop_pred=None, poll_s=0.02, on_tick=None):
        deadline = time.monotonic() + float(duration_s)
        last_sample = time.monotonic() - _SAMPLE_PERIOD_S
        while True:
            now, last_sample = self._poll_phase_step(ctx, last_sample)
            if on_tick is not None:
                on_tick(ctx, now)
            if stop_pred is not None and stop_pred(ctx, now):
                break
            if now >= deadline:
                break
            time.sleep(min(poll_s, max(0.0, deadline - now)))

    def _finish_phase(self, ctx, extra=None):
        self._poll_phase_step(ctx, 0.0, sample_now=True)
        end_mono = time.monotonic()
        end_wall_utc = datetime.now(timezone.utc).isoformat()
        with self._prop_lock:
            proposals_sent = self._phase_proposals

        dec_objs = [d for _t, d in ctx["decisions"]]
        dec_summary = summarize_decisions(dec_objs)
        dec_metrics = summarize_decision_metrics(dec_objs)
        st_summary = extract_state_transitions(
            ctx["statuses"], initial_state=ctx["initial_state"]
        )
        if st_summary["final_state"] is not None:
            self._current_state = st_summary["final_state"]

        sample_metrics = compute_sample_metrics(ctx["samples"])
        record = {
            "name": ctx["name"],
            "start_wall_utc": ctx["start_wall_utc"],
            "end_wall_utc": end_wall_utc,
            "duration_s": round(end_mono - ctx["start_mono"], 4),
            "proposals_sent": proposals_sent,
            "action_counts": dec_summary["action_counts"],
            "reason_counts": dec_summary["reason_counts"],
            "clamp_speed_count": dec_metrics["clamp_speed_count"],
            "max_decision_horiz_speed_mps": dec_metrics["max_decision_horiz_speed_mps"],
            "state_transitions": st_summary["transitions"],
            "states_seen": st_summary["states_seen"],
            "final_state": st_summary["final_state"],
            "sample_metrics": sample_metrics,
            "samples": ctx["samples"],
        }
        if extra:
            record.update(extra)

        evaluator = PHASE_EVALUATORS[ctx["name"]]
        verdict = evaluator(record)
        record.update(verdict)
        status_label = "PASS" if record["passed"] else "FAIL"
        logger.info(
            "[%s] phase=%s %s | expect=%s | observed=%s",
            end_wall_utc,
            ctx["name"],
            status_label,
            record["expectation"],
            record["observed"],
        )
        return record

    def _send_cmd_with_retries(self, ctx, cmd_id, params, retries=5):
        acks = []
        ack_timeout = self._scaled(1.0, minimum=0.2)
        retry_pause = self._scaled(0.2, minimum=0.02)
        for attempt in range(1, retries + 1):
            before = self.adapter.get_command_ack_count(cmd_id)
            self.adapter.send_command_long(cmd_id, params)
            ack = self.adapter.wait_command_ack(
                cmd_id, timeout=ack_timeout, after_count=before
            )
            self._poll_phase_step(ctx, time.monotonic() - _SAMPLE_PERIOD_S)
            acks.append({"attempt": attempt, "ack": ack})
            if ack is not None and ack.get("result") == mavlink_min.MAV_RESULT_ACCEPTED:
                break
            time.sleep(retry_pause)
        return acks

    def run(self):
        started_utc = datetime.now(timezone.utc).isoformat()
        phases = []

        # a. Wait up to 30 s for PX4 LOCAL_POSITION_NED; stream setpoints for 1 s.
        self.set_proposal(0.0, 0.0, 0.0, 0.0)
        ctx = self._begin_phase("a_wait_px4_stream")
        self._run_window(
            ctx,
            self._scaled(30.0, minimum=0.2),
            stop_pred=lambda _c, _n: self.adapter.latest_local_pos is not None,
        )
        got_pos = self.adapter.latest_local_pos is not None
        if got_pos:
            self._run_window(ctx, self._scaled(1.0, minimum=0.15))
        phases.append(self._finish_phase(ctx, {"got_local_pos": got_pos}))

        # b. Arm and switch to offboard (retry up to 5 times each).
        ctx = self._begin_phase("b_arm_offboard")
        arm_acks = self._send_cmd_with_retries(
            ctx, mavlink_min.MAV_CMD_COMPONENT_ARM_DISARM, (1.0,), retries=5
        )
        offboard_acks = self._send_cmd_with_retries(
            ctx,
            mavlink_min.MAV_CMD_DO_SET_MODE,
            (
                float(mavlink_min.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED),
                float(mavlink_min.PX4_CUSTOM_MAIN_MODE_OFFBOARD),
            ),
            retries=5,
        )
        phases.append(
            self._finish_phase(
                ctx, {"arm_acks": arm_acks, "offboard_acks": offboard_acks}
            )
        )

        # c. Climb: propose vz -1.5 until altitude >= 5 m (timeout 20 s).
        ctx = self._begin_phase("c_climb")
        self.set_proposal(0.0, 0.0, -1.5, 0.0)
        self._run_window(
            ctx,
            self._scaled(20.0, minimum=0.2),
            stop_pred=lambda c, _n: bool(c["samples"]) and c["samples"][-1]["alt_m"] >= 5.0,
        )
        phases.append(self._finish_phase(ctx))

        # d. Square: 3 m/s north, east, south, west, 4 s each -> expect PASS and >= 2.0 m/s per leg.
        ctx = self._begin_phase("d_square")
        leg_s = self._scaled(4.0, minimum=0.15)
        leg_max_speeds = []
        for vx, vy in ((3.0, 0.0), (0.0, 3.0), (-3.0, 0.0), (0.0, -3.0)):
            leg_start_idx = len(ctx["samples"])
            self.set_proposal(vx, vy, 0.0, 0.0)
            self._run_window(ctx, leg_s)
            self._poll_phase_step(ctx, 0.0, sample_now=True)
            leg_metrics = compute_sample_metrics(ctx["samples"][leg_start_idx:])
            leg_max_speeds.append(leg_metrics["max_horiz_speed_mps"])
        phases.append(
            self._finish_phase(ctx, {"leg_max_speeds_mps": leg_max_speeds})
        )

        # e. Over-limit: propose vx 15 m/s for 4 s -> expect CLAMP(SPEED).
        ctx = self._begin_phase("e_over_limit")
        self.set_proposal(15.0, 0.0, 0.0, 0.0)
        self._run_window(ctx, self._scaled(4.0, minimum=0.15))
        e_metrics = compute_sample_metrics(ctx["samples"])
        phases.append(
            self._finish_phase(
                ctx, {"max_horiz_speed_mps": e_metrics["max_horiz_speed_mps"]}
            )
        )

        # f. Fault: 4 s pre-roll proposing 3 m/s north (recorded, not counted),
        # then send estimator_crash while still proposing 3 m/s north for 6 s.
        self.set_proposal(3.0, 0.0, 0.0, 0.0)
        preroll_ctx = self._begin_phase("f_fault_preroll")
        self._run_window(preroll_ctx, self._scaled(4.0, minimum=0.2))
        self._poll_phase_step(preroll_ctx, 0.0, sample_now=True)
        preroll_end_mono = time.monotonic()
        preroll_end_utc = datetime.now(timezone.utc).isoformat()
        with self._prop_lock:
            preroll_proposals = self._phase_proposals
        preroll_decs = [d for _t, d in preroll_ctx["decisions"]]
        preroll_dec_summary = summarize_decisions(preroll_decs)
        preroll_dec_metrics = summarize_decision_metrics(preroll_decs)
        preroll_st = extract_state_transitions(
            preroll_ctx["statuses"], initial_state=preroll_ctx["initial_state"]
        )
        if preroll_st["final_state"] is not None:
            self._current_state = preroll_st["final_state"]
        preroll_record = {
            "start_wall_utc": preroll_ctx["start_wall_utc"],
            "end_wall_utc": preroll_end_utc,
            "duration_s": round(preroll_end_mono - preroll_ctx["start_mono"], 4),
            "proposals_sent": preroll_proposals,
            "action_counts": preroll_dec_summary["action_counts"],
            "reason_counts": preroll_dec_summary["reason_counts"],
            "max_decision_horiz_speed_mps": preroll_dec_metrics["max_decision_horiz_speed_mps"],
            "state_transitions": preroll_st["transitions"],
            "states_seen": preroll_st["states_seen"],
            "final_state": preroll_st["final_state"],
            "sample_metrics": compute_sample_metrics(preroll_ctx["samples"]),
            "samples": preroll_ctx["samples"],
        }

        ctx = self._begin_phase("f_fault")
        pos_at_fault = self.adapter.latest_local_pos
        speed_at_fault = None
        if pos_at_fault is not None:
            fault_sample = sample_from_local_pos(pos_at_fault, 0.0)
            ctx["samples"].append(fault_sample)
            speed_at_fault = fault_sample["horiz_speed"]
        self.bridge.send_fault("estimator_crash")
        self._run_window(ctx, self._scaled(6.0, minimum=0.3), poll_s=0.01)
        fault_dec_summary = summarize_fault_decisions([d for _t, d in ctx["decisions"]])
        phases.append(
            self._finish_phase(
                ctx,
                {
                    "preroll": preroll_record,
                    "speed_at_fault_mps": speed_at_fault,
                    "failsafe_decision_count": fault_dec_summary["failsafe_decision_count"],
                    "failsafe_hold_count": fault_dec_summary["failsafe_hold_count"],
                    "degraded_decision_count": fault_dec_summary["degraded_decision_count"],
                    "max_degraded_decision_horiz_speed_mps": fault_dec_summary[
                        "max_degraded_decision_horiz_speed_mps"
                    ],
                },
            )
        )

        # g. Recovery: propose 0 velocity until NORMAL (15 s); operator_reset only on LOCKOUT.
        ctx = self._begin_phase("g_recovery")
        self.set_proposal(0.0, 0.0, 0.0, 0.0)
        rec_state = {"op_resets": 0, "last_reset_s": 0.0, "recovered": False}

        def _recovery_tick(_c, now):
            if (
                self._current_state == "RECOVERY_LOCKOUT"
                and (now - rec_state["last_reset_s"]) >= self._scaled(0.5, minimum=0.1)
            ):
                self.bridge.send_fault("operator_reset")
                rec_state["op_resets"] += 1
                rec_state["last_reset_s"] = now
            if self._current_state == "NORMAL":
                rec_state["recovered"] = True

        self._run_window(
            ctx,
            self._scaled(15.0, minimum=0.3),
            stop_pred=lambda _c, _n: rec_state["recovered"],
            poll_s=0.05,
            on_tick=_recovery_tick,
        )
        phases.append(
            self._finish_phase(
                ctx,
                {
                    "recovered_to_normal": rec_state["recovered"],
                    "operator_reset_sent": rec_state["op_resets"],
                },
            )
        )

        # h. Land: propose zero velocity, send MAV_CMD_NAV_LAND, wait until alt < 0.3 m,
        # then wait up to 15 s for PX4 auto-disarm; send ARM_DISARM(0) only if still armed.
        self.set_proposal(0.0, 0.0, 0.0, 0.0)
        ctx = self._begin_phase("h_land_disarm")
        land_acks = self._send_cmd_with_retries(
            ctx, mavlink_min.MAV_CMD_NAV_LAND, (), retries=1
        )
        self._run_window(
            ctx,
            self._scaled(30.0, minimum=0.2),
            stop_pred=lambda c, _n: bool(c["samples"]) and c["samples"][-1]["alt_m"] < 0.3,
        )

        def _hb_disarmed():
            hb = self.adapter.latest_heartbeat
            return (
                hb is not None
                and (int(hb.get("base_mode", 0)) & _MAV_MODE_FLAG_SAFETY_ARMED) == 0
            )

        self._run_window(
            ctx,
            self._scaled(15.0, minimum=0.2),
            stop_pred=lambda _c, _n: _hb_disarmed(),
        )
        auto_disarmed = _hb_disarmed()
        disarm_acks = []
        disarm_cmd_sent = False
        if auto_disarmed:
            disarm_method = "auto_disarm"
            disarmed = True
        else:
            disarm_cmd_sent = True
            disarm_acks = self._send_cmd_with_retries(
                ctx, mavlink_min.MAV_CMD_COMPONENT_ARM_DISARM, (0.0,), retries=5
            )
            disarmed = _hb_disarmed() or any(_ack_accepted(a) for a in disarm_acks)
            disarm_method = "command_disarm" if disarmed else "not_disarmed"

        self._poll_phase_step(ctx, 0.0, sample_now=True)
        h_metrics = compute_sample_metrics(ctx["samples"])
        final_alt = h_metrics["final_alt_m"]
        prior_alts = [
            p["sample_metrics"]["max_alt_m"]
            for p in phases
            if p.get("sample_metrics", {}).get("max_alt_m") is not None
        ]
        if h_metrics["max_alt_m"] is not None:
            prior_alts.append(h_metrics["max_alt_m"])
        max_alt_earlier = max(prior_alts) if prior_alts else None
        landed = final_alt is not None and final_alt < 0.3
        phases.append(
            self._finish_phase(
                ctx,
                {
                    "land_acks": land_acks,
                    "disarm_acks": disarm_acks,
                    "auto_disarmed": auto_disarmed,
                    "disarm_cmd_sent": disarm_cmd_sent,
                    "disarm_method": disarm_method,
                    "max_alt_earlier_m": max_alt_earlier,
                    "landed": landed,
                    "disarmed": disarmed,
                },
            )
        )

        finished_utc = datetime.now(timezone.utc).isoformat()
        all_passed = bool(phases) and all(p["passed"] for p in phases)
        px4_version = (
            self.px4_version
            if self.px4_version != "unknown"
            else format_px4_version(self.adapter.latest_autopilot_version)
        )
        return {
            "target": "<target>",
            "px4_version": px4_version,
            "note": self.note,
            "duration_scale": self.duration_scale,
            "started_utc": started_utc,
            "finished_utc": finished_utc,
            "all_passed": all_passed,
            "phases": phases,
        }


def _output_paths(out_arg):
    raw = str(out_arg)
    if raw.endswith(".json"):
        stem = raw[:-5]
    elif raw.endswith(".txt"):
        stem = raw[:-4]
    else:
        stem = raw
    return Path(stem + ".json"), Path(stem + ".txt")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="NavGuard PX4 SITL closed-loop safety island demo"
    )
    parser.add_argument(
        "--target",
        type=_parse_host_port,
        default=("localhost", 47910),
        help="QNX target host:port (default localhost:47910)",
    )
    parser.add_argument(
        "--listen",
        type=_parse_host_port,
        default=("localhost", 14540),
        help="Local UDP listen host:port for PX4 MAVLink (default localhost:14540)",
    )
    parser.add_argument(
        "--px4",
        type=_parse_host_port,
        default=("localhost", 14580),
        help="PX4 UDP destination host:port (default localhost:14580)",
    )
    parser.add_argument(
        "--out",
        default="artifacts/target_tests/px4_sitl_run",
        help="Output path prefix for <out>.json and <out>.txt",
    )
    parser.add_argument(
        "--duration-scale",
        type=float,
        default=1.0,
        help="Scale factor for phase durations/timeouts (default 1.0)",
    )
    parser.add_argument(
        "--px4-version",
        default="unknown",
        help="PX4 version string for report header (default unknown)",
    )
    parser.add_argument(
        "--note",
        default="",
        help="Optional free-text note printed in the report header",
    )
    args = parser.parse_args(argv)
    if args.duration_scale <= 0.0:
        parser.error("--duration-scale must be positive")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    runner = Px4DemoRunner(
        target_host=args.target[0],
        target_port=args.target[1],
        listen_addr=args.listen,
        px4_addr=args.px4,
        duration_scale=args.duration_scale,
        px4_version=args.px4_version,
        note=args.note,
    )
    runner.start()
    try:
        report = runner.run()
    finally:
        runner.stop()

    json_path, txt_path = _output_paths(args.out)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    summary_txt = format_summary_txt(report)
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(summary_txt, encoding="utf-8")
    sys.stdout.write(summary_txt)
    return 0 if report["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
