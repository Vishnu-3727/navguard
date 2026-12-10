"""RemoteTarget adapter for running FaultRunner against a real QNX target.

Wraps a ``QnxBridge`` and presents the subset of the ``FakeTarget`` interface
used by ``FaultRunner``, built incrementally from ``STATUS`` frames received
over UDP.
"""

from dataclasses import dataclass
import time

from host import ngproto


REASON_VALUES = {name: value for value, name in ngproto.REASON_NAMES.items()}


@dataclass
class Transition:
    from_state: int
    to_state: int
    reason: int
    t_ns: int


def _parse_kv(text):
    return ngproto.parse_kv(text)


def _parse_int(pairs, key):
    raw = pairs.get(key)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


class RemoteTarget:
    """Adapter exposing FakeTarget-compatible state from QNX STATUS frames."""

    is_remote = True
    last_telem_us = None

    def __init__(self, bridge, keepalive=None):
        self.bridge = bridge
        self.keepalive = keepalive
        self._status_idx = 0
        self._seen_transition_ns = set()

        self.transitions = []
        self._state = ngproto.ST_INIT
        self._restarts_in_window = 0
        self._worker_alive = None
        self._hb_age_ms = None
        self._crc_rej = 0
        self._bad_rej = 0
        self._stats = {
            "duplicate_rejected": 0,
            "old_rejected": 0,
            "stale_rejected": 0,
            "rejected_frames": 0,
            "accepted_frames": 0,
        }
        self._last_reject = None
        self.refresh()

    @property
    def transition_count(self):
        return len(self.transitions)

    @property
    def state(self):
        return self._state

    @property
    def restarts_in_window(self):
        return self._restarts_in_window

    @property
    def worker_alive(self):
        return self._worker_alive

    @property
    def hb_age_ms(self):
        return self._hb_age_ms

    @property
    def stats(self):
        return dict(self._stats)

    @property
    def last_reject(self):
        return self._last_reject

    def refresh(self):
        """Parse any new STATUS frames from ``bridge.statuses``."""
        statuses = self.bridge.statuses
        total = len(statuses)
        if self._status_idx >= total:
            return
        new_items = statuses[self._status_idx:]
        self._status_idx = total
        for text in new_items:
            self._ingest_status(text)

    def _ingest_status(self, text):
        try:
            pairs = _parse_kv(text)
        except Exception:
            return
        if not pairs:
            return

        if pairs.get("event") == "transition":
            self._ingest_transition(pairs)
            return

        self._ingest_periodic(pairs)

    def _ingest_transition(self, pairs):
        n = _parse_int(pairs, "n")
        t_us = _parse_int(pairs, "t_us")
        from_state = ngproto.STATE_VALUES.get(pairs.get("from"))
        to_state = ngproto.STATE_VALUES.get(pairs.get("to"))
        reason = REASON_VALUES.get(pairs.get("reason"))
        if (
            n is None
            or t_us is None
            or from_state is None
            or to_state is None
            or reason is None
        ):
            return
        # Key by full transition identity (including target monotonic t_us):
        # if safety_rm restarts (e.g. F19), its per-process counter `n` resets
        # to 1 while `t_us` keeps advancing, so keying by `n` alone would drop
        # post-restart transitions (e.g. F20).
        key = (n, t_us, from_state, to_state, reason)
        if key in self._seen_transition_ns:
            return
        self._seen_transition_ns.add(key)
        self.transitions.append(
            Transition(
                from_state=from_state,
                to_state=to_state,
                reason=reason,
                t_ns=t_us * 1000,
            )
        )

    def _ingest_periodic(self, pairs):
        state_name = pairs.get("state")
        if state_name is not None:
            state_val = ngproto.STATE_VALUES.get(state_name)
            if state_val is not None:
                self._state = state_val
            rej_last = _parse_int(pairs, "rej_last")
            self._last_reject = (
                None if (rej_last is None or rej_last == 0) else rej_last
            )
        else:
            rej_last = _parse_int(pairs, "rej_last")
            if rej_last is not None:
                self._last_reject = None if rej_last == 0 else rej_last

        restarts = _parse_int(pairs, "restarts")
        if restarts is not None:
            self._restarts_in_window = restarts

        worker_alive = _parse_int(pairs, "worker_alive")
        if worker_alive is not None:
            self._worker_alive = worker_alive

        hb_age_ms = _parse_int(pairs, "hb_age_ms")
        if hb_age_ms is not None:
            self._hb_age_ms = hb_age_ms

        dup_rej = _parse_int(pairs, "dup_rej")
        if dup_rej is not None:
            self._stats["duplicate_rejected"] = dup_rej

        old_rej = _parse_int(pairs, "old_rej")
        if old_rej is not None:
            self._stats["old_rejected"] = old_rej

        stale_rej = _parse_int(pairs, "stale_rej")
        if stale_rej is not None:
            self._stats["stale_rejected"] = stale_rej

        rx_ok = _parse_int(pairs, "rx_ok")
        if rx_ok is not None:
            self._stats["accepted_frames"] = rx_ok

        crc_rej = _parse_int(pairs, "crc_rej")
        if crc_rej is not None:
            self._crc_rej = crc_rej

        bad_rej = _parse_int(pairs, "bad_rej")
        if bad_rej is not None:
            self._bad_rej = bad_rej

        if crc_rej is not None or bad_rej is not None:
            self._stats["rejected_frames"] = self._crc_rej + self._bad_rej

    def _poll_sleep(self, last_keepalive, step_fn=None):
        if step_fn is not None:
            step_fn()
            return time.monotonic()
        now = time.monotonic()
        if self.keepalive is not None and (now - last_keepalive) >= 0.02:
            self.keepalive()
            return time.monotonic()
        time.sleep(0.01)
        return last_keepalive

    def wait_until(self, predicate, timeout=2.0):
        """Poll every 10 ms until ``predicate()`` is true or timeout expires."""
        deadline = time.monotonic() + float(timeout)
        last_keepalive = time.monotonic()
        while True:
            self.refresh()
            if predicate():
                return True
            if time.monotonic() >= deadline:
                return False
            last_keepalive = self._poll_sleep(last_keepalive)

    def set_worker_alive(self, alive):
        """Inject estimator crash when False; True is a no-op (supervisor restarts)."""
        if not alive:
            self.bridge.send_fault("estimator_crash")

    def set_restarts(self, count, step_fn=None):
        """Trigger worker restarts when count >= 3; n < 3 is a no-op.

        Real target restart counters cannot be set directly from the host.
        For ``count >= 3``, sends ``worker_restart`` up to 3 times, 400 ms apart,
        until ``restarts_in_window >= 3`` or ``state == ST_LOCKOUT``.
        If ``step_fn`` is provided, calls it during the 400 ms wait so the
        runner can keep telemetry fresh.
        """
        if int(count) < 3:
            return
        self.refresh()
        for attempt in range(3):
            if (
                self._restarts_in_window >= 3
                or self._state == ngproto.ST_LOCKOUT
            ):
                break
            self.bridge.send_fault("worker_restart")
            if attempt == 2:
                break
            next_send = time.monotonic() + 0.4
            last_keepalive = time.monotonic()
            while time.monotonic() < next_send:
                last_keepalive = self._poll_sleep(last_keepalive, step_fn=step_fn)
                self.refresh()
                if (
                    self._restarts_in_window >= 3
                    or self._state == ngproto.ST_LOCKOUT
                ):
                    return

    def operator_reset(self, step_fn=None):
        """Send operator_reset and wait up to 2.5 s for FAILSAFE/OPERATOR."""
        self.refresh()
        start_idx = len(self.transitions)
        self.bridge.send_fault("operator_reset")
        deadline = time.monotonic() + 2.5
        last_keepalive = time.monotonic()
        while True:
            self.refresh()
            for tr in self.transitions[start_idx:]:
                if (
                    tr.to_state == ngproto.ST_FAILSAFE
                    and tr.reason == ngproto.R_OPERATOR
                ):
                    return tr
            if time.monotonic() >= deadline:
                return None
            last_keepalive = self._poll_sleep(last_keepalive, step_fn=step_fn)

    def stop(self):
        """No-op for interface parity with FakeTarget."""
        return None
