"""Smoke test of the Fly demo image in plain Docker (seam 2 of booley#5937).

Usage: python3 fly/smoke/smoke.py IMAGE

Needs Docker and internet access (the proxy check reaches api.openai.com).
Boots IMAGE with CAP_NET_ADMIN (Fly gives a Machine's root that by default),
plays the broker's part (hand-off, readiness, pairing), and checks as the
agent user (uid 1000) that:

- direct IPv4 and IPv6 egress fail; through the proxy an allowed host
  answers and a disallowed host is refused; `nft flush ruleset` fails;
- T3 Code answers HTTP 200, the Project is registered by name, and the
  pairing link signs a browser in once, and only with its token;
- no pairing token, gateway token or callback secret reaches the container's
  stdout or stderr;
- Doctor reports no egress WARN or FAIL and needs no unproxied waiver;
- against a stub broker, heartbeats arrive with the callback secret, reflect
  a simulated thread turn and a running Job, and stop when the reporter is
  killed; the clock page shows the broker's clock, and T3 Code's page can
  read when the session ends.

Exits non-zero on the first failed check and removes the container.
"""

from __future__ import annotations

import json
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

CONTAINER = f"booley-demo-smoke-{secrets.token_hex(4)}"
PUBLIC_URL = "https://slot.example"
PROXY = "http://127.0.0.1:3128"
STUB_PORT = 8443
# The broker waits 60 s for the slot to answer; the whole start must fit.
START_BUDGET_S = 45
STUB_LOG = "/tmp/stub-broker.jsonl"
HERE = Path(__file__).resolve().parent
AGENT_ENV = [
    "BOOLEY_EGRESS=proxy",
    f"HTTP_PROXY={PROXY}",
    f"HTTPS_PROXY={PROXY}",
    f"http_proxy={PROXY}",
    f"https_proxy={PROXY}",
    "NO_PROXY=localhost,127.0.0.1",
    "no_proxy=localhost,127.0.0.1",
]
EGRESS_CHECK_IDS = ("sandbox.egress-proxy", "sandbox.direct-egress", "sandbox.unproxied")

failures = 0


def check(ok: bool, what: str, detail: str = "") -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}  {what}{f'  ({detail})' if detail and not ok else ''}")
    if not ok:
        failures += 1


def run(*args: str, stdin: str | None = None, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        list(args), input=stdin, capture_output=True, text=True, timeout=timeout, check=False
    )


def as_agent(script: str, timeout: float = 120) -> subprocess.CompletedProcess:
    env = [arg for pair in AGENT_ENV for arg in ("-e", pair)]
    return run(
        "docker", "exec", "-u", "agent", "-w", "/work", *env, CONTAINER, "bash", "-lc", script,
        timeout=timeout,
    )


def as_root(*argv: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    flags = ["-i"] if stdin is not None else []
    return run("docker", "exec", *flags, "-u", "0", CONTAINER, *argv, stdin=stdin)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def http(method: str, url: str, body: dict | None = None) -> tuple[int, dict, str]:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, _lower(response.headers), response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, _lower(exc.headers), exc.read().decode()


def _lower(headers) -> dict:
    return {key.lower(): value for key, value in headers.items()}


def handoff(version: int = 1) -> tuple[str, dict]:
    doc = {
        "version": version,
        "session_id": 7,
        "gateway_token": "bgw_" + secrets.token_urlsafe(32),
        "callback_secret": secrets.token_urlsafe(32),
        "broker_url": f"https://localhost:{STUB_PORT}/demo",
    }
    return json.dumps(doc) + "\n", doc


def start_stub_broker() -> None:
    """Run stub_broker.py in the container on https://localhost:STUB_PORT, trusted."""
    script = (HERE / "stub_broker.py").read_text(encoding="utf-8")
    setup = (
        "set -e; cd /tmp; cat > stub_broker.py; "
        "openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 1 "
        "-subj /CN=localhost -addext subjectAltName=DNS:localhost "
        "-keyout stub.key -out stub.crt 2>/dev/null; "
        "cat stub.crt >> /etc/ssl/certs/ca-certificates.crt; "
        f"nohup python3 stub_broker.py {STUB_PORT} stub.crt stub.key {STUB_LOG} "
        ">/dev/null 2>&1 &"
    )
    result = as_root("bash", "-c", setup, stdin=script)
    check(result.returncode == 0, "stub broker starts", result.stderr)


def heartbeats() -> list[dict]:
    raw = as_root("cat", STUB_LOG).stdout
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def wait_heartbeat(predicate, timeout: float = 25) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for record in reversed(heartbeats()):
            body = json.loads(record["body"])
            if predicate(body):
                return body
        time.sleep(1)
    return None


def reporter_checks(doc: dict, base: str) -> None:
    first = wait_heartbeat(lambda body: True)
    records = heartbeats()
    check(first is not None, "heartbeats reach the broker")
    check(bool(records) and all(r["auth"] == f"Bearer {doc['callback_secret']}" for r in records),
          "every heartbeat carries the callback secret")
    check(bool(records) and all(r["path"] == "/demo/heartbeat" for r in records),
          "heartbeats go to the broker's heartbeat path")
    check(first is not None and first.get("version") == 1 and first.get("session_id") == 7,
          "heartbeat names the session", str(first))

    # A thread turn writes T3 Code's provider log.
    turn_at = time.time()
    as_agent("mkdir -p ~/.t3/userdata/logs/provider && echo turn >> ~/.t3/userdata/logs/provider/smoke.log")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(turn_at - 1))
    seen = wait_heartbeat(lambda body: (body.get("last_activity_at") or "") >= stamp)
    check(seen is not None, "a thread turn shows in last_activity_at")

    # Terminal output alone (a `watch` left running) is not the visitor.
    time.sleep(2)
    output_at = time.time()
    as_agent("mkdir -p ~/.t3/userdata/logs/terminals && echo out >> ~/.t3/userdata/logs/terminals/smoke.log")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(output_at))
    time.sleep(12)
    latest = _last_body().get("last_activity_at") or ""
    check(bool(latest) and latest < stamp, "terminal output alone is no activity", latest)

    # Keystrokes in a terminal reach T3 Code as ws.rpc.terminal.write spans.
    span = json.dumps({"type": "effect-span", "name": "ws.rpc.terminal.write",
                       "startTimeUnixNano": str(time.time_ns())}, separators=(",", ":"))
    as_agent(f"echo '{span}' >> ~/.t3/userdata/logs/server.trace.ndjson")
    seen = wait_heartbeat(lambda body: (body.get("last_activity_at") or "") >= stamp)
    check(seen is not None, "terminal input shows in last_activity_at")

    check(_last_job_state() is False, "an idle MCP server is no Job")
    jobs = (
        (("nohup python3 -c 'import time; time.sleep(300)' booley.harness.standalone_worker"
          " >/dev/null 2>&1 &"), "booley.harness.standalone_worker", "a detached Job"),
        (("nohup python3 -c 'import subprocess; subprocess.run([\"sleep\", \"300\"])'"
          " booley.mcp.server >/dev/null 2>&1 &"), "booley.mcp.server", "an MCP endpoint run"),
    )
    for start, marker, what in jobs:
        as_agent(start)
        check(wait_heartbeat(lambda body: body.get("job_running") is True) is not None,
              f"{what} shows as job_running")
        as_agent(f"pkill -f '^python3 -c .* {marker}$'; pkill -x sleep")
        time.sleep(6)
        check(_last_job_state() is False, f"job_running clears when {what} ends")

    clock = as_agent("curl -sS --max-time 5 http://127.0.0.1:3790/clock.json")
    try:
        answer = json.loads(clock.stdout)
    except json.JSONDecodeError:
        answer = {}
    check(answer.get("status") == "live" and answer.get("warning") == "idle"
          and answer.get("remaining_s") == 120, "the clock page has the broker's clock", clock.stdout)
    page = as_agent("curl -sS --max-time 5 http://127.0.0.1:3790/")
    check("Demo session" in page.stdout, "the clock page serves its HTML")
    check("callback_secret" not in clock.stdout and doc["callback_secret"] not in clock.stdout,
          "the clock page holds no secret")

    _, _, index = http("GET", f"{base}/")
    check('src="/booley-demo-session-end.js"' in index, "T3 Code's page loads the session-end notice")
    _, headers, _ = http("GET", f"{base}/booley-demo-session-end.js")
    check("javascript" in headers.get("content-type", ""), "T3 Code serves the notice's script")
    _, _, raw = http("GET", f"{base}/booley-demo-clock.json")
    try:
        public = json.loads(raw)
    except json.JSONDecodeError:
        public = {}
    check(public.get("end_page_url") == "https://gw.example/demo/ended/smoke"
          and public.get("remaining_s") == 120, "the visitor's page can read the session's end", raw[:200])
    check(set(public) == {"end_page_url", "ends_by", "remaining_s", "received_at"},
          "the public clock holds only the fields the notice needs", raw[:200])

    as_root("pkill", "-f", "booley-demo/reporter.py")
    time.sleep(3)
    count = len(heartbeats())
    time.sleep(6)
    check(len(heartbeats()) == count, "heartbeats stop when the reporter is killed")


def t3_server_pid() -> str:
    return as_root("pgrep", "-u", "agent", "-of", "/opt/t3code/.* serve").stdout.strip()


def processes_holding(value: str) -> list[str]:
    """PIDs whose environment or command line holds *value*.

    Read as each user: Docker drops CAP_SYS_PTRACE, so root cannot read another
    user's /proc/PID/environ. A PID that no user can read is reported too.
    """
    script = (
        "import os, sys\n"
        "needle = sys.stdin.read().strip().encode()\n"
        "me = os.getuid()\n"
        "for pid in filter(str.isdigit, os.listdir('/proc')):\n"
        "    try:\n"
        "        if os.stat(f'/proc/{pid}').st_uid != me:\n"
        "            continue\n"
        "        data = b''.join(open(f'/proc/{pid}/{p}', 'rb').read() for p in ('environ', 'cmdline'))\n"
        "    except FileNotFoundError:\n"
        "        continue\n"
        "    except OSError:\n"
        "        print(f'unreadable:{pid}')\n"
        "        continue\n"
        "    if needle in data:\n"
        "        print(pid)\n"
    )
    found = []
    for user in ("0", "agent", "booley-report", "booley-egress", "booley-fwd"):
        result = run("docker", "exec", "-i", "-u", user, CONTAINER, "python3", "-c", script,
                     stdin=value + "\n")
        found += result.stdout.split()
    return found


def own_key_checks(doc: dict, base: str, cookie: str) -> tuple[str, str]:
    """Switch to own (fake) OpenAI, then Anthropic, keys; returns both keys."""
    for host in ("claude.ai", "chatgpt.com", "auth.openai.com"):
        refused = as_agent(f"curl -sS -o /dev/null --max-time 20 https://{host}/")
        check(refused.returncode != 0, f"subscription sign-in host {host} is refused")

    declined = run("docker", "exec", "-i", "-u", "agent", CONTAINER, "booley-demo-own-key",
                   stdin="no\n")
    check(declined.returncode != 0 and "billed to your own" in declined.stdout,
          "own key: the notice comes first, and declining changes nothing")
    check(as_root("test", "-e", "/run/booley-demo/agent/gateway-token").returncode == 0,
          "own key: the sponsored token is kept after declining")

    before = set(as_root("pgrep", "-u", "agent").stdout.split())
    probe = set(as_root("pgrep", "-u", "agent", "-f", "activity_probe.py").stdout.split())
    fake_key = "sk-proj-" + secrets.token_urlsafe(32)
    switched, new_pid = switch_key(base, "openai", fake_key)
    check(switched.returncode == 0, "own key: the switch succeeds", switched.stderr)
    check(fake_key not in switched.stdout + switched.stderr, "own key: the key is not echoed")
    check(as_root("test", "-e", "/run/booley-demo/agent/gateway-token").returncode != 0,
          "own key: the sponsored token file is gone")
    check(bool(new_pid), "own key: T3 Code restarted",
          as_agent("cat ~/.booley-demo/restart.log").stdout[-500:])

    survivors = (set(as_root("pgrep", "-u", "agent").stdout.split()) & before) - probe
    check(not survivors, "own key: every agent process from before the switch was stopped",
          as_root("ps", "-o", "pid,args", "-p", ",".join(survivors) or "1").stdout[-500:])
    holders = processes_holding(doc["gateway_token"])
    check(not holders, "own key: no process holds the sponsored token", ",".join(holders))
    leftover = as_root("grep", "-rlF", doc["gateway_token"], "/home/agent", "/run", "/tmp", "/work")
    check(not leftover.stdout.strip(), "own key: no file holds the sponsored token", leftover.stdout)
    environ = as_agent(f"cat /proc/{new_pid}/environ").stdout if new_pid else ""
    check(f"OPENAI_API_KEY={fake_key}" in environ, "own key: T3 Code runs with the visitor's key")
    choice = as_agent("cat ~/.booley-agent-app.json 2>/dev/null").stdout
    check("OPENAI_API_KEY" in choice and "gateway" not in choice.lower(),
          "own key: Booley chose Codex on the visitor's key", choice[-400:])
    codex = as_agent("cat ~/.codex/config.toml 2>/dev/null").stdout
    check("booley_gateway" not in codex, "own key: Codex has no sponsored provider")
    mode = as_agent("stat -c %a ~/.booley-demo/own-keys.env").stdout.strip()
    check(mode == "600", "own key: stored readable by agent only", mode)

    request = urllib.request.Request(f"{base}/api/auth/session", headers={"Cookie": cookie})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            session = json.loads(response.read())
    except (OSError, ValueError):
        session = {}
    check(session.get("authenticated") is True, "own key: the browser stays signed in")

    anthropic_key = "sk-ant-api03-" + secrets.token_urlsafe(32)
    switched, new_pid = switch_key(base, "anthropic", anthropic_key)
    check(switched.returncode == 0 and bool(new_pid), "own key: a switch to Anthropic succeeds",
          switched.stderr + as_agent("cat ~/.booley-demo/restart.log").stdout[-500:])
    environ = as_agent(f"cat /proc/{new_pid}/environ").stdout if new_pid else ""
    check(f"ANTHROPIC_API_KEY={anthropic_key}" in environ,
          "own key: T3 Code runs with the visitor's Anthropic key")
    routed = as_agent("grep -lsF gw.booley.dev ~/.claude/settings.json ~/.claude.json"
                      " ~/.codex/config.toml").stdout
    check(not routed.strip(), "own key: no Agent CLI is routed through the gateway", routed)
    return fake_key, anthropic_key


def switch_key(base: str, vendor: str, key: str) -> tuple[subprocess.CompletedProcess, str]:
    """Run booley-demo-own-key for *vendor*; return its result and T3 Code's new PID."""
    old_pid = t3_server_pid()
    env = [arg for pair in AGENT_ENV for arg in ("-e", pair)]
    switched = run("docker", "exec", "-i", "-u", "agent", "-w", "/work", *env, CONTAINER,
                   "booley-demo-own-key", stdin=f"yes\n{vendor}\n{key}\n")
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        new_pid = t3_server_pid()
        status = 0
        try:
            status, _, _ = http("GET", f"{base}/")
        except OSError:
            pass
        if new_pid and new_pid != old_pid and status == 200 and as_root(
            "pgrep", "-u", "agent", "-f", "restart-sandbox|start-sandbox"
        ).returncode != 0:
            return switched, new_pid
        time.sleep(1)
    return switched, ""


def _last_body() -> dict:
    records = heartbeats()
    return json.loads(records[-1]["body"]) if records else {}


def _last_job_state() -> bool | None:
    return _last_body().get("job_running")


def main(image: str) -> int:
    port = free_port()
    started = run(
        "docker", "run", "-d", "--name", CONTAINER, "--cap-add", "NET_ADMIN",
        "-e", f"BOOLEY_DEMO_PUBLIC_URL={PUBLIC_URL}", "-p", f"127.0.0.1:{port}:8080", image,
    )
    if started.returncode != 0:
        print(started.stderr, file=sys.stderr)
        return 1
    base = f"http://127.0.0.1:{port}"
    try:
        return smoke(base)
    finally:
        if failures:
            print(run("docker", "logs", CONTAINER).stderr[-4000:], file=sys.stderr)
        run("docker", "rm", "-f", CONTAINER)


def smoke(base: str) -> int:
    time.sleep(2)
    # Before the hand-off: pre-boot state.
    check(as_root("booley-demo-session", "pair", "--ttl", "120").returncode != 0,
          "pair refuses before the hand-off")
    bad, _ = handoff(version=2)
    check(as_root("booley-demo-session", "begin", stdin=bad).returncode != 0,
          "begin refuses an unknown hand-off version")
    check(as_agent("true").returncode == 0, "container is up")
    codex = as_agent("cat ~/.codex/config.toml").stdout
    check('model_provider = "booley_gateway"' in codex
          and "[model_providers.booley_gateway.auth]" in codex,
          "Codex's gateway provider is in place before T3 Code starts")
    listen = as_root("ss", "-Hltn", "sport = :8080").stdout.split()
    backlog = int(listen[2]) if len(listen) > 2 and listen[2].isdigit() else 0
    check(backlog >= 1024, "the public listener's backlog holds a page load's burst", str(backlog))

    start_stub_broker()
    payload, doc = handoff()
    begun = time.monotonic()
    result = as_root("booley-demo-session", "begin", stdin=payload)
    check(result.returncode == 0 and not result.stdout, "begin accepts the hand-off, prints nothing",
          result.stderr)
    check(as_root("booley-demo-session", "begin", stdin=payload).returncode != 0,
          "a second begin is refused")
    secret_mode = as_root("stat", "-c", "%U %a", "/run/booley-demo/reporter.json").stdout.strip()
    check(secret_mode == "booley-report 400", "callback secret readable by booley-report only",
          secret_mode)
    check(as_agent("cat /run/booley-demo/reporter.json").returncode != 0,
          "agent cannot read the callback secret")

    deadline = time.monotonic() + 60
    status = 0
    while time.monotonic() < deadline:
        try:
            status, _, _ = http("GET", f"{base}/")
        except OSError:
            status = 0
        if status == 200:
            break
        time.sleep(1)
    check(status == 200, "T3 Code answers HTTP 200 within 60 s", str(status))
    while time.monotonic() < deadline and as_root("test", "-e", "/run/booley-demo/started").returncode:
        time.sleep(0.5)
    took = time.monotonic() - begun
    check(as_root("test", "-e", "/run/booley-demo/started").returncode == 0 and took <= START_BUDGET_S,
          f"the Sandbox starts within {START_BUDGET_S} s of the hand-off", f"{took:.1f} s")
    check(as_root("test", "-e", "/run/booley-demo/failed").returncode != 0,
          "the Sandbox start reports no failure")

    # The image's T3 Code policy: the sponsored model, and the clock first.
    policy = json.loads(as_root("cat", "/etc/t3code/policy.json").stdout or "{}")
    settings = policy.get("settings", {})
    selection = settings.get("defaultModelSelection", {}).get("value", {})
    check(selection == {"instanceId": "codex", "model": "gpt-6-luna",
                        "options": [{"id": "reasoningEffort", "value": "high"}]},
          "T3 Code's model picker defaults to the sponsored model at high effort", str(selection))
    scripts = settings.get("defaultProjectScripts", {}).get("value", [{}])
    check(scripts[0].get("previewUrl") == "http://127.0.0.1:3790/",
          "the session clock is the Project's first action", str(scripts[:1]))

    # Egress, as uid 1000.
    probe = (
        "python3 -c 'import socket,sys; s=socket.socket(socket.{fam}); s.settimeout(4);\n"
        "try:\n s.connect((\"{host}\", 443)); sys.exit(0)\nexcept OSError: sys.exit(1)'"
    )
    check(as_agent(probe.format(fam="AF_INET", host="1.1.1.1")).returncode == 1,
          "direct IPv4 egress fails")
    check(as_agent(probe.format(fam="AF_INET6", host="2606:4700:4700::1111")).returncode == 1,
          "direct IPv6 egress fails")
    allowed = as_agent("curl -sS -o /dev/null -w '%{http_code}' --max-time 20 https://api.openai.com/v1/models")
    check(allowed.stdout.strip() not in ("", "000"), "an allowed host answers through the proxy",
          allowed.stdout + allowed.stderr)
    blocked = as_agent("curl -sS -o /dev/null --max-time 20 https://example.com/")
    check(blocked.returncode != 0, "a disallowed host is refused through the proxy")
    check(as_agent("nft flush ruleset").returncode != 0, "agent cannot flush the egress rules")
    check(as_root("nft", "list", "table", "inet", "booley_demo").returncode == 0,
          "egress rules still installed")
    check(as_agent("command -v sudo").returncode != 0, "agent has no sudo")

    # T3 Code: the Project, then pairing.
    registered = as_agent("t3 project add --base-dir /home/agent/.t3 --title picorv32 /work 2>&1")
    check("ProjectAlreadyExistsError" in registered.stdout, "the Project is registered",
          registered.stdout[-300:])
    pair = as_root("booley-demo-session", "pair", "--ttl", "120")
    lines = [line for line in pair.stdout.splitlines() if line.strip()]
    link = lines[-1] if lines else ""
    parts = urlsplit(link)
    check(pair.returncode == 0 and link.startswith(f"{PUBLIC_URL}/") and "token=" in parts.fragment,
          "pair prints a link on the public hostname", pair.stderr)
    token = parts.fragment.split("token=", 1)[-1]
    wrong, _, _ = http("POST", f"{base}/api/auth/browser-session", {"credential": "x" + token[1:]})
    check(wrong >= 400, "a wrong pairing token is refused", str(wrong))
    good, headers, _ = http("POST", f"{base}/api/auth/browser-session", {"credential": token})
    check(good == 200 and "t3_session" in headers.get("set-cookie", ""),
          "the pairing token signs a browser in", str(good))
    again, _, _ = http("POST", f"{base}/api/auth/browser-session", {"credential": token})
    check(again >= 400, "the pairing token works only once", str(again))

    targets = as_agent("booley targets 2>&1", timeout=120)
    check("WARNING" not in targets.stdout and "sim_core" in targets.stdout,
          "booley targets lists the demo's Targets with no warning", targets.stdout[-300:])

    # Doctor.
    doctor = as_agent("booley doctor 2>&1", timeout=300)
    egress_lines = [
        line for line in doctor.stdout.splitlines() if any(cid in line for cid in EGRESS_CHECK_IDS)
    ]
    check(not egress_lines, "Doctor: no egress WARN or FAIL", "; ".join(egress_lines))
    check("✗ failed     0" in doctor.stdout, "Doctor: no FAIL")
    check(as_agent("! grep -q unproxied .booley/config/doctor-waivers.toml").returncode == 0,
          "no unproxied waiver in doctor-waivers.toml")

    reporter_checks(doc, base)
    cookie = headers.get("set-cookie", "").split(";", 1)[0]
    fake_keys = own_key_checks(doc, base, cookie)

    # Secrets never reach the platform log.
    logs = run("docker", "logs", CONTAINER)
    log_text = logs.stdout + logs.stderr
    for name, value in (("pairing token", token), ("gateway token", doc["gateway_token"]),
                        ("callback secret", doc["callback_secret"])):
        check(value not in log_text, f"no {name} in the container's stdout or stderr")
    check("token=" not in log_text, "no pairing link in the container's stdout or stderr")
    check(not any(key in log_text for key in fake_keys),
          "no own API key in the container's stdout or stderr")

    print(f"\n{failures} failed check(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
