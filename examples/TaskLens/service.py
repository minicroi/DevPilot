"""Local, deterministic asynchronous-task simulator. One database per run."""
import json
import sqlite3
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

FAULTS = ("clean", "validation", "duplicate", "stuck", "swallowed")
CONTRACT = """POST /tasks accepts {size: integer 1..100, fail: boolean}, with Idempotency-Key.
Invalid size yields 422. Valid requests yield 202 with id. Identical retries must return the same id.
GET /tasks/{id} returns 200 and state. First poll RUNNING, second poll SUCCEEDED
(or FAILED if fail=true). Terminal states remain stable. Unknown id yields 404.
GET /logs/{id} returns recorded worker events. The clock advances only on polls."""


def handle(db, fault, method, path, data, key):
    if method == "GET" and path == "/contract":
        return 200, {"contract": CONTRACT}
    if method == "POST" and path == "/tasks":
        if not isinstance(data, dict) or not key or type(data.get("fail")) is not bool:
            return 422, {"error": "invalid payload or key"}
        size = data.get("size")
        if type(size) is not int or (fault != "validation" and not 1 <= size <= 100):
            return 422, {"error": "invalid size"}
        old = db.execute("SELECT id FROM tasks WHERE k=?", (key,)).fetchone()
        if old and fault != "duplicate":
            return 202, {"id": old[0]}
        cur = db.execute("INSERT INTO tasks(k,fail,polls) VALUES(?,?,0)", (key, data["fail"]))
        return 202, {"id": cur.lastrowid}
    parts = path.strip("/").split("/")
    if method == "GET" and len(parts) == 2 and parts[1].isdigit() and len(parts[1]) < 19:
        row = db.execute("SELECT fail,polls FROM tasks WHERE id=?", (parts[1],)).fetchone()
        if row:
            fail, polls = row
            if parts[0] == "logs":
                events = ["accepted"]
                if polls:
                    events.append("started")
                if polls >= 2 and fault != "stuck":
                    events.append("worker_error" if fail else "completed")
                return 200, {"events": events}
            if parts[0] == "tasks":
                db.execute("UPDATE tasks SET polls=polls+1 WHERE id=?", (parts[1],))
                state = "RUNNING"
                if polls >= 1 and fault != "stuck":
                    state = "FAILED" if fail and fault != "swallowed" else "SUCCEEDED"
                return 200, {"state": state}
    return 404, {"error": "not found"}


@contextmanager
def server(path, fault):
    # Transport replay is independent of the application-level idempotency key.
    lock = threading.Lock()
    db = sqlite3.connect(path, check_same_thread=False)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,k TEXT,fail INTEGER,polls INTEGER);
    CREATE TABLE IF NOT EXISTS replies(token TEXT PRIMARY KEY,reply TEXT);
    """)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            token = self.headers.get("X-Step")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 4096:
                    raise ValueError()
                body = json.loads(self.rfile.read(length) or b"{}")
                with lock, db:
                    cached = db.execute("SELECT reply FROM replies WHERE token=?", (token,)).fetchone()
                    if cached:
                        status, result = json.loads(cached[0])
                    else:
                        status, result = handle(db, fault, self.command, urlsplit(self.path).path,
                                                body, self.headers.get("Idempotency-Key"))
                        if token:
                            db.execute("INSERT INTO replies VALUES(?,?)", (token, json.dumps([status, result])))
            except ValueError:
                status, result = 400, {"error": "invalid request"}
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(result).encode())

        do_POST = do_GET

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": .03}, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % httpd.server_port
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()
        db.close()
