"""Publish when the visitor last did something, for the activity reporter.

Runs as `agent`, because T3 Code's state is private to that user. Every few
seconds it takes the newest of:

- T3 Code's provider logs (written while a thread turn runs);
- T3 Code's terminal logs (terminal input is echoed into them);
- Booley's Sandbox activity heartbeat (MCP tool calls, Flows and Jobs).

and writes it, as epoch seconds, to /run/booley-demo/activity/last, which the
reporter (user booley-report) reads. Open browser tabs and page loads write
none of these. Only the time leaves this process, never file names or content.
"""

import os
import time
from pathlib import Path

T3_LOGS = Path.home() / ".t3" / "userdata" / "logs"
SOURCES = (T3_LOGS / "provider", T3_LOGS / "terminals")
BOOLEY_HEARTBEAT = Path("/tmp/booley_mcp_heartbeat")
OUT = Path("/run/booley-demo/activity/last")
INTERVAL_S = 5.0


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
    published = 0.0
    while True:
        latest = max([booley_heartbeat(), *(newest_mtime(root) for root in SOURCES)])
        # Never ahead of the clock: a future mtime must not buy idle time.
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
