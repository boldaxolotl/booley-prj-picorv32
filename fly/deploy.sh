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
# Turn the broker off first (gatewayctl disable): deploying restarts the
# Machine, which ends any visitor session on it.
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
# Prints "<last event timestamp> <state> <booted>" for Machine $2 of app $1,
# where booted is 1 when Fly logged a "started" event after timestamp $3.
# Prints nothing if the Machine does not exist; fails if Fly cannot be read.
machine_status() {
  fly machine list --app "$1" --json | python3 -c '
import json, sys
since = int(sys.argv[2])
for m in json.load(sys.stdin):
    if m["id"] == sys.argv[1]:
        events = m.get("events") or []
        last = max((e.get("timestamp", 0) for e in events), default=0)
        booted = any(e.get("status") == "started" and e.get("timestamp", 0) > since for e in events)
        print(last, m["state"], int(booted))' "$2" "$3"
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
  # The boot is read from Fly's event log, not the Machine's state: once the
  # slot is in GATEWAY_BROKER_SLOTS, the broker's reconciler stops a Machine
  # that holds no session, sometimes a second after it started. A "started"
  # event later than every event before the deploy means the new image booted.
  before=0
  old=$(fly machine list --app "$app" --json | python3 -c 'import json,sys; m=json.load(sys.stdin); print(m[0]["id"] if len(m) == 1 else "")')
  [[ -n $old ]] && before=$(machine_status "$app" "$old" 0 | cut -d" " -f1)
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
  [[ $id == "$old" ]] || before=0
  log "pre-boot $app ($id): start, wait for started, then stop"
  booted=0 state="" start_error=""
  for _ in $(seq 1 150); do
    # A failed read is retried; fly deploy may also still be stopping the
    # Machine it just updated, so only a stopped or created one is started.
    if status=$(machine_status "$app" "$id" "$before") && [[ -n $status ]]; then
      read -r _ state booted <<<"$status"
      ((booted)) && break
      if [[ $state == stopped || $state == created ]]; then
        start_error=$(fly machine start "$id" --app "$app" 2>&1 >/dev/null) || true
        sleep 5
      fi
    fi
    sleep 2
  done
  if ! ((booted)); then
    log "$app ($id) did not boot the new image (state ${state:-unknown})"
    [[ -n $start_error ]] && log "last start error: $start_error"
    exit 1
  fi
  # The broker may stop it first; a failed stop is fine if the Machine stops.
  [[ $state == stopped || $state == stopping ]] \
    || fly machine stop "$id" --app "$app" >/dev/null 2>&1 || true
  fly machine wait "$id" --app "$app" --state stopped --wait-timeout 2m >/dev/null
  slots+=("$app:$id")
done

log "done; image $IMAGE"
(IFS=,; echo "GATEWAY_BROKER_SLOTS=${slots[*]}")
