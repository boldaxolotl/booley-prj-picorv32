"""Booley's egress proxy, bound to loopback, for the demo Machine.

Booley's own container entry point (`booley.docker.proxy_entry`) binds every
interface, which on Fly would expose the proxy on the private network. This
runs the same proxy on 127.0.0.1 only. The entrypoint starts it as the
booley-egress user, the only user the egress rules let out.

Allowlist: the standard Sandbox allowlist plus the hosts in PROXY_ALLOWLIST
(a JSON array): the demo gateway. The subscription sign-in hosts are taken
out: visitors use the sponsored model or their own API key, never a Claude
plan or ChatGPT sign-in (booley-prj-picorv32#44).
"""

import json
import os
import signal
import sys
import threading

from booley.docker.egress_proxy import EgressProxy

# claude.ai: Claude plan sign-in; chatgpt.com and auth.openai.com: ChatGPT
# sign-in for Codex. API-key use needs none of them.
SUBSCRIPTION_SIGN_IN = frozenset({"claude.ai", "chatgpt.com", "auth.openai.com"})


def main() -> None:
    port = int(os.environ.get("PROXY_PORT", "3128"))
    extra = json.loads(os.environ.get("PROXY_ALLOWLIST", "[]"))
    if not isinstance(extra, list) or not all(isinstance(host, str) for host in extra):
        sys.exit("egress_proxy: PROXY_ALLOWLIST must be a JSON array of host names")
    proxy = EgressProxy(port=port, host="127.0.0.1", allowlist=extra)
    proxy.allowlist -= SUBSCRIPTION_SIGN_IN
    proxy.start()
    print(f"egress_proxy: listening on 127.0.0.1:{proxy.port}", file=sys.stderr, flush=True)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    stop.wait()
    proxy.stop()


if __name__ == "__main__":
    main()
