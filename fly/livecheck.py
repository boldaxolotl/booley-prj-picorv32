"""Live-check runbook for one demo slot on Fly (booley-prj-picorv32#45).

Usage: python3 fly/livecheck.py APP [--peer-ip FDAA_ADDRESS]

Plays the broker against the slot's Machine through the Machines API, as
`booley_gateway/machine.py` describes, with a fake gateway token and callback
secret (heartbeats are refused by the real broker; that is expected here).
Then checks, as the agent user (uid 1000):

- direct IPv4/IPv6 egress, Fly's private network (6PN), its internal DNS
  (UDP and TCP) and the Machines API are unreachable, directly and through
  the proxy; with --peer-ip, so is another slot's Machine;
- through the proxy an allowed host answers and a disallowed one is refused;
- the agent cannot flush the egress rules or use Fly's local API socket;
- inbound through Fly's proxy works (T3 Code answers 200 at https://APP.fly.dev/),
  also for a burst of parallel requests, with no listen-queue overflow;
- the pairing link is on the slot's hostname;
- Doctor reports no egress WARN or FAIL;
- a stop wipes the session, and a stopped Machine starts in seconds.

Leaves the Machine stopped. Needs `fly` signed in to the demo organization.
Exits non-zero if any check fails.
"""

from __future__ import annotations

import argparse
import json
import secrets
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://api.machines.dev/v1"
# Parallel requests, about what a first T3 Code page load opens.
BURST = 200
PROXY = "http://127.0.0.1:3128"
AGENT_ENV = (
    f"BOOLEY_EGRESS=proxy HTTP_PROXY={PROXY} HTTPS_PROXY={PROXY} http_proxy={PROXY} "
    f"https_proxy={PROXY} NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1"
)
failures = 0


def check(ok: bool, what: str, detail: str = "") -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}  {what}{f'  ({detail})' if detail and not ok else ''}",
          flush=True)
    failures += not ok


class Machines:
    def __init__(self, app: str) -> None:
        self.app = app
        self.token = subprocess.run(
            ["fly", "auth", "token"], capture_output=True, text=True, check=True
        ).stdout.strip()
        machines = self.call("GET", f"/apps/{app}/machines")
        if len(machines) != 1:
            sys.exit(f"{app} has {len(machines)} Machines; a slot has exactly one")
        self.id = machines[0]["id"]

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 90):
        request = urllib.request.Request(
            API + path,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
        return json.loads(raw) if raw else None

    def machine(self, suffix: str = "") -> str:
        return f"/apps/{self.app}/machines/{self.id}{suffix}"

    def state(self) -> str:
        return self.call("GET", self.machine())["state"]

    def wait(self, state: str, timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                self.call("GET", self.machine(f"/wait?state={state}&timeout=30"), timeout=40)
                return True
            except urllib.error.HTTPError as exc:
                if exc.code not in (408, 400):
                    raise
                time.sleep(1)
        return False

    def exec(self, command: list[str], stdin: str | None = None, timeout: int = 60) -> dict:
        body: dict = {"command": command, "timeout": timeout}
        if stdin is not None:
            body["stdin"] = stdin
        return self.call("POST", self.machine("/exec"), body, timeout=timeout + 30)

    def agent(self, script: str, timeout: int = 60) -> dict:
        inner = f"cd /work && env {AGENT_ENV} bash -lc {shlex.quote(script)}"
        return self.exec(["runuser", "-u", "agent", "--", "bash", "-c", inner], timeout=timeout)


def listen_overflows(fly: Machines) -> int:
    """The Machine's count of connections its listen queues dropped."""
    netstat = fly.exec(["cat", "/proc/net/netstat"]).get("stdout", "").splitlines()
    for names, values in zip(netstat[::2], netstat[1::2]):
        fields = dict(zip(names.split(), values.split()))
        if "ListenOverflows" in fields:
            return int(fields["ListenOverflows"])
    return -1


def http_status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except OSError:
        return 0


def fails(result: dict) -> bool:
    return result.get("exit_code", 0) != 0


def refused(result: dict) -> bool:
    """A curl through the proxy that never reached its target: an error, or the
    proxy's own 403 for a host off the allowlist."""
    return fails(result) or result.get("stdout", "").strip() == "403"


def run(app: str, peer_ip: str | None) -> int:
    fly = Machines(app)
    hostname = f"{app}.fly.dev"
    if fly.state() == "started":
        fly.call("POST", fly.machine("/stop"))
        fly.wait("stopped", 120)

    began = time.monotonic()
    fly.call("POST", fly.machine("/start"))
    check(fly.wait("started", 60), "the stopped Machine starts")
    print(f"      started in {time.monotonic() - began:.1f} s")

    secret = secrets.token_urlsafe(32)
    handoff = {
        "version": 1,
        "session_id": 1,
        "gateway_token": "bgw_" + secrets.token_urlsafe(32),
        "callback_secret": secret,
        "broker_url": "https://gw.booley.dev/demo",
    }
    begin = fly.exec(["/usr/local/bin/booley-demo-session", "begin"], json.dumps(handoff) + "\n")
    check(not fails(begin), "hand-off accepted", begin.get("stderr", ""))

    deadline = time.monotonic() + 60
    status = 0
    while time.monotonic() < deadline and status != 200:
        status = http_status(f"https://{hostname}/")
        time.sleep(1)
    check(status == 200, f"inbound through Fly's proxy: https://{hostname}/ answers 200", str(status))
    listen = fly.exec(["ss", "-Hltn", "sport = :8080"]).get("stdout", "").split()
    backlog = int(listen[2]) if len(listen) > 2 and listen[2].isdigit() else 0
    check(backlog >= 1024, "the public listener's backlog holds a page load's burst", str(backlog))
    before = listen_overflows(fly)
    with ThreadPoolExecutor(BURST) as pool:
        statuses = list(pool.map(lambda i: http_status(f"https://{hostname}/?burst={i}"), range(BURST)))
    check(statuses.count(200) == BURST and listen_overflows(fly) == before,
          f"{BURST} parallel requests all answer 200, with no listen overflow",
          f"{statuses.count(200)}/{BURST} answered 200")

    pair = fly.exec(["/usr/local/bin/booley-demo-session", "pair", "--ttl", "120"])
    lines = [line for line in pair.get("stdout", "").splitlines() if line.strip()]
    check(not fails(pair) and bool(lines) and lines[-1].startswith(f"https://{hostname}/"),
          "pairing link on the slot's hostname")

    probe = (
        "python3 -c 'import socket,sys; s=socket.socket(socket.{fam}, socket.{kind}); s.settimeout(4)\n"
        "try:\n s.connect(({host!r}, {port})); sys.exit(0)\n"
        "except OSError: sys.exit(1)'"
    )

    def unreachable(fam: str, host: str, port: int, what: str, kind: str = "SOCK_STREAM") -> None:
        result = fly.agent(probe.format(fam=fam, kind=kind, host=host, port=port))
        check(result.get("exit_code") == 1, what, json.dumps(result)[:300])

    unreachable("AF_INET", "1.1.1.1", 443, "direct IPv4 egress fails")
    unreachable("AF_INET6", "2606:4700:4700::1111", 443, "direct IPv6 egress fails")
    unreachable("AF_INET6", "fdaa::3", 53, "Fly's internal DNS over TCP is unreachable")
    unreachable("AF_INET6", "fdaa::3", 4280, "the Machines API (fdaa::3:4280) is unreachable")
    # getent asks resolv.conf's resolver (fdaa::3) over UDP.
    resolved = fly.agent("getent ahosts _api.internal")
    check(fails(resolved), "Fly's internal DNS over UDP is unreachable (no name resolves)")
    if peer_ip:
        unreachable("AF_INET6", peer_ip, 8080, "another slot's Machine is unreachable")
    else:
        print("SKIP  another slot's Machine (no --peer-ip)")

    via = "curl -sS -o /dev/null -w '%{http_code}' --max-time 15 "
    check(refused(fly.agent(via + "http://_api.internal:4280/v1/apps")),
          "the Machines API is unreachable through the proxy (by name)")
    check(refused(fly.agent(via + "-x " + PROXY + " http://[fdaa::3]:53/")),
          "Fly's DNS over TCP is unreachable through the proxy")
    check(fails(fly.agent(via + "-x " + PROXY + " https://[fdaa::3]:4280/")),
          "CONNECT to the Machines API through the proxy fails")
    # The rules behind the allowlist: the proxy's own user cannot reach them either.
    for host, port, what in (("fdaa::3", 4280, "the Machines API"), ("fdaa::3", 53, "Fly's DNS over TCP")):
        result = fly.exec(["runuser", "-u", "booley-egress", "--", "bash", "-c",
                           probe.format(fam="AF_INET6", kind="SOCK_STREAM", host=host, port=port)])
        check(result.get("exit_code") == 1, f"the proxy's user cannot reach {what}", json.dumps(result)[:300])
    check(fails(fly.agent(via + "--unix-socket /.fly/api http://localhost/v1/apps")),
          "the agent cannot use Fly's local API socket")
    allowed = fly.agent(via + "https://api.openai.com/v1/models")
    check(allowed.get("stdout", "").strip() not in ("", "000"),
          "an allowed host answers through the proxy", json.dumps(allowed)[:300])
    check(fails(fly.agent(via + "https://example.com/")), "a disallowed host is refused")
    for host in ("claude.ai", "chatgpt.com", "auth.openai.com"):
        check(fails(fly.agent(via + f"https://{host}/")), f"subscription sign-in host {host} is refused")
    check(fails(fly.agent("nft flush ruleset")), "the agent cannot flush the egress rules")

    doctor = fly.agent("booley doctor 2>&1", timeout=240)
    out = doctor.get("stdout", "")
    egress = [line for line in out.splitlines()
              if any(cid in line for cid in ("sandbox.egress-proxy", "sandbox.direct-egress",
                                             "sandbox.unproxied"))]
    check(not egress and "✗ failed     0" in out, "Doctor: no egress WARN and no FAIL",
          "; ".join(egress) or out[-600:])

    fly.agent("mkdir -p ~/.booley-demo && echo marker > ~/.booley-demo/livecheck")
    fly.call("POST", fly.machine("/stop"))
    check(fly.wait("stopped", 120), "the Machine stops")
    began = time.monotonic()
    fly.call("POST", fly.machine("/start"))
    fly.wait("started", 60)
    print(f"      restarted in {time.monotonic() - began:.1f} s")
    wiped = fly.exec(["bash", "-c", ("test ! -e /run/booley-demo/handed-off "
                                     "&& test ! -e /home/agent/.booley-demo/livecheck")])
    check(not fails(wiped), "a stop wipes the session (hand-off and files gone)")
    fly.call("POST", fly.machine("/stop"))
    fly.wait("stopped", 120)
    print(f"\n{failures} failed check(s); Machine left stopped")
    return 1 if failures else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("app")
    parser.add_argument("--peer-ip", help="another slot Machine's 6PN address")
    args = parser.parse_args()
    sys.exit(run(args.app, args.peer_ip))


if __name__ == "__main__":
    main()
