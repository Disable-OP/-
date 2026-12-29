#!/usr/bin/env python3
"""keeper_always.py - keep one OpenHands conversation alive, forever.

The keeper has exactly one job: make sure the conversation for a repository is
never left idle.  With --pin it continues that conversation on every run and
only falls back to the newest usable one when the pin is gone (a MISSING
sandbox, a deleted chat), so a hand-started replacement session still gets
picked up.  Without --pin it is fully stateless and always takes the newest.

The pin is STICKY: another conversation for the same repository that happens
to be running does not take it over.  Pass --follow-running to get the old
behaviour back (the pin follows whichever chat is running).  Stickiness is the
default because a running automation or a second hand-started chat used to be
enough to walk the pin - and .watchdog-pin with it - away from the chat the
user actually wants continued.

One run does, in order:

  1. resolve the conversation: the --pin target when it still has a sandbox,
     otherwise every conversation for --repo and the newest one whose sandbox
     is not MISSING; with --follow-running a running conversation wins over a
     newer idle one, because that is the chat an agent is working in right now
     (without it the pin never yields);
  2. resume the sandbox when it is PAUSED (the runtime pauses after ~20 minutes
     of idleness and a paused sandbox cannot accept a message);
  3. touch the workspace with the idempotent `file/create_directory` call so
     the idle reaper never fires while the conversation is merely waiting.
     The path comes from the conversation itself (`repositories[].path`), not
     from --workspace, because a sandbox can be rebuilt at a different path
     (this conversation moved from /home/z/my-project to
     /workspace/project/AI-GD-2.011-Reconstruction) and a stale path makes the
     touch 404 while everything else still looks healthy;
  4. post the continuation prompt when nothing is running and the conversation
     has been quiet for --min-idle seconds;
  5. wait for execution_status to become running and report the result.

Exit status is 0 when there is nothing to do and when the continuation started;
non-zero only when the API refuses a message, so a chain job can tell the
difference between "fine" and "broken".

Usage:
  OPENHANDS_API_KEY=... python3 keeper_always.py \
      --repo Disable-OP/AI-GD-2.011-Reconstruction \
      [--workspace /workspace/project/AI-GD-2.011-Reconstruction] \
      [--pin 4253bdcc-e760-4e77-a808-3c8a40c8d7b8] [--dry-run]
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = os.environ.get("OPENHANDS_API_BASE", "https://app.all-hands.dev")
LIVE_SANDBOX = {"RUNNING", "STARTING", "RESUMING", "PAUSED"}

PROMPT = """CONTINUE THE GEOMETRY DASH 2.011 RECONSTRUCTION.

This is an automatic continuation: nothing has been running in this
conversation for a while, so the keeper is waking it up.  You are the same
agent, in the same conversation and the same workspace.  Do not spawn
sub-agents, child conversations or new sandboxes.

Workspace: {workspace}
Repository: {repo} (branch main)

TARGET: libcocos2dcpp.so, ARM/Thumb, GCC 4.6 / NDK r8b-r8e,
sha256 e9263c806eac303c39cba1eb44b23b91302e68284738c93f1e626ee07223d565

HARD RULES
R1. Every round lands a diff under reconstruction/src/ or explicitly reports
    "no net source change" with the measurement that says why.
R2. Measure before you claim: tools/verify_func.py <addr> <obj.dis>; never bank
    a shape you did not measure.
R3. Banked scores only go up; if a sweep lowers a PASS row, suspect the sweep
    (flags, corpus bounds), not the row.
R4. Commit and push to main every round; update worklog.md.
R5. No sub-agents, no child conversations, no new sandboxes.

Start from the latest worklog.md section, then pick the highest-value next
slice and finish it."""


def log(msg):
    print(f"[keeper] {msg}", flush=True)


def request(method, url, key, body=None, headers=None, timeout=40):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw) if raw else {}
        except ValueError:
            return e.code, {"raw": raw[:200].decode("utf-8", "replace")}
    except Exception as e:  # transport failure: report as status 0
        return 0, {"error": str(e)}


def norm(cid):
    return str(cid or "").replace("-", "").lower()


def dash(cid):
    cid = norm(cid)
    if len(cid) != 32:
        return cid
    return f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}"


def age_seconds(stamp):
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except Exception:
        return 10 ** 9
    return int((datetime.now(timezone.utc) - t).total_seconds())


def all_conversations(key, repo, limit=100):
    """Every conversation for repo, newest updated_at first."""
    out, page = [], None
    for _ in range(8):
        path = f"/api/v1/app-conversations/search?limit=50"
        if page:
            path += "&page_id=" + urllib.parse.quote(str(page))
        status, body = request("GET", API_BASE + path, key)
        if status != 200:
            log(f"search failed (HTTP {status}): {str(body)[:160]}")
            break
        items = body.get("items") if isinstance(body, dict) else body
        for it in items or []:
            if isinstance(it, dict) and it.get("selected_repository") == repo:
                out.append(it)
        page = body.get("next_page_id") if isinstance(body, dict) else None
        if not page or len(out) >= limit:
            break
    out.sort(key=lambda it: str(it.get("updated_at") or it.get("created_at") or ""), reverse=True)
    return out


def fetch(key, cid):
    status, body = request("GET", f"{API_BASE}/api/v1/app-conversations?ids={cid}", key)
    if status != 200:
        return None
    if isinstance(body, list):
        return body[0] if body else None
    return body if isinstance(body, dict) and body.get("id") else None


def pinned(key, cid, repo=""):
    """The conversation named by --pin, when it is still worth continuing.

    A pin that belongs to another repository is refused: the pin exists to
    keep THIS repository's chat alive, and a hand-edited or copied id would
    otherwise move the whole loop onto an unrelated conversation.
    """
    conv = fetch(key, norm(cid))
    if not conv:
        return None, "the pinned conversation is not visible to this key"
    if str(conv.get("sandbox_status") or "").upper() == "MISSING":
        return None, "the pinned conversation has a MISSING sandbox"
    owner = conv.get("selected_repository")
    if repo and owner and owner.lower() != repo.lower():
        return None, "the pinned conversation belongs to %s, not %s" % (owner, repo)
    return conv, "pinned"


def pin_superseded(key, repo, conv):
    """A chat the user has started more recently is running; follow it.

    The pin exists so two live chats cannot bounce the prompt back and forth,
    and that still holds: a conversation only takes over when it is running
    AND its updated_at is fresher than the pin's.  Right after this keeper
    posts a continuation the chosen chat becomes the freshest one, so the pin
    is stable; the moment the user types in another chat, that chat is fresher
    and the loop moves there.

    Being "running" alone is not enough any more.  The keeper's own
    continuation makes the pinned chat run for minutes, and the old rule
    ("a running pin never yields") therefore meant a hand-started replacement
    chat could never take over.
    """
    pin_id = norm(conv.get("id"))
    pin_age = age_seconds(conv.get("updated_at"))
    for it in all_conversations(key, repo)[:5]:
        if norm(it.get("id")) == pin_id:
            continue
        if str(it.get("sandbox_status") or "").upper() == "MISSING":
            continue
        if str(it.get("execution_status") or "").lower() != "running":
            continue
        if age_seconds(it.get("updated_at")) + 30 > pin_age:
            other = fetch(key, it.get("id"))
            if other:
                return other
    return None


def choose(key, repo):
    """The conversation to keep alive, with the reason for choosing it."""
    cands = all_conversations(key, repo)
    if not cands:
        return None, "no conversation for this repository"
    log(f"{len(cands)} conversation(s) for {repo}")
    for it in cands[:10]:
        log("  %s upd=%s exec=%s sandbox=%s"
            % (it.get("id"), str(it.get("updated_at"))[:19],
               it.get("execution_status"), it.get("sandbox_status")))
    usable = [it for it in cands
              if str(it.get("sandbox_status") or "").upper() != "MISSING"]
    if not usable:
        return None, "every conversation has a MISSING sandbox"
    for it in usable:
        conv = fetch(key, it.get("id"))
        if conv and str(conv.get("execution_status") or "").lower() == "running":
            return conv, "running now"
    conv = fetch(key, usable[0].get("id"))
    if conv is None:
        return None, "could not read the newest conversation"
    return conv, "newest usable"


def workspace_of(conv, fallback):
    """The workspace path the sandbox actually has, not the one we remember.

    A rebuilt sandbox can mount the repo somewhere else (this conversation moved
    from /home/z/my-project to /workspace/project/...), and touching the old
    path returns 404 without failing the run, so the reaper would win silently.
    """
    for repo in conv.get("repositories") or []:
        path = (repo or {}).get("path")
        if path:
            return path
    return fallback


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--workspace", default="/workspace/project/AI-GD-2.011-Reconstruction")
    ap.add_argument("--min-idle", type=int, default=120,
                    help="seconds of quiet before a continuation is posted")
    ap.add_argument("--touch-after", type=int, default=240,
                    help="seconds of quiet before the sandbox is touched")
    ap.add_argument("--verify-seconds", type=int, default=60)
    ap.add_argument("--pin", default=os.environ.get("PINNED_CONVERSATION_ID", ""),
                    help="conversation to continue; falls back to the newest "
                         "usable one for --repo when it is gone")
    ap.add_argument("--follow-running", action="store_true",
                    help="let a running conversation for --repo take over the "
                         "pin (default: the pin is sticky)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    key = os.environ.get("OPENHANDS_API_KEY", "")
    if not key:
        log("OPENHANDS_API_KEY is not set")
        return 2

    conv, why = (None, "no pin")
    if args.pin:
        conv, why = pinned(key, args.pin, args.repo)
        if conv is None:
            log(f"pin {args.pin} unusable ({why}) - falling back to the newest conversation")
        else:
            newer = pin_superseded(key, args.repo, conv) if args.follow_running else None
            if newer is not None:
                log(f"pin {args.pin} was superseded by {dash(newer.get('id'))}"
                    " - following the fresher running chat (--follow-running)")
                conv, why = newer, "live chat"
            else:
                log(f"pin {args.pin} is live (sticky: another chat cannot take it)")
    if conv is None:
        conv, why = choose(key, args.repo)
    if conv is None:
        log(f"nothing to continue: {why}")
        return 0

    cid = dash(conv.get("id"))
    exec_status = str(conv.get("execution_status") or "")
    sandbox_status = str(conv.get("sandbox_status") or "").upper()
    sandbox_id = conv.get("sandbox_id") or ""
    conv_url = conv.get("conversation_url") or ""
    skey = conv.get("session_api_key") or ""
    idle = age_seconds(conv.get("updated_at"))
    workspace = workspace_of(conv, args.workspace)
    log(f"chose {cid} ({why}): exec={exec_status} sandbox={sandbox_status} idle={idle}s")
    if workspace != args.workspace:
        log(f"workspace {workspace} (conversation), not {args.workspace}")

    if sandbox_status == "PAUSED" and sandbox_id and not args.dry_run:
        status, body = request("POST", f"{API_BASE}/api/v1/sandboxes/{sandbox_id}/resume", key)
        log(f"resume {sandbox_id} -> HTTP {status}")
        time.sleep(5)

    if conv_url and idle >= args.touch_after:
        target = conv_url + "/file/create_directory?path=" + urllib.parse.quote(workspace)
        if args.dry_run:
            log(f"dry-run: would touch {workspace}")
        else:
            status, _ = request("POST", target, key, headers={"X-Session-API-Key": skey}, timeout=25)
            log(f"touch {workspace} -> HTTP {status}")

    if exec_status.lower() == "running":
        log("an agent is already running - nothing to prompt")
        return 0
    if idle < args.min_idle:
        log(f"idle {idle}s < {args.min_idle}s - leaving it alone")
        return 0

    payload = {"role": "user",
               "content": [{"type": "text",
                            "text": PROMPT.format(workspace=workspace, repo=args.repo)}],
               "run": True}
    if args.dry_run:
        log("dry-run: would post the continuation prompt")
        return 0

    for attempt in range(1, 4):
        status, body = request("POST", f"{API_BASE}/api/v1/app-conversations/{cid}/send-message", key, payload)
        log(f"send-message -> HTTP {status} (attempt {attempt})")
        if 200 <= status < 300:
            break
        if status in (0, 429) or 500 <= status < 600:
            time.sleep(15)
            continue
        log(f"::error::send-message refused (HTTP {status}): {str(body)[:200]}")
        return 1
    else:
        log("::error::send-message failed after 3 attempts")
        return 1

    deadline = time.time() + args.verify_seconds
    while time.time() < deadline:
        time.sleep(10)
        again = fetch(key, cid)
        st = str((again or {}).get("execution_status") or "")
        log(f"verify: execution_status={st}")
        if st.lower() == "running":
            log("continuation started")
            return 0
    log("::warning::posted a continuation but execution_status never became running")
    return 0


if __name__ == "__main__":
    sys.exit(main())
