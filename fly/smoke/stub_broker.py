"""A stand-in for the demo broker's heartbeat endpoint, for the smoke test.

The smoke test runs it inside the container as root, over HTTPS with a
throwaway certificate it adds to the trust store. It logs each heartbeat (the
Authorization header and the body) as one JSON line, and answers with a
session clock that warns of an idle stop and asks for a heartbeat every 2 s.

Usage: python3 stub_broker.py PORT CERT KEY LOG
"""

import json
import ssl
import sys
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, CERT, KEY, LOG = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode(errors="replace")
        with open(LOG, "a", encoding="utf-8") as log:
            record = {"path": self.path, "auth": self.headers.get("Authorization"), "body": body}
            log.write(json.dumps(record) + "\n")
        now = datetime.now(UTC)
        answer = {
            "version": 1,
            "now": stamp(now),
            "cap_at": stamp(now + timedelta(minutes=30)),
            "idle_at": stamp(now + timedelta(minutes=2)),
            "ends_at": stamp(now + timedelta(minutes=2)),
            "ends_by": "idle",
            "remaining_s": 120,
            "warning": "idle",
            "end_page_url": "https://gw.example/demo/ended/smoke",
            "heartbeat_interval_s": 2,
        }
        data = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args) -> None:
        pass


server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(CERT, KEY)
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
