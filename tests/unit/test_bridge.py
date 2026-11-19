"""M4 agent bridge (pure Python): loopback, token, main-thread queue, limits (RF-021, plan 14.3)."""

import json
import socket
import threading
import time
import unittest

import _paths  # noqa: F401
from motionbridge_core.bridge import (
    HOST,
    MAX_AUTH_FAILURES,
    MAX_LINE_BYTES,
    BridgeClient,
    BridgeServer,
    read_connection_file,
    write_connection_file,
)


class Host:
    """Stands in for Blender's main thread: pumps the queue in a loop and records the thread."""

    def __init__(self, server):
        self.server = server
        self.threads = set()
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self):
        while self.running:
            self.server.pump()
            time.sleep(0.005)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.running = False
        self.thread.join(2)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.host_thread_names = set()

        def executor(method, params):
            self.host_thread_names.add(threading.current_thread().name)
            self.calls.append((method, params))
            if params.get("fail"):
                raise ValueError("boom")
            return {"status": "ok", "echo": params}

        self.server = BridgeServer(executor, timeout=2.0).start()
        self.info = self.server.connection_info()

    def tearDown(self):
        self.server.stop()

    def test_listens_only_on_loopback_with_a_random_token(self):
        self.assertEqual(self.info["host"], HOST)
        self.assertEqual(self.server._server.server_address[0], "127.0.0.1")
        self.assertGreaterEqual(len(self.info["token"]), 40)
        other = BridgeServer(lambda m, p: None)
        try:
            self.assertNotEqual(other.token, self.server.token)
        finally:
            other.stop()

    def test_jobs_run_on_the_host_thread_not_on_network_threads(self):
        with Host(self.server) as host, BridgeClient(self.info) as client:
            resp = client.call("execute", {"command": {"x": 1}})
        self.assertTrue(resp["ok"], resp)
        self.assertEqual(resp["result"]["echo"], {"command": {"x": 1}})
        self.assertEqual(self.host_thread_names, {host.thread.name})

    def test_wrong_token_is_rejected_and_closes_the_connection(self):
        with Host(self.server), BridgeClient(dict(self.info, token="wrong")) as client:
            resp = client.call("ping")
            self.assertEqual(resp["error"]["code"], "UNAUTHORIZED")
            with self.assertRaises((ConnectionError, OSError)):
                client.call("ping")
        self.assertEqual(self.calls, [])

    def test_too_many_bad_tokens_stop_the_server(self):
        for _ in range(MAX_AUTH_FAILURES):
            with BridgeClient(dict(self.info, token="x")) as client:
                client.call("ping")
        for _ in range(100):
            if not self.server.alive:
                break
            time.sleep(0.02)
        self.assertFalse(self.server.alive)

    def test_timeout_when_the_host_is_busy(self):
        with BridgeClient(self.info) as client:  # nobody pumps
            resp = client.call("execute", {"command": {}})
        self.assertEqual(resp["error"]["code"], "TIMEOUT")
        self.server.pump()  # the cancelled job is skipped, not executed late
        self.assertEqual(self.calls, [])

    def test_errors_are_reported_and_the_server_survives(self):
        with Host(self.server), BridgeClient(self.info) as client:
            bad = client.call("execute", {"fail": True})
            self.assertEqual(bad["error"]["code"], "INTERNAL_ERROR")
            self.assertEqual(client.call("nonsense")["error"]["code"], "INVALID_REQUEST")
            self.assertTrue(client.call("ping")["ok"])
            status = client.call("status")["result"]
        self.assertEqual(status["audit"][-1]["status"], "INTERNAL_ERROR")
        self.assertNotIn("fail", json.dumps(status["audit"]))  # payloads are not logged

    def test_oversized_and_malformed_requests(self):
        with socket.create_connection((HOST, self.info["port"])) as sock:
            sock.sendall(b"{" + b" " * (MAX_LINE_BYTES + 10) + b"}\n")
            reply = sock.makefile("rb").readline()
        self.assertEqual(json.loads(reply)["error"]["code"], "PAYLOAD_TOO_LARGE")
        with socket.create_connection((HOST, self.info["port"])) as sock:
            sock.sendall(b'{"token": NaN}\n')
            reply = sock.makefile("rb").readline()
        self.assertEqual(json.loads(reply)["error"]["code"], "INVALID_REQUEST")

    def test_stop_releases_waiters_and_refuses_new_connections(self):
        port = self.info["port"]
        result = {}

        def waiting():
            with BridgeClient(self.info) as client:
                result["resp"] = client.call("execute", {"command": {}})

        t = threading.Thread(target=waiting)
        t.start()
        time.sleep(0.2)
        self.server.stop()
        t.join(3)
        self.assertEqual(result["resp"]["error"]["code"], "BRIDGE_STOPPED")
        with self.assertRaises(OSError):
            socket.create_connection((HOST, port), timeout=1)

    def test_connection_file_round_trip(self):
        import tempfile
        from pathlib import Path

        path = Path(tempfile.mkdtemp()) / "bridge.json"
        write_connection_file(path, self.info)
        self.assertEqual(read_connection_file(path)["port"], self.info["port"])
        write_connection_file(path, dict(self.info, host="0.0.0.0"))
        self.assertIsNone(read_connection_file(path))  # never connect anywhere but loopback


if __name__ == "__main__":
    unittest.main()
