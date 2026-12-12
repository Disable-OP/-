#!/usr/bin/env python3
"""resolve_ai_gd_conversation.py — pick the conversation the watchdog continues.

The watchdog used to pin one conversation id forever, so starting a new chat for
this repository left the old (idle) chat being prompted while the new one was
ignored.  This resolver keeps the pin while it is alive and hands off to the
newest live chat for the repository when it is not.

Rules, in order:
  1. --force / --pinned is used as-is (an explicit workflow_dispatch input).
  2. The pinned conversation is kept when its sandbox is RUNNING or its
     execution_status is running.
  3. Otherwise the newest conversation for --repo (excluding --avoid) whose
     sandbox is RUNNING or whose execution is running is used instead.
  4. Otherwise the pin is kept: keep_working_cloud.py knows how to resume a
     paused sandbox, and a handoff to a dead chat would be worse.

Writes `OH_CONVERSATION_ID=<dashed-id>` to --github-env (default $GITHUB_ENV)
so the later workflow steps inherit the choice.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

LIVE_SANDBOX = {"RUNNING", "STARTING", "RESUMING"}


def log(msg):
    print(f"[resolve] {msg}", flush=True)


def api(base, key, path, timeout=30):
    req = urllib.request.Request(
        f"{base.rstrip('/')}{path}",
        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body) if body else {}
        except ValueError:
            return e.code, {}
    except Exception as e:  # transport failures must not fail the workflow
        return 0, {"error": str(e)}


def norm(cid):
    return str(cid or "").replace("-", "").lower()


def dash(cid):
    cid = norm(cid)
    return f"{cid[:8]}-{cid[8:12]}-{cid[12:16]}-{cid[16:20]}-{cid[20:]}" if len(cid) == 32 else cid


def is_live(conv):
    if not isinstance(conv, dict) or not conv:
        return False
    if str(conv.get("execution_status") or "").lower() == "running":
        return True
    return str(conv.get("sandbox_status") or "").upper() in LIVE_SANDBOX


def get_conv(base, key, cid):
    status, body = api(base, key, f"/api/v1/app-conversations?ids={cid}")
    if status != 200:
        return None
    if isinstance(body, list):
        return body[0] if body else None
    return body if isinstance(body, dict) and body.get("id") else None


def newest_live(base, key, repo, avoid):
    status, body = api(base, key, "/api/v1/app-conversations/search?limit=100")
    if status != 200:
        log(f"search failed ({status}): {str(body)[:160]}")
        return None
    items = body.get("items") if isinstance(body, dict) else body
    cands = [
        it for it in (items or [])
        if isinstance(it, dict)
        and it.get("selected_repository") == repo
        and norm(it.get("id")) not in avoid
    ]
    cands.sort(key=lambda it: str(it.get("updated_at") or it.get("created_at") or ""), reverse=True)
    for it in cands:
        conv = get_conv(base, key, it.get("id"))
        if is_live(conv):
            return conv
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--pinned", default="")
    ap.add_argument("--avoid", default="")
    ap.add_argument("--api-base", default=os.environ.get("OPENHANDS_API_BASE", "https://app.all-hands.dev"))
    ap.add_argument("--api-key-env", default="OPENHANDS_API_KEY")
    ap.add_argument("--github-env", default=os.environ.get("GITHUB_ENV", ""))
    ap.add_argument("--force", action="store_true", help="use --pinned unconditionally")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    key = os.environ.get(args.api_key_env, "")
    avoid = {norm(x) for x in args.avoid.replace(";", ",").split(",") if x.strip()}
    pinned = dash(args.pinned) if args.pinned else ""
    choice, reason = pinned, "pinned"

    if not key:
        reason = "no API key; keeping the pin"
    elif not pinned or args.force:
        reason = "explicit pin" if pinned else "no pin"
    else:
        conv = get_conv(args.api_base, key, pinned)
        if is_live(conv):
            reason = f"pinned is live (sandbox={conv.get('sandbox_status')} exec={conv.get('execution_status')})"
        else:
            found = newest_live(args.api_base, key, args.repo, avoid)
            if found and norm(found.get("id")) != norm(pinned):
                choice = dash(found.get("id"))
                reason = (
                    f"pinned is not live ({(conv or {}).get('sandbox_status') or 'missing'}); "
                    f"handing off to the newest live chat"
                )
            else:
                reason = "pinned is not live and no newer live chat; keeping the pin"

    log(f"repo={args.repo} pinned={pinned or '-'} choice={choice or '-'} :: {reason}")
    if args.github_env and not args.dry_run:
        with open(args.github_env, "a", encoding="utf-8") as fh:
            fh.write(f"OH_CONVERSATION_ID={choice}\n")
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(f"* conversation: `{choice}` ({reason})\n")
    print(choice)
    return 0


if __name__ == "__main__":
    sys.exit(main())
