"""HTTP + Server-Sent Events server for the NavGuard ground-control dashboard."""

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading

from host.bridge.qnx_bridge import QnxBridge
from host.dashboard.flight_loop import FAULT_NAMES, FlightLoop
from host.dev.fake_target import FakeTarget
from host.simulator.drone_sim import DroneSim

DASHBOARD_DIR = Path(__file__).resolve().parent

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


class _NavGuardHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler_cls, flight_loop, stop_event):
        self.flight_loop = flight_loop
        self.stop_event = stop_event
        super().__init__(server_address, handler_cls)

    def handle_error(self, request, client_address):
        _, exc, _ = sys.exc_info()
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            return
        detail = f"{type(exc).__name__}: {exc}" if exc is not None else "unknown error"
        print(f"HTTP error from {client_address}: {detail}", file=sys.stderr, flush=True)


class DashboardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):  # pragma: no cover - quiet server logs
        pass

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self, rel_path):
        target = (DASHBOARD_DIR / rel_path).resolve()
        if target.parent != DASHBOARD_DIR or not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        ctype = _CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream")
        body = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self._serve_static("index.html")
            return
        if path == "/events":
            self._serve_sse()
            return
        rel = path.lstrip("/")
        if rel in ("index.html", "style.css", "app.js"):
            self._serve_static(rel)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        content_len = int(self.headers.get("Content-Length", "0") or "0")
        if content_len > 0:
            self.rfile.read(min(content_len, 4096))

        if path == "/reset":
            self.server.flight_loop.operator_reset()
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path in ("/stress/on", "/stress/off"):
            enabled = path == "/stress/on"
            try:
                self.server.flight_loop.set_stress(enabled)
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "stress": enabled})
            return

        if path == "/suite":
            suite = self.server.flight_loop.start_suite()
            self._send_json(HTTPStatus.OK, {"ok": True, "suite": suite})
            return

        if path == "/suite/stop":
            suite = self.server.flight_loop.stop_suite()
            self._send_json(HTTPStatus.OK, {"ok": True, "suite": suite})
            return

        if path == "/lockout-drill":
            try:
                self.server.flight_loop.lockout_drill()
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path.startswith("/fault/"):
            name = path[len("/fault/") :]
            if name not in FAULT_NAMES:
                self._send_json(
                    HTTPStatus.NOT_FOUND,
                    {"error": f"unknown fault: {name}"},
                )
                return
            entry = self.server.flight_loop.trigger_fault(name)
            self._send_json(HTTPStatus.OK, {"ok": True, "fault": entry})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _serve_sse(self):
        self.close_connection = True
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            stop_event = self.server.stop_event
            loop = self.server.flight_loop
            while not stop_event.is_set():
                payload = json.dumps(loop.snapshot())
                chunk = f"data: {payload}\n\n".encode("utf-8")
                self.wfile.write(chunk)
                self.wfile.flush()
                stop_event.wait(0.1)
        except (
            BrokenPipeError,
            ConnectionAbortedError,
            ConnectionResetError,
            OSError,
        ):
            return


class DashboardServer:
    """Manages the target (optional stand-in), bridge, flight loop, and HTTP server."""

    def __init__(
        self,
        target_host="127.0.0.1",
        target_port=47910,
        http_host="127.0.0.1",
        http_port=8080,
        bridge_port=47911,
        stand_in=False,
        seed=7,
    ):
        self.target_host = target_host
        self.target_port = int(target_port)
        self.http_host = http_host
        self.http_port = int(http_port)
        self.bridge_port = int(bridge_port)
        self.stand_in = bool(stand_in)

        self.target = None
        self.bridge = None
        self.sim = DroneSim(seed=seed)
        self.sim.place(alt=10.0)
        self.flight_loop = None
        self._httpd = None
        self._http_thread = None
        self._stop_event = threading.Event()

    @property
    def port(self):
        if self._httpd is not None:
            return self._httpd.server_address[1]
        return self.http_port

    def start(self):
        self._stop_event.clear()
        t_host, t_port = self.target_host, self.target_port
        if self.stand_in:
            self.target = FakeTarget(bind_host="127.0.0.1", bind_port=t_port)
            self.target.start()
            t_host, t_port = self.target.bind_addr

        self.bridge = QnxBridge(
            target_host=t_host,
            target_port=t_port,
            bind_host="127.0.0.1" if self.stand_in else "0.0.0.0",
            listen_port=self.bridge_port,
        )
        self.bridge.start()

        self.flight_loop = FlightLoop(self.bridge, self.sim, rate_hz=50)
        self.flight_loop.start()

        self._httpd = _NavGuardHTTPServer(
            (self.http_host, self.http_port),
            DashboardHandler,
            self.flight_loop,
            self._stop_event,
        )
        self._http_thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="dashboard-http",
            daemon=True,
        )
        self._http_thread.start()

    def stop(self):
        self._stop_event.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._http_thread is not None:
            self._http_thread.join(timeout=1.0)
            self._http_thread = None
        if self.flight_loop is not None:
            self.flight_loop.stop()
            self.flight_loop = None
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        if self.target is not None:
            self.target.stop()
            self.target = None

    def is_alive(self):
        return (
            (self._http_thread is not None and self._http_thread.is_alive())
            or (self.flight_loop is not None and self.flight_loop.is_alive())
            or (self.bridge is not None and self.bridge.is_alive())
            or (self.target is not None and self.target.is_alive())
        )


def _parse_target(value):
    if ":" not in value:
        raise argparse.ArgumentTypeError("target must be host:port")
    host, port_str = value.rsplit(":", 1)
    return host, int(port_str)


def main(argv=None):
    parser = argparse.ArgumentParser(description="NavGuard ground-control dashboard")
    parser.add_argument(
        "--target",
        type=_parse_target,
        default=("127.0.0.1", 47910),
        help="QNX target host:port (default 127.0.0.1:47910)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="HTTP dashboard port (default 8080)",
    )
    parser.add_argument(
        "--stand-in",
        action="store_true",
        help="Start in-process DEV STAND-IN (not QNX) fake target on 127.0.0.1",
    )
    args = parser.parse_args(argv)

    target_host, target_port = args.target
    srv = DashboardServer(
        target_host=target_host,
        target_port=target_port,
        http_host="0.0.0.0",
        http_port=args.port,
        stand_in=args.stand_in,
    )
    srv.start()
    print(f"NavGuard dashboard listening on http://127.0.0.1:{srv.port}/", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
