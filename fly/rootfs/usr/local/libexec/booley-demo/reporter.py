"""The demo Machine's activity reporter and session clock page.

Runs as booley-report, the only user that can read the broker's callback
secret (/run/booley-demo/reporter.json, written by `booley-demo-session begin`).

Every heartbeat interval it posts to the broker, through the in-Machine egress
proxy, as `booley_gateway/machine.py` describes:

    {"version": 1, "session_id", "last_activity_at", "job_running"}

- last_activity_at: from /run/booley-demo/activity/last (activity_probe.py).
- job_running: whether a Booley Job or Flow process runs (seen in /proc).

It only reports: the broker decides idle and cap. It keeps the latest clock
answer and serves it on 127.0.0.1:3790 as a page the visitor opens in T3
Code's preview panel (`/`) and as JSON (`/clock.json`). It also writes the
fields the visitor's T3 Code page needs to notice the session's end
(booley-demo-session-end.js) to PUBLIC_CLOCK. T3 Code serves that file to
anyone who knows the slot's hostname, so nothing else goes in it.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONFIG = Path("/run/booley-demo/reporter.json")
ACTIVITY = Path("/run/booley-demo/activity/last")
PUBLIC_CLOCK = Path("/run/booley-demo/public/clock.json")
PUBLIC_FIELDS = ("end_page_url", "ends_by", "remaining_s", "received_at")
PAGE = Path(__file__).with_name("clock.html")
HEARTBEAT_PATH = "/heartbeat"
DEFAULT_INTERVAL_S = 30
PAGE_PORT = int(os.environ.get("BOOLEY_DEMO_CLOCK_PORT", "3790"))
# A Booley Job or Flow: any process the MCP server started (its endpoints run
# as children), a detached Job's worker, or the CLI running work.
MCP_SERVER_MODULE = "booley.mcp.server"
JOB_MARKERS = ("booley.harness.standalone_worker",)
JOB_COMMANDS = {"flow", "measure", "coverage"}

clock_lock = threading.Lock()
clock: dict = {"status": "starting"}


def log(message: str) -> None:
    print(f"booley-demo-reporter: {message}", file=sys.stderr, flush=True)


def last_activity_at() -> str | None:
    try:
        epoch = float(ACTIVITY.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None
    return datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_job(argv: list[str]) -> bool:
    if any(marker in arg for arg in argv for marker in JOB_MARKERS):
        return True
    for i, arg in enumerate(argv[:3]):
        if os.path.basename(arg) == "booley" or arg == "booley.harness.booley":
            rest = [a for a in argv[i + 1 :] if not a.startswith("-")]
            return bool(rest) and rest[0] in JOB_COMMANDS
    return False


def process_table() -> dict[int, tuple[int, list[str]]]:
    """Map each pid to its parent pid and argv, from /proc."""
    table = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
            stat = Path(f"/proc/{pid}/stat").read_text(errors="replace")
        except OSError:
            continue
        # The command name in parentheses may hold spaces; the ppid follows it.
        ppid = int(stat.rsplit(")", 1)[1].split()[1])
        table[int(pid)] = (ppid, raw.rstrip(b"\0").decode(errors="replace").split("\0"))
    return table


def under_mcp_server(pid: int, table: dict[int, tuple[int, list[str]]]) -> bool:
    seen = set()
    parent = table[pid][0]
    while parent in table and parent not in seen:
        seen.add(parent)
        if MCP_SERVER_MODULE in table[parent][1]:
            return True
        parent = table[parent][0]
    return False


def job_running() -> bool:
    table = process_table()
    return any(is_job(argv) or under_mcp_server(pid, table) for pid, (_ppid, argv) in table.items())


def post(config: dict, body: dict) -> tuple[int, dict | None]:
    request = urllib.request.Request(
        config["broker_url"] + HEARTBEAT_PATH,
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {config['callback_secret']}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read(16384) or b"null")
    except urllib.error.HTTPError as exc:
        return exc.code, None


def publish(answer: dict) -> None:
    """Write the clock's PUBLIC_FIELDS for the visitor's page, atomically."""
    tmp = PUBLIC_CLOCK.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({key: answer.get(key) for key in PUBLIC_FIELDS}))
        tmp.replace(PUBLIC_CLOCK)
    except OSError as exc:
        log(f"public clock not written: {type(exc).__name__}")


def heartbeat_loop(config: dict) -> None:
    interval = DEFAULT_INTERVAL_S
    while True:
        body = {
            "version": 1,
            "session_id": config["session_id"],
            "last_activity_at": last_activity_at(),
            "job_running": job_running(),
        }
        try:
            status, answer = post(config, body)
        except (OSError, ValueError) as exc:
            log(f"heartbeat failed: {type(exc).__name__}")
            status, answer = 0, None
        if status == 200 and isinstance(answer, dict):
            with clock_lock:
                clock.clear()
                clock.update(answer, status="live", received_at=time.time())
            publish(clock)
            reported = answer.get("heartbeat_interval_s")
            if isinstance(reported, int) and 1 <= reported <= 300:
                interval = reported
        elif status:
            log(f"heartbeat answered {status}")
        time.sleep(interval)


class ClockHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/clock.json":
            with clock_lock:
                body = json.dumps(clock).encode()
            self._send(200, "application/json", body)
        elif self.path in ("/", "/index.html"):
            self._send(200, "text/html; charset=utf-8", PAGE.read_bytes())
        else:
            self._send(404, "text/plain", b"not found\n")

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


def main() -> None:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    server = ThreadingHTTPServer(("127.0.0.1", PAGE_PORT), ClockHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f"reporting for session {config['session_id']}; clock on 127.0.0.1:{PAGE_PORT}")
    heartbeat_loop(config)


if __name__ == "__main__":
    main()
