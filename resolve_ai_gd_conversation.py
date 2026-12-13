#!/usr/bin/env python3
"""resolve_ai_gd_conversation.py — pick the conversation the watchdog continues.

The watchdog used to pin one conversation id forever, so starting a new chat for
this repository left the old (idle) chat being prompted while the new one was
ignored.  Then the pin was kept while it stayed alive, which had the same
effect for a user who moved to a new chat: the old sandbox was still RUNNING
for a few minutes and kept winning.

Rules, in order:
  1. --force uses --pinned as-is (an explicit workflow_dispatch input).
  2. The newest conversation for --repo (excluding --avoid) whose sandbox is
     RUNNING/STARTING/RESUMING or whose execution_status is running wins.
     This is the chat the user is actually in, so a new chat is followed
     automatically and no stale chat can keep the watchdog.
  3. --pin-first restores the old preference: keep the pin while it is live and
     only hand off when it is dead.  This is still too eager for a pinned chat
     whose sandbox is merely PAUSED: another live chat for the same repository
     wins and the watchdog silently continues the wrong conversation.
  3b. --always-pinned keeps the pin whenever the conversation still EXISTS,
     whatever its sandbox status (PAUSED is resumable), and only hands off when
     the pinned id is gone entirely.
  4. With no live chat at all, --pinned is kept (keep_working_cloud.py knows how
     to resume a paused sandbox).  Without a pin, the newest conversation for
     the repository is used so a paused chat is resumed instead of nothing.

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


def repo_conversations(base, key, repo, avoid):
    """All conversations for --repo, newest first."""
    status, body = api(base, key, "/api/v1/app-conversations/search?limit=100")
    if status != 200:
        log(f"search failed ({status}): {str(body)[:160]}")
        return []
    items = body.get("items") if isinstance(body, dict) else body
    cands = [
        it for it in (items or [])
        if isinstance(it, dict)
        and it.get("selected_repository") == repo
        and norm(it.get("id")) not in avoid
    ]
    cands.sort(key=lambda it: str(it.get("updated_at") or it.get("created_at") or ""), reverse=True)
    return cands


def first_live(base, key, cands):
    for it in cands:
        conv = get_conv(base, key, it.get("id"))
        if is_live(conv):
            return conv
    return None


def first_running(base, key, cands):
    """The conversation an agent is executing in right now, newest first.

    A fresh session is often started for the same repository while its
    predecessor stays PAUSED but resumable.  Following the RUNNING one keeps the
    watchdog on the chat that is actually being worked in; when nothing is
    running it falls back to the normal live/pinned rules.
    """
    for it in cands:
        conv = get_conv(base, key, it.get("id"))
        if conv and str(conv.get("execution_status") or "").lower() == "running":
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
    ap.add_argument("--prefer-running", action="store_true",
                    help="follow the conversation with execution_status=running, "
                         "else the pinned/live rules")
    ap.add_argument("--pin-first", action="store_true",
                    help="keep the pin while it is live (old behaviour)")
    ap.add_argument("--newest", action="store_true",
                    help="follow the newest conversation for --repo by created_at "
                         "(MISSING excluded); the pin is only a fallback")
    ap.add_argument("--always-pinned", action="store_true",
                    help="keep the pin whenever it exists, even when PAUSED; "
                         "hand off only when the conversation is gone")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    key = os.environ.get(args.api_key_env, "")
    avoid = {norm(x) for x in args.avoid.replace(";", ",").split(",") if x.strip()}
    pinned = dash(args.pinned) if args.pinned else ""
    choice, reason = pinned, "pinned"

    if not key:
        reason = "no API key; keeping the pin"
    elif args.force and pinned:
        reason = "explicit pin (dispatch input)"
    else:
        cands = repo_conversations(args.api_base, key, args.repo, avoid)
        if args.newest and pinned:
            usable = [it for it in cands
                      if str(it.get("sandbox_status") or "").upper() != "MISSING"]
            if usable:
                newest = max(usable, key=lambda it: str(it.get("created_at") or it.get("updated_at") or ""))
                nid = dash(newest.get("id"))
                if norm(nid) != norm(pinned):
                    choice = nid
                    reason = ("newest: %s (created %s) supersedes the pin"
                              % (nid, newest.get("created_at")))
                else:
                    reason = "newest: the pin already is the newest conversation"
            else:
                reason = "newest: no usable conversation for this repo; keeping the pin"
        elif args.always_pinned and pinned:
            conv = get_conv(args.api_base, key, pinned)
            if conv is not None:
                reason = ("always-pinned: pinned exists (sandbox=%s, exec=%s)"
                          % (conv.get("sandbox_status"), conv.get("execution_status")))
            else:
                found = first_live(args.api_base, key, cands)
                if found and norm(found.get("id")) != norm(pinned):
                    choice = dash(found.get("id"))
                    reason = "always-pinned: pinned is gone; newest live chat"
                else:
                    reason = "always-pinned: pinned is gone and no live chat; keeping the pin"
        elif args.pin_first and pinned:
            conv = get_conv(args.api_base, key, pinned)
            if is_live(conv):
                reason = f"pin-first: pinned is live (sandbox={conv.get('sandbox_status')})"
            else:
                found = first_live(args.api_base, key, cands)
                if found and norm(found.get("id")) != norm(pinned):
                    choice = dash(found.get("id"))
                    reason = "pin-first: pinned is not live; handing off to the newest live chat"
                else:
                    reason = "pin-first: pinned is not live and no live chat; keeping the pin"
        else:
            found = (first_running(args.api_base, key, cands)
                     if args.prefer_running else None)
            running_pick = found is not None
            found = found or first_live(args.api_base, key, cands)
            if found:
                choice = dash(found.get("id"))
                same = bool(pinned) and norm(choice) == norm(pinned)
                if same:
                    reason = "newest live chat is the pin"
                elif running_pick:
                    reason = (f"running chat (pin {pinned} is not running)"
                              if pinned else "running chat")
                elif pinned:
                    reason = f"newest live chat (pin {pinned} is not the newest)"
                else:
                    reason = "newest live chat"
            elif pinned:
                reason = "no live chat; keeping the pin (it can be resumed)"
            elif cands:
                choice = dash(cands[0].get("id"))
                reason = "no live chat; resuming the newest conversation for the repo"
            else:
                reason = "no conversation found for this repo"

    # Machine-readable handoff marker for the workflow's pin guard: 1 means the
    # resolver deliberately left the pin (a running chat, or the pin is no
    # longer usable and a live chat exists).  The guard only trusts an answer
    # that carries this marker, so a half-failed search cannot move the
    # watchdog onto an unrelated chat.
    handoff = 1 if (choice and pinned and norm(choice) != norm(pinned)) else 0
    log(f"repo={args.repo} pinned={pinned or '-'} choice={choice or '-'} "
        f"handoff={handoff} :: {reason}")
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
