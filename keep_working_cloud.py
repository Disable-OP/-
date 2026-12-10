#!/usr/bin/env python3
"""Keep an OpenHands Cloud conversation working from outside its sandbox.

The in-sandbox ``keep_working.py`` dies when the sandbox is paused or replaced.
This script uses the public OpenHands Cloud API instead, so it can run on any
always-on machine (a laptop, a small VPS, or a GitHub Actions runner):

  * it polls the existing app conversation, never creates a new one;
  * if the sandbox is PAUSED it calls the resume endpoint for the SAME sandbox;
  * it reads ``/server_info`` from the sandbox and touches a file endpoint
    before ``idle_time`` reaches the platform's own reap threshold, so the
    runtime is never paused just because no browser tab is open;
  * after the conversation has been stopped for --idle-seconds it posts a
    continuation prompt to the SAME conversation and starts a run;
  * if the target conversation's sandbox is already gone (MISSING) it can
    switch to the newest live conversation for the same repository instead of
    polling a corpse.

It does not spawn sub-agents or child conversations.

Why the touch matters
---------------------
``runtime-api`` reaps a sandbox roughly when the agent-server's
``/server_info`` ``idle_time`` reaches ``runtime_idle_timeout_seconds``
(1200 s = 20 min on Cloud). A plain ``GET /server_info`` does NOT reset that
timer. File, git and bash endpoints do. ``POST .../file/create_directory`` is
idempotent and side-effect free, so it is the cheapest safe heartbeat.

Typical use:

    export OPENHANDS_API_KEY=...
    # Prefer discovery so a new chat is followed without editing anything:
    python3 keep_working_cloud.py --check --prefer-newest \
        --repo Disable-OP/Client-10082-Reconstructio \
        --prompt-file .github/prompts/client-10082-continue.txt
    nohup python3 keep_working_cloud.py --prefer-newest \
        --repo Disable-OP/Client-10082-Reconstructio \
        --prompt-file .github/prompts/client-10082-continue.txt \
        > .watchdog-cloud.log 2>&1 &

Pinned ids go stale: 90d0c82c-de18-4621-87e9-2788ed9e6238 was the 2026-11-30
conversation and its sandbox is gone.  Pass --conversation-id only for a one-off
run against a known chat.

For a finite run (for example a GitHub Actions job):

    python3 keep_working_cloud.py --duration 720

The API key is read from OPENHANDS_API_KEY, --api-key-file, or --api-key.
Never commit the key.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_BASE_URL = "https://app.all-hands.dev"
DEFAULT_PROMPT = """CONTINUE THE RECONSTRUCTION. You stopped, so this is an automatic continuation.

You are the same agent in the same conversation and the same workspace. Do not spawn sub-agents, child conversations, or new sandboxes: they get separate environments and lose this context. Work directly in this conversation with the terminal and file tools.

Resume from the current repository state:
1. Read analysis/WAVE_BRIEF.md and reconstructed/HANDOFF_2026-11-15.md if you have not already.
2. Pick the next unfinished reconstruction unit or the next failing/unknown address.
3. Make concrete progress now: transcribe bodies from the 10082 disassembly, keep `// Original: libBlockMan.so!0x... (N bytes)` anchors, record BINARY WINS, and mark honest BODY PENDING reasons.
4. Update your report under analysis/ when you finish a meaningful slice.
5. Do not stop after a plan. Execute the work and verify it.

Do not ask for permission to continue. Continue working until this run is genuinely blocked, then leave a precise note for the next continuation."""

STOP_STATUSES = {
    "idle",
    "finished",
    "error",
    "stuck",
    "paused",
    "waiting_for_confirmation",
}

LIVE_STATUSES = ("RUNNING", "STARTING")


def log(message: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def auto_keepalive_seconds(idle_timeout: float | None) -> float:
    """Touch well before the platform reaps the sandbox."""
    if not idle_timeout or idle_timeout <= 0:
        return 300.0
    return max(60.0, min(300.0, idle_timeout / 4.0))


class CloudApi:
    def __init__(self, base_url: str, api_key: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 30,
    ) -> tuple[int, Any]:
        data = None
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        url = path if path.startswith(("http://", "https://")) else f"{self.base_url}{path}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read()
                return response.status, json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            body = exc.read()
            try:
                detail = json.loads(body) if body else {}
            except ValueError:
                detail = body.decode("utf-8", "replace")
            return exc.code, detail

    def conversation(self, conversation_id: str) -> dict[str, Any] | None:
        status, body = self.request(
            "GET", f"/api/v1/app-conversations?ids={conversation_id}"
        )
        if status != 200:
            raise RuntimeError(f"GET conversation failed ({status}): {body}")
        if not isinstance(body, list) or not body:
            return None
        return body[0]

    def search_conversations(self, limit: int = 100) -> list[dict[str, Any]]:
        status, body = self.request(
            "GET", f"/api/v1/app-conversations/search?limit={int(limit)}"
        )
        if status != 200:
            raise RuntimeError(f"search conversations failed ({status}): {body}")
        items = body.get("items") if isinstance(body, dict) else body
        return [item for item in (items or []) if isinstance(item, dict)]

    def resume_sandbox(self, sandbox_id: str) -> tuple[int, Any]:
        return self.request("POST", f"/api/v1/sandboxes/{sandbox_id}/resume")

    def send_continuation(
        self, conversation_id: str, prompt: str
    ) -> tuple[int, Any]:
        payload = {
            "role": "user",
            "content": [{"type": "text", "text": prompt}],
            "run": True,
        }
        return self.request(
            "POST",
            f"/api/v1/app-conversations/{conversation_id}/send-message",
            payload,
        )

    def server_info(
        self, conversation_url: str, session_api_key: str | None
    ) -> dict[str, Any] | None:
        origin = conversation_origin(conversation_url)
        if not origin:
            return None
        headers = {}
        if session_api_key:
            headers["X-Session-API-Key"] = session_api_key
        try:
            status, body = self.request(
                "GET", f"{origin}/server_info", extra_headers=headers, timeout=15
            )
        except Exception:
            return None
        if status != 200 or not isinstance(body, dict):
            return None
        return body

    def touch_sandbox(
        self, conversation_url: str, session_api_key: str | None, path: str
    ) -> int:
        """Reset the agent-server idle clock without changing any state."""
        query = urllib.parse.urlencode({"path": path})
        headers = {}
        if session_api_key:
            headers["X-Session-API-Key"] = session_api_key
        try:
            status, _ = self.request(
                "POST",
                f"{conversation_url.rstrip('/')}/file/create_directory?{query}",
                extra_headers=headers,
                timeout=20,
            )
        except Exception as exc:
            log(f"keepalive touch failed: {exc}")
            return 0
        return status


def conversation_origin(conversation_url: str | None) -> str | None:
    if not conversation_url:
        return None
    parts = urllib.parse.urlsplit(conversation_url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def workspace_path(conversation: dict[str, Any], override: str | None) -> str:
    if override:
        return override
    for repo in conversation.get("repositories") or []:
        path = repo.get("path")
        if path:
            return str(path)
    return "/workspace"


def discover_conversation(
    api: CloudApi, repo: str | None, exclude: str | None
) -> dict[str, Any] | None:
    """Newest live conversation for the repository, preferring a running one."""
    try:
        items = api.search_conversations()
    except Exception as exc:
        log(f"conversation discovery failed: {exc}")
        return None
    candidates = [
        item
        for item in items
        if item.get("id") != exclude
        and item.get("sandbox_status") in LIVE_STATUSES + ("PAUSED",)
        and not item.get("parent_conversation_id")
        and (not repo or item.get("selected_repository") == repo)
    ]
    # Newest *created* chat, not newest activity: an older conversation kept
    # alive by its own watchdog has a fresher updated_at and would win.
    candidates.sort(
        key=lambda item: item.get("created_at") or item.get("updated_at") or "",
        reverse=True,
    )
    for wanted in (LIVE_STATUSES, ("PAUSED",)):
        for item in candidates:
            if item.get("sandbox_status") in wanted:
                return item
    return None


def discover_with_wait(
    api: CloudApi, repo: str | None, exclude: str | None, wait: float
) -> dict[str, Any] | None:
    """Discovery retried for `wait` seconds.

    A brand-new chat can appear in search before `selected_repository` is populated, so a
    single immediate lookup misses it and the chained watchdog exits 2.  Retrying covers the
    gap without pinning an id that goes stale on the next chat.
    """
    deadline = time.monotonic() + max(0.0, wait)
    while True:
        found = discover_conversation(api, repo, exclude)
        if found or time.monotonic() >= deadline:
            return found
        log(f"no live conversation for {repo} yet; retrying in 15s")
        time.sleep(15)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Keep an OpenHands Cloud conversation working through the public API."
    )
    parser.add_argument(
        "--base-url",
        default=os.environ.get("OPENHANDS_BASE_URL", DEFAULT_BASE_URL),
        help=f"OpenHands Cloud base URL (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--conversation-id",
        default=os.environ.get("OH_CONVERSATION_ID")
        or os.environ.get("CONVERSATION_ID"),
        help="Conversation to keep working (or set OH_CONVERSATION_ID)",
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("OH_REPO"),
        help="Repository filter used when discovering a replacement conversation",
    )
    parser.add_argument(
        "--discover",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Switch to the newest live conversation for --repo when the target is gone (default: on)",
    )
    parser.add_argument(
        "--discover-wait",
        type=float,
        default=0.0,
        help="Retry conversation discovery for this many seconds before giving up (default: 0)",
    )
    parser.add_argument(
        "--prefer-newest",
        action="store_true",
        help="At startup, follow the newest live conversation for --repo instead of --conversation-id",
    )
    parser.add_argument(
        "--api-key-file", help="File containing the OpenHands API key"
    )
    parser.add_argument(
        "--idle-seconds",
        type=float,
        default=15.0,
        help="Seconds without a running conversation before continuing (default: 15)",
    )
    parser.add_argument(
        "--poll-seconds",
        type=float,
        default=10.0,
        help="Status poll interval (default: 10)",
    )
    parser.add_argument(
        "--keepalive-seconds",
        type=float,
        default=0.0,
        help="Touch the sandbox when /server_info idle_time reaches this; 0 derives it from runtime_idle_timeout_seconds (default: 0)",
    )
    parser.add_argument(
        "--touch-path",
        help="Absolute path passed to create_directory for the keepalive (default: the conversation workspace)",
    )
    parser.add_argument(
        "--min-prompt-interval",
        type=float,
        default=60.0,
        help="Minimum seconds between continuation prompts (default: 60)",
    )
    parser.add_argument(
        "--max-prompts",
        type=int,
        default=0,
        help="Stop after this many prompts; 0 means unlimited (default: 0)",
    )
    parser.add_argument(
        "--auth-backoff",
        type=float,
        default=240.0,
        help="Seconds to sleep after a rejected key, so the chain cannot hot-loop (default: 240)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Stop after this many seconds; 0 means forever (default: 0)",
    )
    parser.add_argument(
        "--prompt-file",
        help="Read the continuation prompt from this file instead of the built-in prompt",
    )
    parser.add_argument(
        "--no-resume",
        action="store_true",
        help="Do not call the sandbox resume endpoint",
    )
    parser.add_argument(
        "--no-touch",
        action="store_true",
        help="Do not send keepalive touches",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report when a prompt or touch would be sent, but do not send it",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Print the conversation/sandbox status and exit",
    )
    parser.add_argument(
        "--touch-only",
        action="store_true",
        help="Force one keepalive touch (and resume if paused), then exit without prompting",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Send at most one continuation prompt, then exit",
    )
    return parser.parse_args()


def resolve_api_key(args: argparse.Namespace) -> str:
    if args.api_key_file:
        value = Path(args.api_key_file).read_text(encoding="utf-8").strip()
        if value:
            return value
    value = os.environ.get("OPENHANDS_API_KEY", "").strip()
    if value:
        return value
    raise SystemExit(
        "Cannot find the OpenHands API key. Set OPENHANDS_API_KEY or pass --api-key-file."
    )


def report(api: CloudApi, conversation: dict[str, Any], args: argparse.Namespace) -> None:
    conversation_url = conversation.get("conversation_url")
    info = None
    if conversation_url and conversation.get("sandbox_status") == "RUNNING":
        info = api.server_info(conversation_url, conversation.get("session_api_key"))
    idle_timeout = info.get("runtime_idle_timeout_seconds") if info else None
    threshold = args.keepalive_seconds or auto_keepalive_seconds(idle_timeout)
    log(
        "id={} sandbox_status={} execution_status={} sandbox_id={}".format(
            conversation.get("id"),
            conversation.get("sandbox_status"),
            conversation.get("execution_status"),
            conversation.get("sandbox_id"),
        )
    )
    log(
        "idle_time={} runtime_idle_timeout_seconds={} keepalive_seconds={}".format(
            info.get("idle_time") if info else None,
            idle_timeout,
            threshold,
        )
    )


def main() -> int:
    args = parse_args()
    api = CloudApi(args.base_url, resolve_api_key(args))
    prompt = DEFAULT_PROMPT
    if args.prompt_file:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8")

    target = args.conversation_id
    if args.repo and (args.prefer_newest or not target):
        found = discover_with_wait(api, args.repo, None, args.discover_wait)
        if found:
            log(
                f"prefer-newest: using {found.get('id')} "
                f"({found.get('sandbox_status')}) for {args.repo}"
            )
            target = str(found.get("id"))
        elif args.prefer_newest:
            log(f"prefer-newest: no live conversation for {args.repo}; keeping {target}")
    elif args.prefer_newest:
        log("prefer-newest ignored: --repo is required")
    if not target:
        # Discovery already ran and returned nothing.  Distinguish "the repo has
        # no live chat" from "the key is dead": the second must be loud and must
        # back off, or the always-on chain becomes a 30 s hot loop.
        try:
            api.search_conversations(limit=1)
        except Exception as exc:
            text = str(exc)
            if "401" in text or "403" in text or "NoCredentialsError" in text:
                log(
                    "::error::OPENHANDS_API_KEY is rejected by the API (401/403). "
                    "Rotate the repository secret; the watchdog cannot prompt or "
                    "keep the sandbox alive until then."
                )
                if args.auth_backoff > 0:
                    log(f"backing off {args.auth_backoff}s before exiting")
                    time.sleep(args.auth_backoff)
                return 3
        log("no live conversation to watch; pass --conversation-id or --repo")
        return 2
    log(f"base_url={args.base_url} conversation={target}")

    if args.check:
        conversation = api.conversation(target) if target else None
        if conversation is None:
            found = discover_conversation(api, args.repo, target)
            # Search results omit conversation_url/session_api_key; refetch.
            conversation = api.conversation(str(found.get("id"))) if found else None
        if conversation is None:
            log("no live conversation found")
            return 2
        report(api, conversation, args)
        return 0

    log(
        f"idle_seconds={args.idle_seconds} poll_seconds={args.poll_seconds} "
        f"dry_run={args.dry_run} once={args.once} duration={args.duration}"
    )

    stopping = False

    def handle_signal(_signum: int, _frame: Any) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    started_at = time.monotonic()

    def poll_sleep() -> None:
        delay = args.poll_seconds
        if args.duration:
            remaining = args.duration - (time.monotonic() - started_at)
            if remaining <= 0:
                return
            delay = min(delay, remaining)
        time.sleep(delay)

    idle_since: float | None = None
    last_prompt_at = 0.0
    prompts_sent = 0
    last_resume_at = 0.0
    last_status_key: tuple[Any, Any, Any] | None = None
    last_status_log = 0.0
    touch_count = 0
    touch_path_override = args.touch_path
    auth_failures = 0

    while not stopping:
        if args.duration and time.monotonic() - started_at >= args.duration:
            log(f"duration reached ({args.duration}s)")
            break

        try:
            conversation = api.conversation(target) if target else None
            auth_failures = 0
        except Exception as exc:  # keep the watchdog alive through transient errors
            # A revoked or expired key is not transient: every poll fails the same
            # way, the loop never learns the conversation stopped, and the job
            # still exits 0 - which is how a watchdog can look healthy for hours
            # while nothing is being prompted.  Fail the step so the run goes red.
            text = str(exc)
            if "401" in text or "403" in text or "NoCredentialsError" in text:
                auth_failures += 1
                log(f"status check failed ({auth_failures}/3): {text}")
                if auth_failures >= 3:
                    log(
                        "::error::OPENHANDS_API_KEY is rejected by the API "
                        "(401/403). Rotate the repository secret; the watchdog "
                        "cannot prompt or keep the sandbox alive until then."
                    )
                    # The chain job dispatches a replacement run as soon as this
                    # one ends.  Without a backoff a rejected key turns the
                    # watchdog into a ~40 s hot loop that burns Actions minutes
                    # and never does any work.
                    if args.auth_backoff > 0:
                        log(f"backing off {args.auth_backoff}s before exiting")
                        time.sleep(args.auth_backoff)
                    return 3
            else:
                log(f"status check failed: {text}")
            poll_sleep()
            continue

        if conversation is None:
            replacement = (
                discover_conversation(api, args.repo, target)
                if args.discover
                else None
            )
            if replacement is None:
                log(f"conversation {target} not found and no replacement is live")
                return 2
            log(
                f"conversation {target} is gone; switching to "
                f"{replacement.get('id')} ({replacement.get('sandbox_status')})"
            )
            target = str(replacement.get("id"))
            continue

        sandbox_status = str(conversation.get("sandbox_status", "unknown"))
        status = conversation.get("execution_status")
        sandbox_id = conversation.get("sandbox_id")

        if sandbox_status == "MISSING":
            replacement = (
                discover_conversation(api, args.repo, target)
                if args.discover
                else None
            )
            if replacement is None:
                log(
                    f"conversation {target} has no sandbox and no replacement is "
                    "live; refusing to poll a dead conversation"
                )
                return 2
            log(
                f"conversation {target} has no sandbox; switching to "
                f"{replacement.get('id')} ({replacement.get('sandbox_status')})"
            )
            target = str(replacement.get("id"))
            continue

        now = time.monotonic()
        status_key = (sandbox_status, status, sandbox_id)
        if status_key != last_status_key or now - last_status_log >= 60:
            log(
                f"sandbox_status={sandbox_status} execution_status={status} "
                f"sandbox_id={sandbox_id}"
            )
            last_status_key = status_key
            last_status_log = now

        if sandbox_status == "PAUSED" and not args.no_resume:
            if now - last_resume_at >= 60:
                code, body = api.resume_sandbox(str(sandbox_id))
                last_resume_at = now
                log(f"resume sandbox {sandbox_id} -> {code}: {body}")
            poll_sleep()
            continue

        if sandbox_status != "RUNNING":
            log(f"sandbox not running (status={sandbox_status}); waiting")
            poll_sleep()
            continue

        conversation_url = conversation.get("conversation_url")
        session_api_key = conversation.get("session_api_key")
        if conversation_url and session_api_key and not args.no_touch:
            info = api.server_info(conversation_url, session_api_key)
            if info:
                idle_time = info.get("idle_time")
                idle_timeout = info.get("runtime_idle_timeout_seconds")
                threshold = args.keepalive_seconds or auto_keepalive_seconds(
                    idle_timeout
                )
                due = args.touch_only or (
                    idle_time is not None and float(idle_time) >= threshold
                )
                if due:
                    if args.dry_run:
                        log(
                            f"[dry-run] would touch sandbox (idle={idle_time}s "
                            f"threshold={threshold}s)"
                        )
                    else:
                        path = workspace_path(conversation, touch_path_override)
                        code = api.touch_sandbox(
                            conversation_url, session_api_key, path
                        )
                        touch_count += 1
                        log(
                            f"keepalive touch #{touch_count} idle={idle_time}s "
                            f"threshold={threshold}s path={path} -> {code}"
                        )

        if args.touch_only:
            log("touch-only: done")
            break

        if status is None or status == "unknown":
            poll_sleep()
            continue

        status = str(status)
        if status == "running":
            idle_since = None
            poll_sleep()
            continue

        if status not in STOP_STATUSES:
            log(f"unexpected status {status!r}; treating as stopped")
        if idle_since is None:
            idle_since = now
            log(
                f"conversation stopped (status={status}); starting "
                f"{args.idle_seconds}s timer"
            )

        idle_for = now - idle_since
        cooldown_left = args.min_prompt_interval - (now - last_prompt_at)
        if idle_for < args.idle_seconds or cooldown_left > 0:
            poll_sleep()
            continue

        if args.max_prompts and prompts_sent >= args.max_prompts:
            log(f"max prompts reached ({args.max_prompts})")
            break

        if args.dry_run:
            log(
                f"[dry-run] would send continuation #{prompts_sent + 1} "
                f"(status={status})"
            )
            idle_since = now
            last_prompt_at = now
            prompts_sent += 1
        else:
            code, body = api.send_continuation(str(target), prompt)
            if code in (200, 201, 204):
                prompts_sent += 1
                last_prompt_at = now
                idle_since = None
                log(f"sent continuation #{prompts_sent}")
            elif code in (409, 429):
                log(f"conversation busy ({code}); not duplicating the prompt")
                last_prompt_at = now
                idle_since = None
            else:
                log(f"send failed ({code}): {body}")
                last_prompt_at = now

        if args.once:
            break
        poll_sleep()

    log("cloud watchdog stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
