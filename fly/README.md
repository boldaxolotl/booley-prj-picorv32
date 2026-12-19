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
at its final upstream commit, copies `overlay/` in, commits it, then runs
`booley init` and the post-setup hook (the firmware images). It also fetches
the Nangate45 data to `/opt/pdk`. The build fails if the checkout is left dirty.

## At boot (`booley-demo-entrypoint`, root, under tini)

1. Installs `egress.nft`. Only the `booley-egress` user reaches the internet,
   and not private or Fly-internal addresses. DNS goes only to the
   `resolv.conf` resolvers, over UDP. New connections from Fly's private
   network are dropped, except to Fly's ssh server.
2. Starts Booley's egress proxy on `127.0.0.1:3128` as `booley-egress`. Its
   allowlist is the standard Sandbox allowlist plus `gw.booley.dev`.
3. Starts the public listener, `0.0.0.0:8080` to T3 Code on `127.0.0.1:3773`,
   as `booley-fwd`.
4. Waits for the broker's hand-off. A pre-boot after a deploy never gets one.
5. Starts the Sandbox as `agent` with no sudo, no capabilities and
   `no_new_privs`. Booley's registrar starts T3 Code and the Dashboard,
   registers the Project and configures Codex for the sponsored gateway.

If the proxy or the listener exits, the Machine stops.

## Broker commands (`booley-demo-session`, root, by Machines API exec)

The contract is `booley_gateway/machine.py` in the gateway repository.

- `begin`: reads the hand-off JSON from stdin. It stores the gateway token for
  `agent` and the callback secret for `booley-report`, each as a mode 0400
  file under `/run/booley-demo`. Both are wiped when the Machine stops.
- `pair --ttl SECONDS`: prints a T3 Code pairing link on the slot's hostname:
  `BOOLEY_DEMO_PUBLIC_URL`, else `https://$FLY_APP_NAME.fly.dev`.

## Smoke test

`fly/smoke/smoke.py` boots the image in plain Docker with `NET_ADMIN` and plays
the broker. It checks egress as uid 1000, T3 Code and pairing, Doctor, and that
no secret reaches the container's logs. CI runs it on every change to `fly/` or
`overlay/`.
