"""PX4 SITL MAVLink v2 <-> NavGuard QnxBridge adapter (Python stdlib only)."""

import argparse
from collections import deque
import logging
import socket
import struct
import threading
import time

from host import ngproto
from host.bridge.qnx_bridge import QnxBridge
from host.sitl import mavlink_min

logger = logging.getLogger(__name__)

_MAV_MODE_FLAG_SAFETY_ARMED = 0x80
_TELEM_PERIOD_S = 0.020


def _clamp(value, lo, hi):
    return max(lo, min(hi, value))


def map_gps_quality(gps_raw):
    """Map MAVLink ``GPS_RAW_INT`` fields to NavGuard ``gps_quality`` (0..100)."""
    if not gps_raw:
        return 0
    fix_type = int(gps_raw.get("fix_type", 0))
    if fix_type < 3:
        return 0
    eph = float(gps_raw.get("eph", 0))
    return int(round(_clamp(100.0 - eph / 5.0, 0.0, 100.0)))


def map_flight_mode(heartbeat):
    """Map MAVLink ``HEARTBEAT`` armed bit to NavGuard ``flight_mode``."""
    if not heartbeat:
        return ngproto.MODE_GROUND
    base_mode = int(heartbeat.get("base_mode", 0))
    return ngproto.MODE_MISSION if (base_mode & _MAV_MODE_FLAG_SAFETY_ARMED) else ngproto.MODE_GROUND


def replay(path):
    """Yield raw UDP datagrams from a length-prefixed (u32 big-endian) capture."""
    with open(path, "rb") as f:
        while True:
            hdr = f.read(4)
            if not hdr:
                break
            if len(hdr) < 4:
                raise EOFError("truncated record length in replay file")
            (length,) = struct.unpack(">I", hdr)
            datagram = f.read(length)
            if len(datagram) < length:
                raise EOFError("truncated record payload in replay file")
            yield datagram


class Px4Adapter:
    """Bridges PX4 SITL MAVLink v2 UDP traffic with ``QnxBridge``."""

    def __init__(
        self,
        bridge,
        listen=("127.0.0.1", 14540),
        px4=("127.0.0.1", 14580),
        sysid=255,
        compid=190,
        telem_period_s=_TELEM_PERIOD_S,
    ):
        self.bridge = bridge
        self.listen_addr = (listen[0], int(listen[1]))
        self.px4_addr = (px4[0], int(px4[1]))
        self.sysid = int(sysid) & 0xFF
        self.compid = int(compid) & 0xFF
        self.telem_period_s = float(telem_period_s)

        self.target_sys = 1
        self.target_comp = 1

        self.latest_local_pos = None
        self.latest_gps = None
        self.latest_heartbeat = None
        self.logged_actions = deque(maxlen=200)

        self._tx_seq = 0
        self._last_telem_s = None
        self._decision_index = 0

        self._sock = None
        self._running = threading.Event()
        self._rx_thread = None
        self._tx_thread = None

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(self.listen_addr)
        sock.settimeout(0.2)
        self.listen_addr = sock.getsockname()
        self._sock = sock
        self._running.set()

        self._rx_thread = threading.Thread(
            target=self._rx_loop, name="px4-mavlink-rx", daemon=True
        )
        self._tx_thread = threading.Thread(
            target=self._decision_loop, name="px4-decision-tx", daemon=True
        )
        self._rx_thread.start()
        self._tx_thread.start()

    def stop(self):
        self._running.clear()
        cv = getattr(self.bridge, "_cv", None)
        if cv is not None:
            with cv:
                cv.notify_all()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._rx_thread is not None:
            self._rx_thread.join(2.0)
            self._rx_thread = None
        if self._tx_thread is not None:
            self._tx_thread.join(2.0)
            self._tx_thread = None

    def is_alive(self):
        return (self._rx_thread is not None and self._rx_thread.is_alive()) or (
            self._tx_thread is not None and self._tx_thread.is_alive()
        )

    def _rx_loop(self):
        while self._running.is_set():
            try:
                datagram, _addr = self._sock.recvfrom(65535)
            except (socket.timeout, ConnectionResetError):
                continue
            except OSError:
                break
            self.handle_datagram(datagram)

    def _decision_loop(self):
        cv = getattr(self.bridge, "_cv", None)
        while self._running.is_set():
            pending = []
            if cv is not None:
                with cv:
                    while (
                        self._running.is_set()
                        and self._decision_index >= len(self.bridge.decisions)
                    ):
                        cv.wait(0.1)
                    if self._decision_index < len(self.bridge.decisions):
                        pending = self.bridge.decisions[self._decision_index :]
                        self._decision_index = len(self.bridge.decisions)
            else:
                if self._decision_index < len(self.bridge.decisions):
                    pending = self.bridge.decisions[self._decision_index :]
                    self._decision_index = len(self.bridge.decisions)
                else:
                    time.sleep(0.02)

            for decision in pending:
                self.handle_decision(decision)

    def build_telemetry(self):
        """Build an ``ngproto.Telemetry`` from the latest MAVLink messages."""
        if self.latest_local_pos is None:
            return None
        pos = self.latest_local_pos
        gps_quality = map_gps_quality(self.latest_gps)
        # ponytail: note - nav_confidence is simplified to gps_quality
        nav_confidence = gps_quality
        return ngproto.Telemetry(
            pos_n=float(pos["x"]),
            pos_e=float(pos["y"]),
            pos_d=float(pos["z"]),
            vel_n=float(pos["vx"]),
            vel_e=float(pos["vy"]),
            vel_d=float(pos["vz"]),
            alt_m=float(-pos["z"]),
            gps_quality=gps_quality,
            nav_confidence=nav_confidence,
            estimator_health=ngproto.EST_OK,
            flight_mode=map_flight_mode(self.latest_heartbeat),
            status_flags=0,
        )

    def handle_datagram(self, datagram, now=None):
        """Parse one MAVLink UDP datagram and rate-limit telemetry to ``QnxBridge``."""
        now = time.monotonic() if now is None else float(now)
        frames = mavlink_min.parse_frames(datagram)
        for msgid, sysid, compid, payload in frames:
            if msgid == mavlink_min.MSG_LOCAL_POSITION_NED:
                self.latest_local_pos = payload
                self.target_sys = sysid
                self.target_comp = compid
            elif msgid == mavlink_min.MSG_GPS_RAW_INT:
                self.latest_gps = payload
            elif msgid == mavlink_min.MSG_HEARTBEAT:
                self.latest_heartbeat = payload
                self.target_sys = sysid
                self.target_comp = compid

        if self.latest_local_pos is None:
            return None

        if (
            self._last_telem_s is not None
            and (now - self._last_telem_s) < self.telem_period_s
        ):
            return None

        telem = self.build_telemetry()
        self.bridge.send_telemetry(telem)
        self._last_telem_s = now
        return telem

    def _send_px4(self, frame):
        if self._sock is None:
            return 0
        return self._sock.sendto(frame, self.px4_addr)

    def handle_decision(self, decision):
        """Translate a NavGuard ``Decision`` into a PX4 velocity setpoint or log it."""
        action = int(decision.action)
        if action in (ngproto.ACT_PASS, ngproto.ACT_CLAMP):
            vx = float(decision.vx)
            vy = float(decision.vy)
            vz = float(decision.vz)
            yaw_rate = float(decision.yaw_rate)
        elif action == ngproto.ACT_HOLD:
            vx = 0.0
            vy = 0.0
            vz = 0.0
            yaw_rate = 0.0
        else:
            if not self.logged_actions or self.logged_actions[-1] != action:
                msg = (
                    f"NavGuard decision action={ngproto.action_name(action)} "
                    f"reason={ngproto.reason_name(decision.reason)} not sent to PX4"
                )
                logger.warning(msg)
            self.logged_actions.append(action)
            return None

        time_boot_ms = (
            int(self.latest_local_pos["time_boot_ms"])
            if self.latest_local_pos is not None
            else int(time.monotonic() * 1000.0) & 0xFFFFFFFF
        )
        frame = mavlink_min.encode_velocity_setpoint(
            self._tx_seq,
            self.sysid,
            self.compid,
            self.target_sys,
            self.target_comp,
            time_boot_ms,
            vx,
            vy,
            vz,
            yaw_rate,
        )
        self._tx_seq = (self._tx_seq + 1) & 0xFF
        self._send_px4(frame)
        return frame


def _parse_host_port(value):
    if ":" not in value:
        raise argparse.ArgumentTypeError("expected host:port")
    host, port_str = value.rsplit(":", 1)
    return host, int(port_str)


def main(argv=None):
    parser = argparse.ArgumentParser(description="NavGuard PX4 SITL MAVLink v2 adapter")
    parser.add_argument(
        "--target",
        type=_parse_host_port,
        default=("127.0.0.1", 47910),
        help="QNX target host:port (default 127.0.0.1:47910)",
    )
    parser.add_argument(
        "--listen",
        type=_parse_host_port,
        default=("127.0.0.1", 14540),
        help="Local UDP listen host:port for PX4 MAVLink (default 127.0.0.1:14540)",
    )
    parser.add_argument(
        "--px4",
        type=_parse_host_port,
        default=("127.0.0.1", 14580),
        help="PX4 UDP destination host:port for setpoints (default 127.0.0.1:14580)",
    )
    parser.add_argument(
        "--replay",
        default=None,
        help="Optional path to recorded PX4 UDP capture file",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    bridge = QnxBridge(target_host=args.target[0], target_port=args.target[1])
    adapter = Px4Adapter(bridge, listen=args.listen, px4=args.px4)

    if args.replay:
        bridge.start()
        sent = 0
        try:
            for idx, datagram in enumerate(replay(args.replay)):
                if adapter.handle_datagram(datagram, now=idx * _TELEM_PERIOD_S) is not None:
                    sent += 1
        finally:
            bridge.stop()
        logger.info("Replayed %s, sent %d telemetry frames", args.replay, sent)
        return

    bridge.start()
    adapter.start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        adapter.stop()
        bridge.stop()


if __name__ == "__main__":
    main()
