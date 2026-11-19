"""Local agent bridge: a loopback TCP server whose jobs run on the host's main thread (M4).

Pure Python (no ``bpy``). The host (the Blender extension) creates a :class:`BridgeServer` with an
``executor(method, params)`` callable and calls :meth:`BridgeServer.pump` regularly from its main
thread (Blender: a ``bpy.app.timers`` function). Network threads never touch the scene: they parse,
authenticate and queue; the host thread executes and hands the result back (plan section 14.3).

Protocol: one JSON object per line (UTF-8), request ``{"id", "token", "method", "params"}``,
response ``{"id", "ok": true, "result"}`` or ``{"id", "ok": false, "error": {"code", "message"}}``.

Security: binds only to 127.0.0.1; a random per-session token compared in constant time; bounded
line size and queue; per-request timeout; repeated bad tokens shut the server down; requests are
data only (JSON commands), never code; an audit log keeps method/operation/status, not payloads.
"""

from __future__ import annotations

import collections
import hmac
import json
import os
import queue
import secrets
import socketserver
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .errors import MBError
from .schema import parse_json_strict

HOST = "127.0.0.1"
MAX_LINE_BYTES = 1024 * 1024
MAX_QUEUE = 32
DEFAULT_TIMEOUT_SECONDS = 60.0
MAX_AUTH_FAILURES = 20
QUEUED_METHODS = ("execute", "execute_batch", "capture")
LOCAL_METHODS = ("ping", "status")
PROTOCOL_VERSION = 1

Executor = Callable[[str, dict], Any]


def default_connection_file() -> Path:
    """Where the host publishes port + token for local clients (overridable for tests)."""
    override = os.environ.get("MOTIONBRIDGE_BRIDGE_FILE")
    return Path(override) if override else Path.home() / ".motionbridge" / "bridge.json"


def write_connection_file(path: Path, info: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(info, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def read_connection_file(path: Path | None = None) -> dict[str, Any] | None:
    path = path or default_connection_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("host") == HOST else None


@dataclass
class Job:
    method: str
    params: dict[str, Any]
    done: threading.Event = field(default_factory=threading.Event)
    result: Any = None
    error: dict[str, str] | None = None
    cancelled: bool = False
    started: bool = False


class _Handler(socketserver.StreamRequestHandler):
    server: "_TCPServer"

    def handle(self) -> None:  # one connection, many requests
        bridge = self.server.bridge
        while not bridge.stopping:
            try:
                line = self.rfile.readline(MAX_LINE_BYTES + 1)
            except OSError:
                return
            if not line:
                return
            if len(line) > MAX_LINE_BYTES:
                self._send({"id": None, "ok": False, "error": {"code": "PAYLOAD_TOO_LARGE",
                                                                "message": f"Requests are limited to {MAX_LINE_BYTES} bytes."}})
                return
            if not line.strip():
                continue
            response, keep = bridge.handle_line(line)
            self._send(response)
            if not keep:
                return

    def _send(self, response: dict[str, Any]) -> None:
        try:
            self.wfile.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()
        except OSError:
            pass


class _TCPServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False
    bridge: "BridgeServer"


class BridgeServer:
    def __init__(self, executor: Executor, *, port: int = 0, token: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT_SECONDS, max_queue: int = MAX_QUEUE) -> None:
        self.executor = executor
        self.token = token or secrets.token_urlsafe(32)
        self.timeout = timeout
        self.jobs: queue.Queue[Job] = queue.Queue(maxsize=max_queue)
        self.audit: collections.deque[dict[str, Any]] = collections.deque(maxlen=200)
        self.auth_failures = 0
        self.requests = 0
        self.stopping = False
        self.started_at = time.time()
        self._server = _TCPServer((HOST, port), _Handler)
        self._server.bridge = self
        self._thread = threading.Thread(target=self._server.serve_forever, name="motionbridge-bridge", daemon=True)

    # -- lifecycle -------------------------------------------------------------------------------
    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> "BridgeServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        if self.stopping:
            return
        self.stopping = True
        if self._thread.is_alive():  # shutdown() would wait forever if serve_forever never ran
            self._server.shutdown()
        self._server.server_close()
        while True:  # release everybody still waiting
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                break
            job.error = {"code": "BRIDGE_STOPPED", "message": "The agent bridge was stopped."}
            job.done.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)

    @property
    def alive(self) -> bool:
        return self._thread.is_alive() and not self.stopping

    def connection_info(self) -> dict[str, Any]:
        return {"host": HOST, "port": self.port, "token": self.token, "protocol": PROTOCOL_VERSION,
                "pid": os.getpid(), "started_at": round(self.started_at, 3)}

    def status(self) -> dict[str, Any]:
        return {"alive": self.alive, "port": self.port, "requests": self.requests, "queued": self.jobs.qsize(),
                "auth_failures": self.auth_failures, "audit": list(self.audit)[-20:]}

    # -- host thread -----------------------------------------------------------------------------
    def pump(self, max_jobs: int = 8) -> int:
        """Run queued jobs on the calling (host main) thread. Returns how many ran."""
        ran = 0
        while ran < max_jobs:
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                break
            if job.cancelled:
                continue
            job.started = True
            try:
                job.result = self.executor(job.method, job.params)
            except MBError as err:
                job.error = {"code": err.code, "message": err.message}
            except Exception as exc:  # noqa: BLE001 - reported to the client, the host keeps running
                job.error = {"code": "INTERNAL_ERROR", "message": f"{type(exc).__name__}: {exc}"}
            job.done.set()
            ran += 1
        return ran

    # -- network threads -------------------------------------------------------------------------
    def handle_line(self, line: bytes) -> tuple[dict[str, Any], bool]:
        """Parse, authenticate and answer one request line. Returns (response, keep_connection)."""
        try:
            request = parse_json_strict(line, MAX_LINE_BYTES)
        except MBError as err:
            return {"id": None, "ok": False, "error": {"code": "INVALID_REQUEST", "message": err.message}}, False
        if not isinstance(request, dict):
            return {"id": None, "ok": False, "error": {"code": "INVALID_REQUEST", "message": "Expected a JSON object."}}, False
        rid = request.get("id")
        rid = rid if isinstance(rid, (str, int)) and len(str(rid)) <= 64 else None
        token = request.get("token")
        if not isinstance(token, str) or not hmac.compare_digest(token.encode("utf-8"), self.token.encode("utf-8")):
            self.auth_failures += 1
            self._log("auth", None, "rejected")
            if self.auth_failures >= MAX_AUTH_FAILURES:
                threading.Thread(target=self.stop, daemon=True).start()
            return {"id": rid, "ok": False, "error": {"code": "UNAUTHORIZED", "message": "Missing or wrong token."}}, False
        method = request.get("method")
        params = request.get("params", {})
        if not isinstance(params, dict):
            return self._fail(rid, "INVALID_REQUEST", "params must be an object."), True
        self.requests += 1
        if method == "ping":
            return {"id": rid, "ok": True, "result": {"pong": True, "protocol": PROTOCOL_VERSION}}, True
        if method == "status":
            return {"id": rid, "ok": True, "result": self.status()}, True
        if method not in QUEUED_METHODS:
            return self._fail(rid, "INVALID_REQUEST", f"Unknown method {method!r}.",
                              {"methods": list(LOCAL_METHODS + QUEUED_METHODS)}), True
        job = Job(str(method), params)
        try:
            self.jobs.put_nowait(job)
        except queue.Full:
            self._log(method, params, "busy")
            return self._fail(rid, "BUSY", "Too many queued requests; retry shortly."), True
        if not job.done.wait(self.timeout):
            job.cancelled = True
            self._log(method, params, "timeout")
            return self._fail(rid, "TIMEOUT", f"Blender did not answer within {self.timeout:.0f} s "
                              "(busy, a modal dialog, or rendering)."), True
        if job.error is not None:
            self._log(method, params, job.error["code"])
            return {"id": rid, "ok": False, "error": job.error}, True
        self._log(method, params, _status_of(job.result))
        return {"id": rid, "ok": True, "result": job.result}, True

    def _fail(self, rid: Any, code: str, message: str, details: dict | None = None) -> dict[str, Any]:
        error: dict[str, Any] = {"code": code, "message": message}
        if details:
            error["details"] = details
        return {"id": rid, "ok": False, "error": error}

    def _log(self, method: Any, params: Any, status: str) -> None:
        operation = None
        if isinstance(params, dict):
            command = params.get("command")
            if isinstance(command, dict):
                operation = command.get("operation")
            elif isinstance(params.get("commands"), list):
                operation = f"batch[{len(params['commands'])}]"
        self.audit.append({"time": round(time.time(), 3), "method": str(method)[:32], "operation": operation,
                           "status": status})


def _status_of(result: Any) -> str:
    if isinstance(result, dict):
        return str(result.get("status", "ok"))
    if isinstance(result, list):
        return "ok" if all(isinstance(r, dict) and r.get("status") == "ok" for r in result) else "partial"
    return "ok"


class BridgeClient:
    """Minimal blocking client (used by the MCP sidecar, the CLI and the tests)."""

    def __init__(self, info: dict[str, Any], timeout: float = DEFAULT_TIMEOUT_SECONDS + 5) -> None:
        import socket

        if info.get("host") != HOST:
            raise MBError("FILE_ACCESS_DENIED", "The bridge only listens on 127.0.0.1.", {"host": info.get("host")})
        self.token = str(info["token"])
        self.sock = socket.create_connection((HOST, int(info["port"])), timeout=timeout)
        self.file = self.sock.makefile("rwb")
        self.counter = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.counter += 1
        request = {"id": self.counter, "token": self.token, "method": method, "params": params or {}}
        self.file.write((json.dumps(request) + "\n").encode("utf-8"))
        self.file.flush()
        line = self.file.readline(MAX_LINE_BYTES * 8)
        if not line:
            raise ConnectionError("The bridge closed the connection.")
        return json.loads(line)

    def close(self) -> None:
        try:
            self.file.close()
        finally:
            self.sock.close()

    def __enter__(self) -> "BridgeClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
