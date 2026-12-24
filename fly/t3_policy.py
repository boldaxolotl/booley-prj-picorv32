"""Pin the sponsored model and add the session clock to the image's T3 Code policy.

T3 Code sends the model its picker holds with every turn, so the picker must
name the gateway's model, not Codex's default. Its reasoning effort is the
image's BOOLEY_GATEWAY_EFFORT, the level Booley's own Codex runs use too. The clock script opens the
reporter's page (reporter.py) in the preview panel; it comes first, so the
thread details panel shows it as the main action.
"""

import json
import os
import sys
from pathlib import Path

POLICY = Path("/etc/t3code/policy.json")
CLOCK_SCRIPT = {
    "id": "booley-demo-clock",
    "name": "Session clock",
    "command": "echo 'Session clock: http://127.0.0.1:3790/'",
    "icon": "play",
    "runOnWorktreeCreate": False,
    "previewUrl": "http://127.0.0.1:3790/",
    "autoOpenPreview": True,
}


def main() -> int:
    model = os.environ["BOOLEY_GATEWAY_MODEL"]
    effort = os.environ["BOOLEY_GATEWAY_EFFORT"]
    policy = json.loads(POLICY.read_text())
    settings = policy.setdefault("settings", {})
    scripts = settings["defaultProjectScripts"]["value"]
    scripts[:] = [CLOCK_SCRIPT, *(s for s in scripts if s.get("id") != CLOCK_SCRIPT["id"])]
    # Unlocked: a visitor on their own Anthropic key picks Claude instead.
    settings["defaultModelSelection"] = {
        "value": {
            "instanceId": "codex",
            "model": model,
            "options": [{"id": "reasoningEffort", "value": effort}],
        },
        "locked": False,
    }
    POLICY.write_text(json.dumps(policy, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
