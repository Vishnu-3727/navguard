"""UDP bridge between the host tools and the NavGuard safety island.

Sends TELEMETRY and PROPOSAL frames to ``target:47910``, receives
DECISION/STATUS frames on the local port (``47911`` by default), keeps the
latest decision/status for the dashboard, and offers the host-side fault
injections used by the fault runner: drop, delay, duplicate, reorder, bad
version, NaN/Inf and extreme proposals.

The bridge is a thin transport: it does not clamp, gate or judge. All safety
logic lives on the QNX side (or in the clearly-labelled dev stand-in).
"""

from collections import deque
from dataclasses import asdict
from itertools import islice
import socket
import threading
import time

from host import ngproto
from host.ngproto import Proposal


class BoundedHistory:
    """Fixed-capacity ring buffer addressed by monotonically increasing index."""

    def __init__(self, maxlen=2000):
        if int(maxlen) <= 0:
            raise ValueError("maxlen must be positive")
        self.maxlen = int(maxlen)
        self._buf = deque(maxlen=self.maxlen)
        self._total = 0
        self._lock = threading.Lock()

    @property
    def base(self):
        with self._lock:
            return self._total - len(self._buf)

    @property
    def buffered_count(self):
        with self._lock:
            return len(self._buf)

    def append(self, item):
        with self._lock:
            self._buf.append(item)
            self._total += 1

    def slice_from(self, start=0):
        with self._lock:
            base = self._total - len(self._buf)
            rel = max(0, int(start) - base)
            return list(islice(self._buf, rel, None))

    def __len__(self):
        with self._lock:
            return self._total

    def __bool__(self):
        with self._lock:
            return bool(self._buf)

    def __iter__(self):
        with self._lock:
            items = list(self._buf)
        return iter(items)

    def __reversed__(self):
        with self._lock:
            items = list(self._buf)
        return reversed(items)

    def __getitem__(self, key):
        with self._lock:
            base = self._total - len(self._buf)
            if isinstance(key, slice):
                start, stop, step = key.indices(self._total)
                if step == 1:
                    if start >= stop:
                        return []
                    rel_start = max(0, start - base)
                    rel_stop = max(0, stop - base)
                    return list(islice(self._buf, rel_start, rel_stop))
                indices = range(start, stop, step)
                return [self._buf[i - base] for i in indices if i >= base]
            idx = int(key)
            if idx < 0:
                idx += self._total
            rel = idx - base
            if rel < 0 or rel >= len(self._buf):
                raise IndexError("history index out of range")
            return self._buf[rel]


class QnxBridge:
    def __init__(self, target_host="127.0.0.1", target_port=47910,
                 bind_host="0.0.0.0", listen_port=47911, timeout=0.2,
                 history_limit=2000):
        self.target_addr = (socket.gethostbyname(target_host), int(target_port))
        self.bind_addr = (bind_host, int(listen_port))
        self.timeout = float(timeout)

        self._sock = None
        self._thread = None
        self._running = threading.Event()
        self._cv = threading.Condition(threading.RLock())
        self._seq_lock = threading.Lock()

        self.decisions = BoundedHistory(history_limit)
        self.statuses = BoundedHistory(history_limit)
        self.latest_decision = None
        self.latest_status = None
        self.decode_errors = 0

        self.t_us = 0
        self._telem_seq = 1
        self._prop_seq = 1
        self._fault_seq = 1

        self.last_telemetry_frame = None
        self.last_proposal_frame = None
        self.last_proposals = []

        self.injected = {
            "dropped": 0,
            "delayed": 0,
            "duplicated": 0,
            "reordered": 0,
            "bad_version": 0,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(self.bind_addr)
        sock.settimeout(self.timeout)
        self.bind_addr = sock.getsockname()
        self._sock = sock
        self._running.set()
        self._thread = threading.Thread(
            target=self._run, name="qnx-bridge", daemon=True
        )
        self._thread.start()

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

    def _run(self):
        while self._running.is_set():
            try:
                data, addr = self._sock.recvfrom(65535)
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                break
            self._dispatch(data, addr)

    def _dispatch(self, data, addr=None):
        # The receive socket is wildcard-bound in remote mode. Only the
        # configured target may send DECISION/STATUS frames; accepting any
        # source lets a forged frame drive the dashboard and fault runner.
        if addr is not None and addr[0] != self.target_addr[0]:
            return
        try:
            header, payload = ngproto.decode(data)
        except ngproto.NgError:
            with self._cv:
                self.decode_errors += 1
            return

        if header.msg_type == ngproto.MSG_DECISION:
            decision = ngproto.decode_decision(payload)
            with self._cv:
                self.decisions.append(decision)
                self.latest_decision = decision
                self._cv.notify_all()
        elif header.msg_type == ngproto.MSG_STATUS:
            text = payload.decode("utf-8", "replace")
            with self._cv:
                self.statuses.append(text)
                self.latest_status = text
                self._cv.notify_all()

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------

    @property
    def proposal_seq(self):
        return self._prop_seq

    @property
    def telemetry_seq(self):
        return self._telem_seq

    def _next_time(self, t_us):
        if t_us is None:
            self.t_us += 20_000
            return self.t_us
        self.t_us = max(self.t_us, int(t_us))
        return int(t_us)

    def send_frame(self, frame):
        sock = self._sock
        if sock is None:
            return 0
        try:
            return sock.sendto(frame, self.target_addr)
        except OSError:
            return 0

    def send_telemetry(self, telemetry, t_us=None, seq=None, send=True):
        with self._seq_lock:
            t_us = self._next_time(t_us)
            if seq is None:
                seq = self._telem_seq
            self._telem_seq = max(self._telem_seq, seq + 1)
            frame = ngproto.encode_telemetry(seq, t_us, telemetry)
            self.last_telemetry_frame = frame
            if send:
                self.send_frame(frame)
            return frame

    def send_fault(self, name, t_us=None, seq=None, send=True):
        """Encode and send a variable-length MSG_FAULT frame to the target."""
        with self._seq_lock:
            t_us = self._next_time(t_us)
            if seq is None:
                seq = self._fault_seq
            self._fault_seq = max(self._fault_seq, seq + 1)
            body = str(name).encode("utf-8")[:ngproto.MAX_PAYLOAD]
            frame = ngproto.encode_variable(ngproto.MSG_FAULT, seq, t_us, body)
            if send:
                self.send_frame(frame)
            return frame

    def send_stress(self, enabled):
        """Send cpu_stress_on or cpu_stress_off fault frame to the target."""
        return self.send_fault("cpu_stress_on" if enabled else "cpu_stress_off")

    def send_proposal(self, proposal, t_us=None, seq=None, send=True):
        with self._seq_lock:
            t_us = self._next_time(t_us)
            if seq is None:
                seq = self._prop_seq
            self._prop_seq = max(self._prop_seq, seq + 1)
            frame = ngproto.encode_proposal(seq, t_us, proposal)
            self.last_proposal_frame = frame
            self.last_proposals = (self.last_proposals + [frame])[-2:]
            if send:
                self.send_frame(frame)
            return frame

    # ------------------------------------------------------------------
    # Receiving helpers
    # ------------------------------------------------------------------

    def wait_decisions(self, count, timeout=2.0):
        """Wait until at least ``count`` decisions have been received."""
        count = int(count)
        deadline = time.monotonic() + float(timeout)
        with self._cv:
            while len(self.decisions) < count:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cv.wait(min(remaining, 0.1))
            return True

    def wait_decision(self, predicate=None, timeout=2.0, start=0):
        predicate = predicate or (lambda d: True)
        deadline = time.monotonic() + float(timeout)
        with self._cv:
            index = max(int(start), self.decisions.base)
            while True:
                if index < self.decisions.base:
                    index = self.decisions.base
                while index < len(self.decisions):
                    decision = self.decisions[index]
                    index += 1
                    if predicate(decision):
                        return decision
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cv.wait(min(remaining, 0.1))

    def wait_status(self, predicate=None, timeout=2.0, start=0):
        predicate = predicate or (lambda s: True)
        deadline = time.monotonic() + float(timeout)
        with self._cv:
            index = max(int(start), self.statuses.base)
            while True:
                if index < self.statuses.base:
                    index = self.statuses.base
                while index < len(self.statuses):
                    status = self.statuses[index]
                    index += 1
                    if predicate(status):
                        return status
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._cv.wait(min(remaining, 0.1))

    @property
    def state(self):
        """Latest state snapshot for the dashboard."""
        with self._cv:
            decision = self.latest_decision
            status = self.latest_status
            counts = {
                "decisions": len(self.decisions),
                "statuses": len(self.statuses),
                "decode_errors": self.decode_errors,
            }
        if decision is None:
            return {"state": None, "action": None, "reason": None,
                    "decision": None, "status": status, "counts": counts}
        return {
            "state": ngproto.state_name(decision.state),
            "action": ngproto.action_name(decision.action),
            "reason": ngproto.reason_name(decision.reason),
            "decision": asdict(decision),
            "status": status,
            "counts": counts,
        }

    # ------------------------------------------------------------------
    # Host-side fault injections
    # ------------------------------------------------------------------

    def inject_drop(self, frame=None):
        self.injected["dropped"] += 1
        return 0

    def inject_delay(self, frame=None, delay_s=0.1):
        if frame is None:
            frame = self.last_proposal_frame
        time.sleep(max(0.0, min(float(delay_s), 1.0)))
        if frame is not None:
            self.send_frame(frame)
        self.injected["delayed"] += 1
        return frame

    def inject_duplicate(self, frame=None):
        if frame is None:
            frame = self.last_proposal_frame
        if frame is not None:
            self.send_frame(frame)
            self.send_frame(frame)
        self.injected["duplicated"] += 1
        return frame

    def inject_reorder(self, older, newer):
        self.send_frame(newer)
        self.send_frame(older)
        self.injected["reordered"] += 1

    def inject_bad_version(self, frame=None):
        if frame is None:
            frame = self.last_proposal_frame
        if frame is None:
            return None
        bad = bytearray(frame)
        bad[2] = (ngproto.VERSION + 1) & 0xFF
        self.send_frame(bytes(bad))
        self.injected["bad_version"] += 1
        return bytes(bad)

    def inject_bad_crc(self, frame=None):
        if frame is None:
            frame = self.last_proposal_frame
        if frame is None:
            return None
        bad = bytearray(frame)
        bad[-1] ^= 0x01
        self.send_frame(bytes(bad))
        return bytes(bad)

    def inject_truncated(self):
        self.send_frame(b"\x00" * 10)

    def inject_nonfinite(self, t_us=None, field="vz"):
        proposal = Proposal(vx=1.0)
        setattr(proposal, field, float("nan"))
        return self.send_proposal(proposal, t_us=t_us)

    def inject_inf(self, t_us=None, field="vx"):
        proposal = Proposal(vx=1.0)
        setattr(proposal, field, float("inf"))
        return self.send_proposal(proposal, t_us=t_us)

    def inject_extreme(self, t_us=None):
        return self.send_proposal(Proposal(vx=50.0, vy=0.0), t_us=t_us)

    def apply_fault(self, kind, **kwargs):
        """Named host-side injection used by the dashboard and fault runner."""
        kind = kind.lower()
        if kind in ("drop", "dropped"):
            return self.inject_drop()
        if kind in ("delay", "delayed"):
            return self.inject_delay(delay_s=kwargs.get("delay_s", 0.1))
        if kind in ("duplicate", "dup"):
            return self.inject_duplicate()
        if kind in ("reorder", "reordered"):
            if len(self.last_proposals) < 2:
                return None
            self.inject_reorder(self.last_proposals[0], self.last_proposals[1])
            return None
        if kind in ("bad_version", "version"):
            return self.inject_bad_version()
        if kind in ("bad_crc", "crc"):
            return self.inject_bad_crc()
        if kind in ("truncated", "short"):
            return self.inject_truncated()
        if kind in ("nan", "nonfinite"):
            return self.inject_nonfinite(t_us=kwargs.get("t_us"))
        if kind in ("inf", "infinity"):
            return self.inject_inf(t_us=kwargs.get("t_us"))
        if kind in ("extreme", "overspeed"):
            return self.inject_extreme(t_us=kwargs.get("t_us"))
        raise ValueError(f"unknown fault injection: {kind}")
