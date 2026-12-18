"""Check the HTTP boundary, durable storage and time-based maintenance."""

import json
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from app import Handler
from parking.controller import ParkingApp
from parking.store import SQLiteStore


class Integration(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite"
        self.now = 1800000000
        self.app = ParkingApp(SQLiteStore(self.path), lambda: self.now)

    def test_login_permissions_and_logout(self):
        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        http.app = self.app
        Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        client = HTTPConnection("127.0.0.1", http.server_port, timeout=5)
        self.addCleanup(client.close)
        headers = {"Content-Type": "application/json"}

        def submit(status, **data):
            client.request("POST", "/api", json.dumps(data), headers)
            response = client.getresponse()
            body = json.loads(response.read())
            self.assertEqual(response.status, status, body)
            if response.getheader("Set-Cookie"):
                headers["Cookie"] = response.getheader("Set-Cookie").split(";")[0]
            return body

        submit(401, action="view")
        submit(400, action="login", user="driver", password="wrong")
        submit(200, action="login", user="driver", password="Campus26!")
        result = submit(200, action="view")["result"]
        self.assertEqual(result["role"], "driver")
        self.assertNotIn("users", result)
        submit(400, action="account", user="driver2", mode="disable")
        self.app.execute("admin", "account", {"user": "driver", "mode": "assign", "role": "host"})
        submit(400, action="view")
        submit(200, action="logout")
        submit(401, action="view")

    def test_reopen_and_rollback(self):
        self.app.execute("driver", "register", {"plate": "901", "region": "JO", "kind": "car"})
        with self.assertRaises(RuntimeError), self.app.store.transaction(True) as state:
            state["vehicles"].clear()
            raise RuntimeError("Interrupted operation")
        reopened = ParkingApp(SQLiteStore(self.path))
        self.assertIn("JO/901", reopened.execute("driver", "view")["vehicles"])
        self.assertNotIn(b"Campus26!", self.path.read_bytes())

    def test_automatic_visit_retention(self):
        request = self.app.execute(
            "host",
            "visit",
            {
                "visitor": "Example Guest",
                "region": "JO",
                "plate": "220",
                "zones": "North",
                "start": self.now,
                "end": self.now + 60,
            },
        )
        self.app.execute(
            "permits", "decide", {"request": request, "decision": "approve", "reason": "Eligible"}
        )
        self.now += 90 * 86400 + 59
        self.app.retention_tick()
        self.assertIn(request, self.app.execute("host", "view")["requests"])
        self.now += 1
        self.app.retention_tick()
        self.assertFalse(self.app.execute("host", "view")["requests"])
        self.assertFalse(self.app.execute("host", "view")["permits"])
        with self.app.store.transaction() as state:
            self.assertNotIn("Example Guest", json.dumps(state))
            self.assertEqual(state["audit"][-1]["actor"], "retention_timer")
