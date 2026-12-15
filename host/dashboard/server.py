"""HTTP + Server-Sent Events server for the NavGuard ground-control dashboard."""

import argparse
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import urllib.parse

from host.bridge.qnx_bridge import QnxBridge
from host.dashboard.flight_loop import FAULT_NAMES, FlightLoop
from host.dev.fake_target import FakeTarget
from host.simulator.drone_sim import DroneSim

if getattr(sys, "frozen", False):
    DASHBOARD_DIR = Path(sys._MEIPASS) / "host" / "dashboard"  # type: ignore[attr-defined]
else:
    DASHBOARD_DIR = Path(__file__).resolve().parent

_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def _normalize_source(source):
    if not source:
        return None
    low = str(source).strip().lower()
    if low in ("dev-stand-in", "fake") or "stand-in" in low:
        return "dev-stand-in"
    if low == "qnx" or low.startswith("qnx-"):
        return source
    if low == "unknown-target":
        return "unknown-target"
    return source


def _prepare_snapshot(snap, target_label=None):
    snap["source"] = _normalize_source(snap.get("source"))
    if target_label:
        raw_addr = snap.get("target_addr")
        snap["target_addr"] = target_label
        snap["target_labeled"] = True
        if isinstance(raw_addr, str) and raw_addr:
            for ev in snap.get("events", ()):
                if isinstance(ev.get("text"), str) and raw_addr in ev["text"]:
                    ev["text"] = ev["text"].replace(raw_addr, target_label)
                if isinstance(ev.get("display"), str) and raw_addr in ev["display"]:
                    ev["display"] = ev["display"].replace(raw_addr, target_label)
    return snap


def _read_run_metadata(path, stat):
    start_time = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    first_uptime = None
    last_uptime = None
    try:
        with path.open("rb") as f:
            saw_first = False
            for _ in range(5):
                raw_line = f.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                obj = json.loads(line)
                if not saw_first:
                    saw_first = True
                    if obj.get("type") == "header":
                        if obj.get("start_time"):
                            start_time = obj["start_time"]
                        continue
                up = obj.get("uptime_ms")
                if isinstance(up, (int, float)):
                    first_uptime = up
                    break

            file_size = stat.st_size
            if file_size > 0:
                tail_size = min(file_size, 65536)
                while True:
                    f.seek(file_size - tail_size, 0)
                    data = f.read(tail_size).rstrip(b"\r\n \t")
                    if not data:
                        break
                    nl = data.rfind(b"\n")
                    if nl != -1 or tail_size >= file_size:
                        last_bytes = data[nl + 1 :] if nl != -1 else data
                        last_obj = json.loads(last_bytes.decode("utf-8", "replace"))
                        if last_obj.get("type") != "header":
                            up = last_obj.get("uptime_ms")
                            if isinstance(up, (int, float)):
                                last_uptime = up
                        break
                    tail_size = min(file_size, tail_size * 2)
    except (OSError, ValueError, TypeError):
        pass
    duration_s = (
        round(max(0.0, (last_uptime - first_uptime) / 1000.0), 1)
        if first_uptime is not None and last_uptime is not None
        else 0.0
    )
    return {
        "name": path.name,
        "start_time": start_time,
        "duration_s": duration_s,
        "size": stat.st_size,
    }


class _NavGuardHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address, handler_cls, flight_loop, stop_event, target_label=None):
        self.flight_loop = flight_loop
        self.stop_event = stop_event
        self.target_label = target_label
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

    def _list_runs(self):
        runs_dir = self.server.flight_loop.runs_dir
        if not runs_dir.is_dir():
            self._send_json(HTTPStatus.OK, {"runs": []})
            return
        files = sorted(
            (p for p in runs_dir.iterdir() if p.is_file() and p.suffix == ".jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        runs = [_read_run_metadata(path, path.stat()) for path in files]
        self._send_json(HTTPStatus.OK, {"runs": runs})

    def _serve_run(self, raw_name):
        name = urllib.parse.unquote(raw_name)
        if (
            not raw_name
            or not name
            or "/" in raw_name
            or "\\" in raw_name
            or "/" in name
            or "\\" in name
            or ".." in raw_name
            or ".." in name
            or name.startswith(".")
        ):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid run name"})
            return
        runs_dir = self.server.flight_loop.runs_dir.resolve()
        target = (runs_dir / name).resolve()
        if target.parent != runs_dir or target.suffix != ".jsonl":
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid run name"})
            return
        if not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "run not found"})
            return
        size = target.stat().st_size
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with target.open("rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/":
            self._serve_static("index.html")
            return
        if path == "/events":
            self._serve_sse()
            return
        if path == "/runs":
            self._list_runs()
            return
        if path.startswith("/runs/"):
            self._serve_run(path[len("/runs/") :])
            return
        rel = path.lstrip("/")
        if rel in ("index.html", "style.css", "app.js", "icon.png", "icon.ico"):
            self._serve_static(rel)
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self):
        host_header = (self.headers.get("Host") or "").strip()
        if not host_header:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
            return
        if host_header.startswith("["):
            end_bracket = host_header.find("]")
            host_name = host_header[1:end_bracket] if end_bracket != -1 else host_header
        else:
            host_name = host_header.rsplit(":", 1)[0]
        configured_host = str(self.server.server_address[0]).lower()
        # A wildcard bind has no single Host name to allowlist; a remote
        # browser sends the machine's real name, not the literal wildcard.
        if configured_host not in ("0.0.0.0", "::", ""):
            if host_name.lower() not in {"localhost", "127.0.0.1", configured_host}:
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
                return
        origin = self.headers.get("Origin")
        if origin is not None and origin.strip().lower() != f"http://{host_header}".lower():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "forbidden"})
            return

        path = self.path.split("?", 1)[0]
        raw_len = self.headers.get("Content-Length", "0") or "0"
        try:
            content_len = int(raw_len)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
            return
        if content_len < 0 or content_len > 4096:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length"})
            return
        if content_len > 0:
            # Bound the read so a client that declares a body but never sends
            # it cannot pin a handler thread forever.
            self.connection.settimeout(2.0)
            try:
                body = self.rfile.read(content_len)
            except OSError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "incomplete body"})
                return
            finally:
                self.connection.settimeout(None)
            if len(body) != content_len:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "incomplete body"})
                return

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

        if path == "/record/start":
            rec = self.server.flight_loop.start_recording()
            self._send_json(HTTPStatus.OK, {"ok": True, "recording": rec})
            return

        if path == "/record/stop":
            rec = self.server.flight_loop.stop_recording()
            self._send_json(HTTPStatus.OK, {"ok": True, "recording": rec})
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
            target_label = self.server.target_label
            while not stop_event.is_set():
                try:
                    snap = _prepare_snapshot(loop.snapshot(), target_label=target_label)
                    payload = json.dumps(snap)
                    chunk = f"data: {payload}\n\n".encode("utf-8")
                except Exception as exc:
                    print(f"SSE snapshot error: {exc}", file=sys.stderr)
                    try:
                        err_payload = json.dumps({"type": "error", "error": "snapshot_error"})
                        self.wfile.write(f"event: error\ndata: {err_payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    except (
                        BrokenPipeError,
                        ConnectionAbortedError,
                        ConnectionResetError,
                        OSError,
                    ):
                        return
                    stop_event.wait(0.1)
                    continue
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except (
                    BrokenPipeError,
                    ConnectionAbortedError,
                    ConnectionResetError,
                    OSError,
                ):
                    return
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
        runs_dir=None,
        target_label=None,
    ):
        self.target_host = target_host
        self.target_port = int(target_port)
        self.http_host = http_host
        self.http_port = int(http_port)
        self.bridge_port = int(bridge_port)
        self.stand_in = bool(stand_in)
        self.runs_dir = runs_dir
        self.target_label = target_label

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

        self.flight_loop = FlightLoop(
            self.bridge,
            self.sim,
            rate_hz=50,
            runs_dir=self.runs_dir,
            target=self.target,
        )
        self.flight_loop.start()

        self._httpd = _NavGuardHTTPServer(
            (self.http_host, self.http_port),
            DashboardHandler,
            self.flight_loop,
            self._stop_event,
            target_label=self.target_label,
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
        "--http-host",
        default="127.0.0.1",
        help="HTTP dashboard bind host (default 127.0.0.1)",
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
    parser.add_argument(
        "--target-label",
        default=None,
        help="Optional display label for the target (default: host:port)",
    )
    args = parser.parse_args(argv)

    target_host, target_port = args.target
    srv = DashboardServer(
        target_host=target_host,
        target_port=target_port,
        http_host=args.http_host,
        http_port=args.port,
        stand_in=args.stand_in,
        target_label=args.target_label,
    )
    srv.start()
    print(f"NavGuard dashboard listening on http://{srv.http_host}:{srv.port}/", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
