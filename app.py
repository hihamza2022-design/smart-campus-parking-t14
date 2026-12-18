"""Start the local teaching prototype with python3 app.py."""

import argparse
import json
import secrets
import time
import webbrowser
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread

from parking.controller import ParkingApp
from parking.models import RuleError, field, require
from parking.store import SQLiteStore

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
sessions = {}
lock = Lock()


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, data, mime="application/json", cookie=None):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        if cookie is not None:
            self.send_header("Set-Cookie", f"sid={cookie}; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path not in ASSETS:
            return self.respond(404, {})
        filename, mime = ASSETS[self.path]
        self.respond(200, (ROOT / "web" / filename).read_bytes(), mime)

    def do_POST(self):
        try:
            require(
                self.path == "/api" and self.headers.get_content_type() == "application/json",
                "Invalid request.",
            )
            size = int(self.headers.get("Content-Length", 0))
            require(0 < size < 12000, "Invalid message length.")
            data = json.loads(self.rfile.read(size))
            require(isinstance(data, dict), "Expected a JSON object.")
            action = field(data, "action")
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            token = cookie["sid"].value if "sid" in cookie else ""
            app = self.server.app
            if action == "login":
                name = field(data, "user")
                require(
                    app.store.authenticate(name, field(data, "password")), "Check account and password."
                )
                with app.store.transaction() as state:
                    revision = state["users"][name].get("revision", 0)
                new_token = secrets.token_urlsafe(32)
                with lock:
                    sessions.pop(token, None)
                    sessions[new_token] = (name, revision, time.time() + 3600)
                return self.respond(200, {}, cookie=new_token)
            with lock:
                session = sessions.get(token)
                if action == "logout" or (session and session[2] < time.time()):
                    sessions.pop(token, None)
                    session = None
            if action == "logout":
                return self.respond(200, {}, cookie="")
            if not session:
                return self.respond(HTTPStatus.UNAUTHORIZED, {"error": "Sign in to continue."})
            value = app.execute(session[0], action, data, session[1])
            self.respond(200, {"result": value})
        except (ValueError, TypeError) as error:
            message = str(error) if isinstance(error, RuleError) else "Invalid input."
            self.respond(400, {"error": message})

    def log_message(self, *args):
        pass


def maintain(app, stop):
    while not stop.wait(60):
        app.retention_tick()
        with lock:
            for token, session in list(sessions.items()):
                if session[2] <= time.time():
                    sessions.pop(token, None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(ROOT / "campus.sqlite"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true")
    options = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", options.port), Handler)
    server.app = ParkingApp(SQLiteStore(options.db))
    server.app.retention_tick()
    stop = Event()
    Thread(target=maintain, args=(server.app, stop), daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    print("Campus Parking is available at", url, flush=True)
    if options.open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        stop.set()
        server.server_close()
