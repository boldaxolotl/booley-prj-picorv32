# The public demo's Fly Machine image: a hand-written Booley Sandbox that holds
# the PicoRV32 Project, ready for one visitor.
#
# Build from the repository root (the overlay is copied in):
#
#   docker build -f fly/Dockerfile -t booley-demo-fly .
#
# Booley's `release.py repin-demo` rewrites the image reference on the next
# line on every release. Keep it the only FROM that names the Sandbox Image,
# with tag and digest, and let nothing override it.
FROM ghcr.io/boldaxolotl/booley-sandbox-riscv:0.6.1@sha256:8e240b8619686fa9662308988bdd6c12cb03eaf0b2aabc09957e83cfdfc4d7d8

# Upstream PicoRV32 is archived; this is its final commit.
ARG UPSTREAM_URL=https://github.com/YosysHQ/picorv32
ARG UPSTREAM_REF=ef203c2b0a3fb793280f5114941416c425c5b461

USER root

# nftables for the egress rules (Fly's kernel has no iptables owner match),
# socat for the public listener, tini as PID 1.
RUN apt-get update \
 && apt-get install -y --no-install-recommends nftables socat tini \
 && rm -rf /var/lib/apt/lists/*

# One unprivileged user per helper, so the egress rules can tell them apart.
RUN useradd --system --no-create-home --shell /usr/sbin/nologin booley-egress \
 && useradd --system --no-create-home --shell /usr/sbin/nologin booley-fwd \
 && useradd --system --no-create-home --shell /usr/sbin/nologin booley-report

# The Nangate45 data ASIC synthesis reads, where an issued Sandbox mounts it.
RUN python3 -c 'from pathlib import Path; from booley.harness import nangate_pdk; nangate_pdk.fetch(Path("/opt/pdk"))' \
 && chmod -R a+rX /opt/pdk

# The hand-written Sandbox spec (docs/internals/HAND-WRITTEN-SPECS.md in Booley).
# The egress variables are set by the entrypoint, so the build keeps its network.
ENV BOOLEY_DIR=/work/.booley \
    BOOLEY_AGENT_APP=auto \
    BOOLEY_PRIMARY_AUTH=auto \
    BOOLEY_CREDENTIAL_SCHEMA=1 \
    BOOLEY_GATEWAY_URL=https://gw.booley.dev/v1 \
    BOOLEY_GATEWAY_TOKEN_COMMAND=/usr/local/libexec/booley-demo/gateway-token \
    BOOLEY_GATEWAY_MODEL=gpt-6-luna \
    BOOLEY_GATEWAY_EFFORT=high \
    BOOLEY_COMPILER_CACHE_ROOT=/work/.booley/common/compiler-cache/ccache \
    GIT_CONFIG_COUNT=2 \
    GIT_CONFIG_KEY_0=user.name \
    GIT_CONFIG_VALUE_0='Booley agent' \
    GIT_CONFIG_KEY_1=user.email \
    GIT_CONFIG_VALUE_1=agent@demo.booley.dev

RUN install -d -o agent -g agent /work
USER agent
WORKDIR /work

# The README's Quick start, then the steps a Sandbox start would run, so a
# session starts in seconds: Project Initialization, the post-setup hook (it
# builds the firmware images) and T3 Code's worktree folder.
RUN git init -q -b booley-demo \
 && git remote add origin "$UPSTREAM_URL" \
 && git fetch -q --depth 1 origin "$UPSTREAM_REF" \
 && git reset -q --hard FETCH_HEAD
COPY --chown=agent:agent overlay/ /work/
RUN git rm -q picorv32.core \
 && git add -A \
 && git commit -qm "Add the Booley demo" \
 && booley init \
 && python -m booley.harness.incontainer_post_setup \
 && python3 -c 'from pathlib import Path; from booley.core.booley_dir import create_t3_worktrees_folder; create_t3_worktrees_folder(Path("/work/.booley"))' \
 && python3 -c 'from pathlib import Path; from booley.measurement.metrics_file import load_metrics_rules; load_metrics_rules(Path("/work"))' \
 && test -z "$(git status --porcelain)"

# Codex's gateway provider, written now rather than at start. Booley 0.6.0's
# registrar starts T3 Code before it writes this config, and T3 Code's first
# check of Codex then reports it unauthenticated until the visitor clicks
# Refresh (boldaxolotl/booley#7953). At start the registrar finds the gateway
# entries current. Remove this step once the base image has a fix for #7953.
RUN python -c 'from booley.harness import incontainer_register as r; r._publish_auto_choice(); from booley.runtime import session; print(session.register_incontainer_cli("codex"))' \
 && grep -q '^model_provider = "booley_gateway"' "$HOME/.codex/config.toml" \
 && grep -q '^\[model_providers\.booley_gateway\.auth\]' "$HOME/.codex/config.toml"

USER root
COPY fly/rootfs/ /
COPY fly/t3_policy.py /tmp/t3_policy.py
RUN python3 -I /tmp/t3_policy.py \
 && t3 policy check /etc/t3code/policy.json >/dev/null \
 && rm /tmp/t3_policy.py
# The notice that the session ended, on T3 Code's own page: its script (from
# fly/rootfs) and the clock the reporter publishes for it.
RUN cd /opt/t3code/client \
 && sed -i 's#</body>#<script src="/booley-demo-session-end.js" defer></script></body>#' index.html \
 && test "$(grep -c 'booley-demo-session-end.js' index.html)" -eq 1 \
 && chmod 0644 booley-demo-session-end.js \
 && ln -s /run/booley-demo/public/clock.json booley-demo-clock.json
RUN chmod 0755 /usr/local/sbin/booley-demo-entrypoint /usr/local/bin/booley-demo-session \
      /usr/local/bin/booley-demo-own-key /usr/local/libexec/booley-demo/gateway-token \
      /usr/local/libexec/booley-demo/start-sandbox /usr/local/libexec/booley-demo/restart-sandbox \
 && chmod 0644 /etc/booley-demo/egress.nft /usr/local/libexec/booley-demo/*.py \
      /usr/local/libexec/booley-demo/clock.html \
 && install -d -m 0755 /run/booley-demo

EXPOSE 8080
# Runs as root only to install the egress rules and start the helpers, then
# starts T3 Code and the Agent CLIs as `agent` (see the script).
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/sbin/booley-demo-entrypoint"]
