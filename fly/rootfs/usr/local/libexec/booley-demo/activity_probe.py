"""Publish when the visitor last did something, for the activity reporter.

Runs as `agent`, because T3 Code's state is private to that user. Every few
seconds it takes the newest of:

- the visitor's own input, read from T3 Code's server trace: keystrokes sent
  to a terminal (`ws.rpc.terminal.write`) and chat or thread commands
  (`ws.rpc.orchestration.dispatchCommand`);
- T3 Code's provider logs (written while a thread turn runs);
- Booley's Sandbox activity heartbeat (MCP tool calls, Flows and Jobs).

and writes it, as epoch seconds, to /run/booley-demo/activity/last, which the
reporter (user booley-report) reads. Open browser tabs, page loads and
terminal output write none of these: T3 Code's client presence ping fires on
a timer, so it is not read. Only the time leaves this process, never file
names or content.
"""

import json
import os
import time
from pathlib import Path

T3_LOGS = Path.home() / ".t3" / "userdata" / "logs"
PROVIDER_LOGS = T3_LOGS / "provider"
SERVER_TRACE = T3_LOGS / "server.trace.ndjson"
VISITOR_SPANS = (b'"name":"ws.rpc.terminal.write"', b'"name":"ws.rpc.orchestration.dispatchCommand"')
BOOLEY_HEARTBEAT = Path("/tmp/booley_mcp_heartbeat")
OUT = Path("/run/booley-demo/activity/last")
INTERVAL_S = 5.0


class TraceTail:
    """Read the spans T3 Code appended since the last call, across rotation."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.inode: int | None = None
        self.offset = 0
        self.partial = b""

    def newest_visitor_span(self) -> float:
        try:
            with self.path.open("rb") as trace:
                inode = os.fstat(trace.fileno()).st_ino
                size = os.fstat(trace.fileno()).st_size
                if inode != self.inode or size < self.offset:
                    # A new file after rotation: read it from the start.
                    self.inode, self.offset, self.partial = inode, 0, b""
                trace.seek(self.offset)
                chunk = trace.read()
        except OSError:
            return 0.0
        self.offset += len(chunk)
        lines = (self.partial + chunk).split(b"\n")
        self.partial = lines.pop()
        newest = 0.0
        for line in lines:
            if not any(span in line for span in VISITOR_SPANS):
                continue
            try:
                started = int(json.loads(line)["startTimeUnixNano"]) / 1e9
            except (ValueError, KeyError, TypeError):
                continue
            newest = max(newest, started)
        return newest


def newest_mtime(root: Path) -> float:
    newest = 0.0
    for directory, _dirs, files in os.walk(root):
        for name in files:
            try:
                newest = max(newest, os.stat(os.path.join(directory, name)).st_mtime)
            except OSError:
                continue
    return newest


def booley_heartbeat() -> float:
    try:
        return float(BOOLEY_HEARTBEAT.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return 0.0


def publish(epoch: float) -> None:
    tmp = OUT.with_name(".last.tmp")
    tmp.write_text(f"{epoch:.0f}\n", encoding="ascii")
    tmp.replace(OUT)


def main() -> None:
    trace = TraceTail(SERVER_TRACE)
    published = 0.0
    while True:
        latest = max(booley_heartbeat(), newest_mtime(PROVIDER_LOGS), trace.newest_visitor_span())
        # Never ahead of the clock: a future time must not buy idle time.
        latest = min(latest, time.time())
        if latest > published:
            try:
                publish(latest)
                published = latest
            except OSError:
                pass
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    main()
