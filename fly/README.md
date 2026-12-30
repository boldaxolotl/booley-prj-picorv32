# Fly demo image

The image behind the public demo: one Fly Machine per visitor, started by the
demo broker in `booley-demo-gateway`. It is a hand-written Booley Sandbox (see
Booley's `docs/internals/HAND-WRITTEN-SPECS.md`) holding upstream PicoRV32 with
this repository's `overlay/` committed on `booley-demo`, as in the README's
Quick start.

```bash
docker build -f fly/Dockerfile -t booley-demo-fly .
python3 fly/smoke/smoke.py booley-demo-fly
```

## Base image

`fly/Dockerfile` has one `FROM` naming the Sandbox Image, by tag and digest.
Booley's `release.py repin-demo` rewrites it on each release; nothing else may
override the base image.

## At build time

The build runs what a Sandbox start would otherwise run: it clones PicoRV32
at its final upstream commit, copies `overlay/` in, removes PicoRV32's own
`picorv32.core` (the demo's cores replace it), commits it, then runs
`booley init` and the post-setup hook (the firmware images). It also fetches
the Nangate45 data to `/opt/pdk`. The build fails if the checkout is left dirty
or Booley cannot load the demo's `metrics.toml`.

The build also publishes Booley's `auto` agent choice and registers Codex, so
Codex's gateway provider is in place before T3 Code first checks Codex (Booley
0.6.0's registrar writes it only after starting T3 Code; boldaxolotl/booley#7953).

`t3_policy.py` then edits the Sandbox Image's T3 Code policy: the model
picker defaults to the gateway's model (T3 Code sends the picker's model with
each turn; the gateway serves its own model either way), and **Session clock**
becomes the Project's first action.

## At boot (`booley-demo-entrypoint`, root, under tini)

1. Installs `egress.nft`. Only the `booley-egress` user reaches the internet,
   and not private or Fly-internal addresses. DNS goes only to the
   `resolv.conf` resolvers, over UDP. New connections from Fly's private
   network are dropped, except to Fly's ssh server.
2. Starts Booley's egress proxy on `127.0.0.1:3128` as `booley-egress`. Its
   allowlist is the standard Sandbox allowlist plus `gw.booley.dev`.
3. Starts the public listener, `0.0.0.0:8080` to T3 Code on `127.0.0.1:3773`,
   as `booley-fwd`. Its listen backlog is 4096: a browser's first T3 Code load
   makes Fly's proxy open dozens of connections at once, and socat's default
   of 5 overflows, so the page fails to load its modules.
4. Waits for the broker's hand-off. A pre-boot after a deploy never gets one.
5. Starts the activity reporter as `booley-report` (see below).
6. Starts the Sandbox as `agent` with no sudo, no capabilities and
   `no_new_privs`. Booley's registrar starts T3 Code and the Dashboard,
   registers the Project and checks Codex's gateway config, written at build
   time.

   Then it starts the activity probe as `agent`. It marks the session
   `started` once T3 Code serves the Project, or `failed`, and `pair` waits
   for one of the two.

If the proxy or the listener exits, the Machine stops.

## Activity and the session clock

The broker owns idle stop and the hard cap. The Machine only reports
activity.

- **Activity probe** (`activity_probe.py`, runs as `agent`). Every 5 s it
  writes the newest of these times to `/run/booley-demo/activity/last`:
  the visitor's input in T3 Code's server trace (terminal keystrokes, chat and
  thread commands), T3 Code's provider logs (a thread turn) and Booley's
  Sandbox activity heartbeat (MCP calls, Flows, Jobs). Terminal output, open
  tabs and T3 Code's timed client ping do not count.
- **Reporter** (`reporter.py`, runs as `booley-report`, the only user that
  can read the callback secret). It posts heartbeats through the proxy. It
  sends `job_running` while a process the MCP server started, a detached Job
  worker, or `booley flow`, `measure` or `coverage` runs (seen in `/proc`).
- **Clock page.** The reporter serves the broker's latest clock answer on
  `127.0.0.1:3790`. The page shows the time left and the cap and idle warnings,
  and links to the broker's end page as the end nears. Visitors open it with
  **Session clock**, which shows it in T3 Code's preview panel.
- **Session-end notice** (`booley-demo-session-end.js`, a script the build adds
  to T3 Code's page). When the Machine stops answering but the broker still
  does, the visitor's open tab says the session ended and links to the broker's
  end page. The chat stays readable behind it. It reads the end time from
  `/booley-demo-clock.json`, which the reporter writes and T3 Code serves
  without sign-in.

## Own API key

The sponsored model (Codex through the demo gateway) is the default. A visitor
who runs `booley-demo-own-key` in a T3 Code terminal reads the notice first:
usage bills their own account, the maintainer can technically access the
Machine, the Machine is wiped at the end, and they should revoke the key
afterwards. If they type `yes`, they choose `anthropic` or `openai` and paste
the key, which is not echoed. The key goes to `~/.booley-demo/own-keys.env`
(mode 0600). The sponsored token file is deleted, and `restart-sandbox` stops
T3 Code, the Agent CLIs, the MCP server and the Dashboard. `start-sandbox`
then starts them again with the key in their environment, so Booley's
registrar chooses the visitor's key over the gateway.

Only API keys work. The proxy drops the Claude plan and ChatGPT sign-in hosts
(`claude.ai`, `chatgpt.com`, `auth.openai.com`) from its allowlist.

## Broker commands (`booley-demo-session`, root, by Machines API exec)

The contract is `booley_gateway/machine.py` in the gateway repository.

- `begin`: reads the hand-off JSON from stdin. It stores the gateway token for
  `agent` and the callback secret for `booley-report`, each as a mode 0400
  file under `/run/booley-demo`. Both are wiped when the Machine stops.
- `pair --ttl SECONDS`: prints a T3 Code pairing link on the slot's hostname:
  `BOOLEY_DEMO_PUBLIC_URL`, else `https://$FLY_APP_NAME.fly.dev`.

## Deploy and live check

```bash
fly/deploy.sh --slots 3            # build, push, deploy, pre-boot; prints GATEWAY_BROKER_SLOTS
python3 fly/livecheck.py booley-demo-1 --peer-ip <another slot's 6PN address>
```

Turn the broker off first (`gatewayctl disable` on the gateway): a deploy
restarts each slot's Machine and ends any session on it. `deploy.sh` is safe
to re-run, and reads each pre-boot from Fly's event log, so the broker
stopping a Machine mid-boot does not fail it. `livecheck.py` plays the broker
with fake secrets and leaves the Machine stopped. Run it on every slot before
launch and after each deploy.

After the slots pass, list them in `GATEWAY_BROKER_SLOTS` on the gateway (its
RUNBOOK, "Demo broker") and run one session end to end: sign in, open the
pairing link, run a Flow on the sponsored model, then leave the session idle
and check that the broker stops the Machine and T3 Code's tab says the session
ended.

## Smoke test

`fly/smoke/smoke.py` boots the image in plain Docker with `NET_ADMIN` and plays
the broker, with `stub_broker.py` as its heartbeat endpoint over HTTPS. It
checks the start time, the T3 Code policy, egress as uid 1000, T3 Code and
pairing, heartbeats (activity and Jobs) and the clock page, Doctor, both own-key
switches, and that no secret reaches the container's logs. CI runs it on every
change to `fly/` or `overlay/`.
