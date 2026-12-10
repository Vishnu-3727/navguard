"""Target-clock measurement driver for NavGuard (Task 18).

Drives a QNX target over UDP via ``QnxBridge`` and ``RemoteTarget`` under two
conditions (``baseline`` and ``cpu_stress``), collecting:

* Safety-loop timing counters from periodic ``STATUS`` frames over a
  configurable window (``--window-s``).
* Detection latencies from ``event=transition`` ``STATUS`` frames for:
  - telemetry loss (``FAILSAFE`` / ``TELEM_STALE``, ``telem_age_us``)
  - heartbeat loss (``FAILSAFE`` / ``HB_STALE``, ``hb_age_us`` and
    ``t_us - fault_t_us`` when ``fault_id`` matches ``estimator_freeze``)
  - worker crash (``FAILSAFE`` / ``WORKER_CRASH`` or ``HB_STALE``,
    ``t_us - fault_t_us`` when ``fault_id`` matches ``estimator_crash``)

All timing and latency numbers come exclusively from the target monotonic
clock as reported in ``STATUS`` frames. Missing or timed-out samples are
recorded as ``None`` (JSON ``null``) and never fabricated.

Usage:
    python -m host.tests.measure --target 192.168.1.20:47910
    python -m host.tests.measure --target 192.168.1.20:47910 --reps 20 --window-s 60
"""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from host import ngproto
from host.bridge.qnx_bridge import QnxBridge
from host.ngproto import MODE_MISSION, Proposal, ST_LOCKOUT, ST_NORMAL, Telemetry
from host.tests.fault_runner import read_target_label
from host.tests.remote_target import RemoteTarget, _parse_int, _parse_kv


DEFAULT_OUT_DIR = (
    Path(__file__).resolve().parents[2] / "artifacts" / "measurements"
)

# Matching qnx/safety_rm/ng_devctl.h NG_FAULT_ID_*
FAULT_ID_EST_FREEZE = 1
FAULT_ID_EST_CRASH = 2

KEEPALIVE_PERIOD_S = 0.02
POLL_STEP_S = 0.005
DETECT_TIMEOUT_S = 5.0
NORMAL_TIMEOUT_S = 8.0
STRESS_SETTLE_S = 2.0
STATUS_WAIT_S = 0.5

LOOP_TIMING_KEYS = (
    "misses",
    "min_per_us",
    "max_per_us",
    "max_late_us",
    "max_exec_us",
    "max_exec_ns",
    "p99_exec_us",
    "p99_exec_ns",
    "window_ticks",
    "loop_seq",
)

PERCENTILE_NOTE = (
    "Nearest-rank percentiles on non-null samples; with n below 100, "
    "p99 is the nearest rank, close to or equal to max."
)


def nearest_rank_percentile(sorted_values, pct):
    """Return the nearest-rank percentile from a non-empty sorted sequence."""
    if not sorted_values:
        return None
    n = len(sorted_values)
    rank = math.ceil((float(pct) / 100.0) * n)
    rank = max(1, min(n, rank))
    return sorted_values[rank - 1]


def compute_stats(values):
    """Compute n, p50, p95, p99, max, min over non-null numeric samples."""
    valid = sorted(v for v in values if v is not None)
    n = len(valid)
    if n == 0:
        return {
            "n": 0,
            "p50": None,
            "p95": None,
            "p99": None,
            "max": None,
            "min": None,
            "note": PERCENTILE_NOTE,
        }
    return {
        "n": n,
        "p50": nearest_rank_percentile(valid, 50),
        "p95": nearest_rank_percentile(valid, 95),
        "p99": nearest_rank_percentile(valid, 99),
        "max": valid[-1],
        "min": valid[0],
        "note": PERCENTILE_NOTE,
    }


def compute_detected_by_counts(samples):
    """Count non-null ``detected_by`` reasons across worker-crash samples."""
    counts = {}
    for sample in samples:
        reason = sample.get("detected_by")
        if reason:
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def parse_loop_timing(pairs):
    """Extract loop timing fields from a periodic STATUS key-value dict."""
    return {key: _parse_int(pairs, key) for key in LOOP_TIMING_KEYS}


def is_periodic_status(pairs):
    """Return True if parsed STATUS pairs represent a periodic status line."""
    return bool(pairs) and pairs.get("event") != "transition" and "state" in pairs


class MeasurementSession:
    """Drives a remote target through baseline and cpu_stress measurements."""

    def __init__(self, bridge, target):
        self.bridge = bridge
        self.target = target
        self._t_origin = bridge.t_us
        self._mono_origin = time.monotonic_ns()
        self.t_us = bridge.t_us
        self._last_transition_next_idx = 0
        self.target.keepalive = self.send_keepalive

    def _next_t_us(self):
        real_us = (
            self._t_origin
            + (time.monotonic_ns() - self._mono_origin) // 1000
        )
        self.t_us = max(self.t_us + 1, real_us)
        return self.t_us

    @staticmethod
    def healthy_telemetry():
        return Telemetry(
            alt_m=10.0,
            gps_quality=95,
            nav_confidence=95,
            estimator_health=0,
            flight_mode=MODE_MISSION,
        )

    def send_keepalive(self, with_proposal=False):
        """Send one healthy telemetry frame, optionally with a proposal.

        A valid proposal doubles as the worker heartbeat on QNX, so the
        loop-timing window needs one to exercise the command gate. The default
        stays telemetry-only for fault-detection waits, where losing the
        heartbeat must remain observable.
        """
        t = self._next_t_us()
        self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
        if with_proposal:
            self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        self.target.refresh()

    def healthy_step(self):
        """Send healthy telemetry and proposal, then sleep one 20 ms tick."""
        time.sleep(KEEPALIVE_PERIOD_S)
        t = self._next_t_us()
        self.bridge.send_telemetry(self.healthy_telemetry(), t_us=t)
        self.bridge.send_proposal(Proposal(vx=1.0), t_us=t)
        self.target.refresh()

    def sleep_keepalive(self, duration_s, with_proposal=False):
        """Sleep for ``duration_s`` sending healthy telemetry every 20 ms.

        ``with_proposal`` is set only for the loop-timing window.
        """
        deadline = time.monotonic() + float(duration_s)
        last_send = 0.0
        while True:
            now = time.monotonic()
            if now >= deadline:
                break
            if (now - last_send) >= KEEPALIVE_PERIOD_S:
                self.send_keepalive(with_proposal=with_proposal)
                last_send = time.monotonic()
            else:
                time.sleep(min(POLL_STEP_S, max(0.0, deadline - now)))

    def _is_fresh_normal(self):
        """Return True iff the latest periodic STATUS is NORMAL and newer than
        the most recent event=transition frame in ``bridge.statuses``."""
        statuses = self.bridge.statuses
        base = getattr(statuses, "base", 0)
        items = (
            statuses.slice_from(base)
            if hasattr(statuses, "slice_from")
            else list(statuses)
        )
        last_transition_idx = -1
        last_periodic_idx = -1
        last_periodic_state = None
        for offset, raw in enumerate(items):
            idx = base + offset
            pairs = _parse_kv(raw)
            if not pairs:
                continue
            if pairs.get("event") == "transition":
                last_transition_idx = idx
            elif is_periodic_status(pairs):
                last_periodic_idx = idx
                last_periodic_state = pairs.get("state")
        return (
            last_periodic_idx > last_transition_idx
            and last_periodic_state == "NORMAL"
        )

    def _last_statuses(self, count=3):
        """Return up to the last ``count`` status lines received."""
        statuses = self.bridge.statuses
        total = len(statuses)
        base = getattr(statuses, "base", 0)
        start = max(base, total - int(count))
        if hasattr(statuses, "slice_from"):
            return statuses.slice_from(start)
        return list(statuses[start:])

    def ensure_normal(self, max_wait_s=NORMAL_TIMEOUT_S, force_reset=False):
        """Return target to NORMAL, issuing operator_reset if needed.

        Only returns when a periodic STATUS received after the most recent
        ``event=transition`` frame reports ``state=NORMAL``.
        Returns the number of operator resets performed (0 or 1).
        """
        resets = 0
        self.target.refresh()
        if force_reset or self.target.state == ST_LOCKOUT:
            self.target.operator_reset()
            resets += 1
        deadline = time.monotonic() + float(max_wait_s)
        while not self._is_fresh_normal() and time.monotonic() < deadline:
            if resets == 0 and self.target.state == ST_LOCKOUT:
                self.target.operator_reset()
                resets += 1
            self.healthy_step()
        if not self._is_fresh_normal():
            raise RuntimeError(
                f"Target did not reach NORMAL within {max_wait_s:.1f}s "
                f"(state={ngproto.state_name(self.target.state)})"
            )
        return resets

    def wait_transition(self, to_state_name, reason_name, start_idx,
                        timeout_s=DETECT_TIMEOUT_S, keep_telem=True):
        """Wait for a matching ``event=transition`` STATUS frame."""
        reasons = (
            {reason_name}
            if isinstance(reason_name, str)
            else set(reason_name)
        )
        deadline = time.monotonic() + float(timeout_s)
        base = getattr(self.bridge.statuses, "base", 0)
        idx = max(int(start_idx), base)
        last_send = time.monotonic()
        while True:
            total = len(self.bridge.statuses)
            base = getattr(self.bridge.statuses, "base", 0)
            if idx < base:
                idx = base
            while idx < total:
                raw = self.bridge.statuses[idx]
                idx += 1
                pairs = _parse_kv(raw)
                if (
                    pairs.get("event") == "transition"
                    and pairs.get("to") == to_state_name
                    and pairs.get("reason") in reasons
                ):
                    self._last_transition_next_idx = idx
                    return raw, pairs
            now = time.monotonic()
            if now >= deadline:
                self._last_transition_next_idx = idx
                return None, None
            if keep_telem and (now - last_send) >= KEEPALIVE_PERIOD_S:
                self.send_keepalive()
                last_send = time.monotonic()
            else:
                time.sleep(POLL_STEP_S)

    def wait_next_periodic_status(self, start_idx, timeout_s=STATUS_WAIT_S,
                                  keep_telem=True):
        """Wait for the next periodic STATUS frame after ``start_idx``."""
        deadline = time.monotonic() + float(timeout_s)
        base = getattr(self.bridge.statuses, "base", 0)
        idx = max(int(start_idx), base)
        last_send = time.monotonic()
        while True:
            total = len(self.bridge.statuses)
            base = getattr(self.bridge.statuses, "base", 0)
            if idx < base:
                idx = base
            while idx < total:
                raw = self.bridge.statuses[idx]
                idx += 1
                pairs = _parse_kv(raw)
                if is_periodic_status(pairs):
                    return raw, pairs
            now = time.monotonic()
            if now >= deadline:
                return None, None
            if keep_telem and (now - last_send) >= KEEPALIVE_PERIOD_S:
                self.send_keepalive()
                last_send = time.monotonic()
            else:
                time.sleep(POLL_STEP_S)

    def _latest_periodic_pairs(self):
        for raw in reversed(self.bridge.statuses):
            pairs = _parse_kv(raw)
            if is_periodic_status(pairs):
                return pairs
        return None

    def measure_loop_timing(self, window_s):
        """Reset loop timing counters, run for ``window_s``, and read STATUS."""
        self.send_keepalive(with_proposal=True)
        self.bridge.send_fault("timing_reset")
        self.sleep_keepalive(window_s, with_proposal=True)
        start_idx = len(self.bridge.statuses)
        _, pairs = self.wait_next_periodic_status(
            start_idx, timeout_s=STATUS_WAIT_S, keep_telem=True
        )
        if pairs is None:
            pairs = self._latest_periodic_pairs()
        if pairs is None:
            return {key: None for key in LOOP_TIMING_KEYS}
        return parse_loop_timing(pairs)

    def measure_telemetry_loss(self, reps):
        """Measure telemetry-loss detection latency across ``reps`` runs."""
        samples = []
        resets = 0
        for rep in range(1, reps + 1):
            resets += self.ensure_normal()
            start_idx = len(self.bridge.statuses)
            raw, pairs = self.wait_transition(
                "FAILSAFE", "TELEM_STALE", start_idx,
                timeout_s=DETECT_TIMEOUT_S, keep_telem=False,
            )
            if raw is None:
                samples.append({
                    "rep": rep,
                    "value_us": None,
                    "reason": "timeout",
                    "raw": None,
                    "last_status": self._last_statuses(3),
                })
            else:
                samples.append({
                    "rep": rep,
                    "value_us": _parse_int(pairs, "telem_age_us"),
                    "raw": raw,
                })
        return samples, resets

    def _maybe_reset_before_supervisor_fault(self):
        self.target.refresh()
        need_reset = (
            self.target.state == ST_LOCKOUT
            or (self.target.restarts_in_window or 0) >= 1
        )
        return self.ensure_normal(force_reset=need_reset)

    def measure_heartbeat_loss(self, reps):
        """Measure heartbeat-loss latency and fault-to-transition latency."""
        hb_samples = []
        f2t_samples = []
        resets = 0
        for rep in range(1, reps + 1):
            resets += self._maybe_reset_before_supervisor_fault()
            start_idx = len(self.bridge.statuses)
            self.bridge.send_fault("estimator_freeze")
            raw, pairs = self.wait_transition(
                "FAILSAFE", "HB_STALE", start_idx,
                timeout_s=DETECT_TIMEOUT_S, keep_telem=True,
            )
            if raw is None:
                last_status = self._last_statuses(3)
                hb_samples.append({
                    "rep": rep,
                    "value_us": None,
                    "reason": "timeout",
                    "raw": None,
                    "last_status": last_status,
                })
                f2t_samples.append({
                    "rep": rep,
                    "value_us": None,
                    "reason": "timeout",
                    "raw": None,
                    "last_status": last_status,
                })
                continue

            hb_age_us = _parse_int(pairs, "hb_age_us")
            tr_t_us = _parse_int(pairs, "t_us")
            _, periodic = self.wait_next_periodic_status(
                self._last_transition_next_idx,
                timeout_s=STATUS_WAIT_S,
                keep_telem=True,
            )
            f2t_us = None
            if periodic is not None:
                fault_id = _parse_int(periodic, "fault_id")
                fault_t_us = _parse_int(periodic, "fault_t_us")
                if (
                    fault_id == FAULT_ID_EST_FREEZE
                    and fault_t_us
                    and tr_t_us is not None
                ):
                    f2t_us = tr_t_us - fault_t_us

            hb_samples.append({
                "rep": rep,
                "value_us": hb_age_us,
                "fault_to_transition_us": f2t_us,
                "raw": raw,
            })
            f2t_samples.append({
                "rep": rep,
                "value_us": f2t_us,
                "raw": raw,
            })
        return hb_samples, f2t_samples, resets

    def measure_worker_crash(self, reps):
        """Measure worker-crash fault-to-transition latency across ``reps``."""
        samples = []
        resets = 0
        for rep in range(1, reps + 1):
            resets += self._maybe_reset_before_supervisor_fault()
            start_idx = len(self.bridge.statuses)
            self.bridge.send_fault("estimator_crash")
            raw, pairs = self.wait_transition(
                "FAILSAFE", ("WORKER_CRASH", "HB_STALE"), start_idx,
                timeout_s=DETECT_TIMEOUT_S, keep_telem=True,
            )
            if raw is None:
                samples.append({
                    "rep": rep,
                    "value_us": None,
                    "detected_by": None,
                    "reason": "timeout",
                    "raw": None,
                    "last_status": self._last_statuses(3),
                })
                continue

            detected_by = pairs.get("reason")
            tr_t_us = _parse_int(pairs, "t_us")
            _, periodic = self.wait_next_periodic_status(
                self._last_transition_next_idx,
                timeout_s=STATUS_WAIT_S,
                keep_telem=True,
            )
            value_us = None
            if periodic is not None:
                fault_id = _parse_int(periodic, "fault_id")
                fault_t_us = _parse_int(periodic, "fault_t_us")
                if (
                    fault_id == FAULT_ID_EST_CRASH
                    and fault_t_us
                    and tr_t_us is not None
                ):
                    value_us = tr_t_us - fault_t_us

            samples.append({
                "rep": rep,
                "value_us": value_us,
                "detected_by": detected_by,
                "raw": raw,
            })
        return samples, resets

    def run_condition(self, condition, reps, window_s):
        """Run setup, loop timing, and all 3 latency suites for one condition."""
        if condition == "cpu_stress":
            self.bridge.send_fault("cpu_stress_on")
            self.sleep_keepalive(STRESS_SETTLE_S)
        else:
            self.bridge.send_fault("cpu_stress_off")
            self.sleep_keepalive(0.2)

        resets = self.ensure_normal()
        loop_timing = self.measure_loop_timing(window_s)

        telem_samples, r1 = self.measure_telemetry_loss(reps)
        hb_samples, f2t_samples, r2 = self.measure_heartbeat_loss(reps)
        crash_samples, r3 = self.measure_worker_crash(reps)
        resets += r1 + r2 + r3

        metrics = {
            "telemetry_loss": {
                "unit": "us",
                "stats": compute_stats([s["value_us"] for s in telem_samples]),
                "samples": telem_samples,
            },
            "heartbeat_loss": {
                "unit": "us",
                "stats": compute_stats([s["value_us"] for s in hb_samples]),
                "samples": hb_samples,
            },
            "heartbeat_loss_fault_to_transition": {
                "unit": "us",
                "stats": compute_stats([s["value_us"] for s in f2t_samples]),
                "samples": f2t_samples,
            },
            "worker_crash": {
                "unit": "us",
                "stats": compute_stats([s["value_us"] for s in crash_samples]),
                "detected_by_counts": compute_detected_by_counts(crash_samples),
                "samples": crash_samples,
            },
        }
        return {
            "loop_timing": loop_timing,
            "metrics": metrics,
            "resets_performed": resets,
        }


def _fmt_ms(val_us):
    if val_us is None:
        return "N/A"
    return f"{val_us / 1000.0:.1f}"


def print_summary(document):
    """Print a compact summary table of loop timing and detection latencies."""
    print(
        f"Target: {document['target']}  reps={document['reps']}  "
        f"window={document['window_s']}s"
    )
    print(
        f"{'condition':<12} {'misses':>7} {'window':>8} {'min_per':>9} {'max_per':>9} "
        f"{'max_late':>9} {'p99_ns':>9} {'max_ns':>9}"
    )
    for cond, cdata in document["conditions"].items():
        lt = cdata["loop_timing"]
        print(
            f"{cond:<12} "
            f"{str(lt.get('misses')):>7} "
            f"{str(lt.get('window_ticks')):>8} "
            f"{str(lt.get('min_per_us')):>9} "
            f"{str(lt.get('max_per_us')):>9} "
            f"{str(lt.get('max_late_us')):>9} "
            f"{str(lt.get('p99_exec_ns')):>9} "
            f"{str(lt.get('max_exec_ns')):>9}"
        )
    print(
        f"\n{'condition':<12} {'metric':<34} {'n':>4} "
        f"{'p50(ms)':>8} {'p95(ms)':>8} {'p99(ms)':>8} {'max(ms)':>8}"
    )
    for cond, cdata in document["conditions"].items():
        for mname, mdata in cdata["metrics"].items():
            st = mdata["stats"]
            print(
                f"{cond:<12} {mname:<34} {st['n']:>4} "
                f"{_fmt_ms(st['p50']):>8} {_fmt_ms(st['p95']):>8} "
                f"{_fmt_ms(st['p99']):>8} {_fmt_ms(st['max']):>8}"
            )


def write_measurement(document, out_dir):
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    path = out_path / f"{now.strftime('%Y%m%dT%H%M%SZ')}.json"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="NavGuard target-clock measurement driver"
    )
    parser.add_argument(
        "--target", required=True,
        help="host:port of the QNX safety island (e.g. 192.168.1.20:47910)",
    )
    parser.add_argument(
        "--reps", type=int, default=20,
        help="repetitions per detection-latency metric (default: 20)",
    )
    parser.add_argument(
        "--window-s", type=float, default=60.0,
        help="loop-timing measurement window in seconds (default: 60)",
    )
    parser.add_argument(
        "--out", default=str(DEFAULT_OUT_DIR),
        help="output directory for measurement JSON",
    )
    args = parser.parse_args(argv)

    host, _, port_str = args.target.partition(":")
    if not host or not port_str:
        parser.error("--target must be host:port")
    port = int(port_str)

    bridge = QnxBridge(
        target_host=host,
        target_port=port,
        bind_host="0.0.0.0",
        listen_port=47911,
    )
    target = RemoteTarget(bridge)
    bridge.start()
    session = MeasurementSession(bridge, target)

    conditions_data = {}
    try:
        session.send_keepalive()
        label = read_target_label(bridge)
        for cond in ("baseline", "cpu_stress"):
            conditions_data[cond] = session.run_condition(
                cond, reps=args.reps, window_s=args.window_s
            )
    except KeyboardInterrupt:
        print("\nInterrupted; disabling cpu_stress...", file=sys.stderr)
        return 130
    finally:
        try:
            bridge.send_fault("cpu_stress_off")
        except Exception:
            pass
        bridge.stop()
        target.stop()

    now = datetime.now(timezone.utc)
    document = {
        "generated": now.isoformat(),
        "target": label,
        "reps": args.reps,
        "window_s": args.window_s,
        "percentile_note": PERCENTILE_NOTE,
        "conditions": conditions_data,
    }
    out_file = write_measurement(document, args.out)
    print_summary(document)
    print(f"\nWrote {out_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
