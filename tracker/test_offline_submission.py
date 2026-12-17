"""Fictional employer only. This test has no production route, credentials or live adapter."""
import hashlib
import http.client
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import TestCase


def encode(packet):
    return json.dumps(packet, sort_keys=True, separators=(",", ":")).encode()


def approval(packet):
    return hashlib.sha256(encode(packet)).hexdigest()


def send_once(path, packet, approved, port):
    """Persist intent before the loopback request; a lost response stays unresolved."""
    if approved != approval(packet):
        return "review again"
    with closing(sqlite3.connect(path)) as db:
        with db:
            created = db.execute("INSERT OR IGNORE INTO attempt VALUES (?, ?, ?, CURRENT_TIMESTAMP, NULL)",
                                 (packet["employer"], packet["requisition"], approved))
            if not created.rowcount:
                return "already attempted"
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=3)) as connection:
            connection.request("POST", "/fictional/apply", encode(packet))
            try:
                response = connection.getresponse()
                receipt = response.read().decode()
            except (OSError, http.client.HTTPException):
                return "verify"
            if response.status != 201 or not receipt:
                return "verify"
        with db:
            db.execute("UPDATE attempt SET receipt=? WHERE digest=?", (receipt, approved))
        return "recorded"


class OfflineSubmissionTests(TestCase):
    def test_duplicate_tabs_and_lost_response_across_restart(self):
        packet = {"employer": "Fictional Systems", "requisition": "EX-001",
                  "destination": "https://fictional.invalid/apply", "documents": ["example PDF"],
                  "answers": {"question": "example answer"}}
        approved = approval(packet)
        accepted = []
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(Path(tmp) / "attempts")) as db:
            path = Path(tmp) / "attempts"
            db.execute("""CREATE TABLE attempt (employer, requisition, digest, started, receipt,
                        PRIMARY KEY (employer, requisition))""")

            class Employer(BaseHTTPRequestHandler):
                def do_POST(self):
                    body = self.rfile.read(int(self.headers["Content-Length"]))
                    with closing(sqlite3.connect(path)) as remote:
                        intent = remote.execute("SELECT digest, receipt FROM attempt").fetchone()
                    accepted.append((self.path, body, intent, "DEMO-RECEIPT"))
                    self.connection.shutdown(socket.SHUT_RDWR)  # accepted, response lost

            with HTTPServer(("127.0.0.1", 0), Employer) as server:
                port = server.server_port
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    for key in packet:
                        self.assertEqual(send_once(path, {**packet, key: "changed"}, approved, port), "review again")
                    self.assertEqual(send_once(path, packet, approved, port), "verify")
                    self.assertIsNone(db.execute("SELECT receipt FROM attempt").fetchone()[0])
                    # A second listing can carry another URL for the same requisition.
                    other = {**packet, "destination": "https://other.invalid/job"}
                    self.assertEqual(send_once(path, other, approval(other), port), "already attempted")
                    replay = subprocess.check_output(
                        [sys.executable, "-c", "from test_offline_submission import send_once; "
                         f"print(send_once({str(path)!r}, {packet!r}, {approved!r}, {port}))"],
                        cwd=Path(__file__).parent, timeout=10)
                    self.assertEqual(replay.strip(), b"already attempted")
                    self.assertEqual(accepted, [("/fictional/apply", encode(packet), (approved, None), "DEMO-RECEIPT")])
                    with db:
                        db.execute("UPDATE attempt SET receipt=? WHERE digest=? AND receipt IS NULL",
                                   (accepted[0][3], approved))
                    self.assertEqual(send_once(path, packet, approved, port), "already attempted")
                    self.assertEqual(db.execute("SELECT receipt FROM attempt WHERE started IS NOT NULL").fetchall(),
                                     [("DEMO-RECEIPT",)])
                    self.assertEqual(len(accepted), 1)
                finally:
                    server.shutdown()
                    worker.join()
