#!/usr/bin/env python3
"""Backstop continuation for one OpenHands conversation.

Runs outside the sandbox (GitHub Actions). It never creates a conversation or a
sandbox: it only resumes, touches and prompts the pinned conversation.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = os.environ["API_BASE"].rstrip("/")
KEY = os.environ["OPENHANDS_API_KEY"]
CID = os.environ["CONVERSATION_ID"]
COOLDOWN = int(os.environ.get("COOLDOWN_SECONDS", "240"))
IDLE_TOUCH = int(os.environ.get("IDLE_TOUCH_SECONDS", "300"))
PRIMARY = os.environ.get("PRIMARY_WORKFLOW", "auto-continue-ai-gd.yml")
PINNED = os.environ.get("PINNED_CONVERSATION_ID", "")
REPO = os.environ.get("REPO", "")
FORCE = os.environ.get("FORCE", "false").strip().lower() == "true"
WORKSPACE = os.environ.get("WORKSPACE_PATH", "/workspace")

PROMPT = (
    "Continue the reconstruction. Work only in this conversation with the terminal "
    "and file tools: no sub-agents, no child conversations, no new sandboxes. "
    "Every round must land a reconstruction/src/ diff or explicitly report no net "
    "source change; update worklog.md, commit and push to main."
)


def api(method: str, path: str, payload=None, timeout: int = 30):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={
            "Authorization": "Bearer " + KEY,
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode()
            return r.status, (json.loads(body) if body.strip() else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:400]
    except Exception as e:  # timeouts, DNS, TLS: treat as "unknown", retry next cycle
        return 0, "%s: %s" % (type(e).__name__, e)


def primary_is_healthy() -> bool:
    """True when the primary watchdog ran in the last 20 minutes and did not fail."""
    if not REPO:
        return False
    try:
        out = subprocess.run(
            ["gh", "api", "repos/%s/actions/workflows/%s/runs?per_page=1" % (REPO, PRIMARY)],
            capture_output=True, text=True, timeout=30,
        ).stdout
        runs = json.loads(out).get("workflow_runs") or []
        if not runs:
            return False
        created = datetime.fromisoformat(runs[0]["created_at"].replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - created).total_seconds()
        print("primary watchdog: last run %ds ago, conclusion=%s"
              % (int(age), runs[0].get("conclusion")))
        return runs[0].get("conclusion") in (None, "success") and age < 1200
    except Exception as e:
        print("primary watchdog probe failed: %s" % e)
        return False


def touch_workspace(conv: dict) -> None:
    """Reset the runtime idle clock. Only file/git/bash endpoints do; a status read does not."""
    url = conv.get("conversation_url")
    if not url:
        return
    query = urllib.parse.urlencode({"path": WORKSPACE})
    req = urllib.request.Request(
        url.rstrip("/") + "/file/create_directory?" + query, data=b"", method="POST"
    )
    key = conv.get("session_api_key")
    if key:
        req.add_header("X-Session-API-Key", key)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print("workspace touch -> %s" % r.status)
    except Exception as e:
        print("workspace touch failed: %s" % e)


def main() -> int:
    status, body = api("GET", "/api/v1/app-conversations?ids=" + CID)
    if status != 200:
        print("::error::status lookup failed (%s): %s" % (status, body))
        return 1
    conv = body[0] if isinstance(body, list) and body else None
    if not conv:
        print("::error::conversation %s is MISSING; not creating a replacement" % CID)
        return 1

    execution = conv.get("execution_status")
    sandbox_status = conv.get("sandbox_status")
    sandbox_id = conv.get("sandbox_id")
    print("conversation %s: execution=%s sandbox=%s id=%s"
          % (CID, execution, sandbox_status, sandbox_id))

    if execution == "running":
        print("agent is running; nothing to do")
        return 0

    age = 10 ** 9
    try:
        updated = datetime.fromisoformat(str(conv.get("updated_at")).replace("Z", "+00:00"))
        age = max(0, int((datetime.now(timezone.utc) - updated).total_seconds()))
    except Exception:
        pass

    if sandbox_status == "PAUSED" and sandbox_id:
        code, reply = api("POST", "/api/v1/sandboxes/%s/resume" % sandbox_id)
        print("resume sandbox -> %s %s" % (code, str(reply)[:120]))
        time.sleep(15)

    if age >= IDLE_TOUCH:
        touch_workspace(conv)

    if not FORCE and age < COOLDOWN:
        print("last activity %ds ago (< %ds); cooling down" % (age, COOLDOWN))
        return 0

    # When the resolver moved us off the pin (a new chat for the same repo), the
    # primary watchdog may still be prompting the old one, so its health says
    # nothing about this conversation: post.
    following_new = bool(PINNED) and PINNED.replace("-", "").lower() != CID.replace("-", "").lower()
    if not FORCE and not following_new and primary_is_healthy():
        print("primary watchdog is healthy; not posting a second prompt")
        return 0

    code, reply = api(
        "POST",
        "/api/v1/app-conversations/%s/send-message" % CID,
        {"role": "user", "content": [{"type": "text", "text": PROMPT}], "run": True},
    )
    print("send-message -> %s %s" % (code, str(reply)[:200]))
    return 0 if 200 <= code < 300 else 1


if __name__ == "__main__":
    sys.exit(main())
