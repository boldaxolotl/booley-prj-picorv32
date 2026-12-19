#!/usr/bin/env bash
# Deploy the demo image to the slots and pre-boot them (booley-prj-picorv32#45).
#
#   fly/deploy.sh [--slots N] [--region REGION] [--tag TAG] [--image REF]
#
# Builds fly/Dockerfile (unless --image names one already in Fly's registry),
# pushes it once to the image app's repository, then for each slot app
# booley-demo-1..N in the demo organization: creates the app and its IPs if
# missing, deploys the image to its single Machine, waits for the Machine to
# boot, and stops it. The rootfs is wiped on stop; a stopped, pre-booted
# Machine starts in seconds. Safe to re-run. Prints the GATEWAY_BROKER_SLOTS
# value for the gateway (RUNBOOK.md "Demo broker" in booley-demo-gateway).
#
# Needs: fly (signed in, with access to the organization), docker, git.
set -euo pipefail

ORG=booley-demo
IMAGE_APP=booley-demo-image
SLOTS=3
REGION=fra
TAG=""
IMAGE=""
while (($#)); do
  case $1 in
    --slots) SLOTS=$2; shift 2 ;;
    --region) REGION=$2; shift 2 ;;
    --tag) TAG=$2; shift 2 ;;
    --image) IMAGE=$2; shift 2 ;;
    *) echo "usage: $0 [--slots N] [--region REGION] [--tag TAG] [--image REF]" >&2; exit 2 ;;
  esac
done
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
log() { echo "deploy: $*" >&2; }
booted_since_deploy() {
  fly machine list --app "$1" --json | python3 -c '
import json, sys
m = next(m for m in json.load(sys.stdin) if m["id"] == sys.argv[1])
events = sorted(m.get("events") or [], key=lambda e: e["timestamp"])
deployed = max((e["timestamp"] for e in events if e["type"] == "promote"), default=0)
sys.exit(0 if any(e["status"] == "started" and e["timestamp"] > deployed for e in events) else 1)' "$2"
}
machine_state() {
  fly machine list --app "$1" --json | python3 -c '
import json, sys
print(next(m["state"] for m in json.load(sys.stdin) if m["id"] == sys.argv[1]))' "$2"
}

ensure_app() {
  if ! fly apps list --org "$ORG" --json | python3 -c '
import json, sys
sys.exit(0 if any(a["Name"] == sys.argv[1] for a in json.load(sys.stdin)) else 1)' "$1"; then
    log "create app $1 in $ORG"
    fly apps create "$1" --org "$ORG" >/dev/null
  fi
}

if [[ -z $IMAGE ]]; then
  TAG=${TAG:-$(git rev-parse --short=12 HEAD)$(git diff --quiet HEAD -- fly overlay || echo -dirty)}
  IMAGE="registry.fly.io/$IMAGE_APP:$TAG"
  ensure_app "$IMAGE_APP"
  log "build $IMAGE"
  docker build -f fly/Dockerfile -t "$IMAGE" .
  fly auth docker >/dev/null
  log "push $IMAGE"
  docker push -q "$IMAGE" >/dev/null
fi

slots=()
for i in $(seq 1 "$SLOTS"); do
  app="booley-demo-$i"
  ensure_app "$app"
  ips=$(fly ips list --app "$app" --json)
  grep -q '"v6"' <<<"$ips" || fly ips allocate-v6 --app "$app" >/dev/null
  grep -q '"shared_v4"' <<<"$ips" || fly ips allocate-v4 --shared --app "$app" >/dev/null
  log "deploy $IMAGE to $app"
  fly deploy --app "$app" --config fly/fly.toml --image "$IMAGE" --regions "$REGION" \
    --ha=false --strategy immediate --wait-timeout 10m >/dev/null
  machines=$(fly machine list --app "$app" --json)
  count=$(python3 -c 'import json,sys; print(len(json.load(sys.stdin)))' <<<"$machines")
  if [[ $count != 1 ]]; then
    log "$app has $count Machines; a slot has exactly one"
    exit 1
  fi
  id=$(python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])' <<<"$machines")
  log "pre-boot $app ($id): start, wait for started, then stop"
  # fly deploy may still be stopping the Machine it just updated.
  for _ in $(seq 1 60); do
    state=$(machine_state "$app" "$id")
    [[ $state == started || $state == stopped ]] && break
    sleep 2
  done
  # Once the slot is in GATEWAY_BROKER_SLOTS, the broker's reconciler stops a
  # Machine that holds no session, sometimes a second after it started. So the
  # boot is read from Fly's event log: a "started" event after the last
  # "promote" (the deploy) means the new image booted, whoever stopped it.
  for _ in $(seq 1 150); do
    booted_since_deploy "$app" "$id" && break
    state=$(machine_state "$app" "$id")
    [[ $state == stopped ]] && fly machine start "$id" --app "$app" >/dev/null 2>&1 || true
    sleep 2
  done
  booted_since_deploy "$app" "$id" || { log "$app ($id) did not boot the new image"; exit 1; }
  [[ $(machine_state "$app" "$id") == stopped ]] || fly machine stop "$id" --app "$app" >/dev/null
  fly machine wait "$id" --app "$app" --state stopped --wait-timeout 2m >/dev/null
  slots+=("$app:$id")
done

log "done; image $IMAGE"
(IFS=,; echo "GATEWAY_BROKER_SLOTS=${slots[*]}")
