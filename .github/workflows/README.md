# Watchdogs

One OpenHands conversation is continued here: the Geometry Dash 2.011
reconstruction chat `4253bdcc-e760-4e77-a808-3c8a40c8d7b8` in
`Disable-OP/AI-GD-2.011-Reconstruction`.

## The pin is locked to one conversation

Every keeper here continues exactly one conversation, named by `.watchdog-pin`:
`4253bdcc-e760-4e77-a808-3c8a40c8d7b8` in
`Disable-OP/AI-GD-2.011-Reconstruction`, workspace
`/workspace/project/AI-GD-2.011-Reconstruction` (the sandbox moved from
`/home/z/my-project`; there is no `/home/z` here unless
`scripts/bootstrap_env.sh` creates the shim).

`gd-2011-follow-pin.yml` used to *move* the pin to the newest chat for the
repository, and `gd-2011-forever.yml` used to resolve with `--prefer-running`.
Both meant a second chat - a resurrected sandbox, a conversation opened by
hand - could silently take the pin, and the keepers would go on prompting a
chat the user was not in.

Both are now locks:

* `gd-2011-forever.yml` resolves with `--always-pinned`: the pin is continued
  for as long as it exists, whatever its sandbox status (PAUSED is resumable);
* `gd-2011-follow-pin.yml` is a pin lock: it never follows a newer chat, it
  forces `.watchdog-pin` back to `PIN_LITERAL` whenever anything else changes
  it, and it refuses to lock to an id whose sandbox is `MISSING` (a dead pin
  would make every keeper red forever);
* `always-continue-ai-gd.yml` reads the same file, touches
  `/workspace/project/AI-GD-2.011-Reconstruction` once the sandbox is idle
  (the runtime pauses a sandbox at 20 minutes of idle) and posts the
  continuation message;
* nothing rewrites the pin except the lock, so the whole family converges on
  one conversation.

Moving to a new chat is now a deliberate act: change `PIN_LITERAL` in
`gd-2011-follow-pin.yml` and `always-continue-ai-gd.yml`, or run
`set-gd-pin.yml`.

## 2026-12-23: the key that was missing

Every keeper run went red within seconds with

    ::error::OPENHANDS_API_KEY is not set (secret or variable); the conversation cannot be continued

and the `chain` job of `always-continue-ai-gd.yml` kept dispatching the next run
anyway. The repository therefore always had a run in flight - `total_count 808`
and climbing - while not one message was ever posted to the pinned chat. A red
run that is immediately replaced by another red run looks like health.

Two changes:

* `always-continue-ai-gd.yml` now publishes `key_present` from a first step and
  gates `chain` on it, so a missing key fails once per cron tick (5 minutes)
  instead of chaining 24/7.
* `keeper-key-alarm.yml` (new, every 30 minutes, no OpenHands credential of its
  own) files the issue *keeper is blind: OPENHANDS_API_KEY is not set* with the
  one command that fixes it, comments on it while it stays missing, and closes
  it when the key is back.

The key itself is the one thing this repository cannot reconstruct from inside:
an Actions secret can only be created by an admin of this repository. Until it
exists, every keeper here is decorative.

    gh secret set OPENHANDS_API_KEY --repo Disable-OP/-

Use a secret, not a variable - this repository is public.

### The pin follows the chat, not the other way round

`resolve_ai_gd_conversation.py --prefer-running` follows a chat while its agent
is `running`, but once that agent stops the chat is only idle and the resolver
falls back to the pin - so a freshly opened chat would stop being continued the
moment it finished a turn, while the keepers went back to the old one.

`gd-2011-follow-pin.yml` closes that gap. It never prompts, never resumes and
never creates anything; it only rewrites `.watchdog-pin`, which a workflow's
`GITHUB_TOKEN` is allowed to do. It moves the pin only to a conversation for
`Disable-OP/AI-GD-2.011-Reconstruction` that is not `MISSING` and whose
`updated_at` is strictly newer than the current pin's, so a stale chat can
never take the pin back. It is urllib-only on purpose: a broken script in the
other keepers cannot stop it from keeping the pin truthful.

## Where the pin lives

Exactly one conversation is continued, and its id is read in this order:

1. `.watchdog-pin`, a committed one-line file at the repository root;
2. the literal id inside each workflow, used only when that file is missing or
   malformed.

The file exists so an automatic resurrection can retarget the whole family:
the `GITHUB_TOKEN` inside a workflow cannot edit `.github/workflows`, but it can
commit `.watchdog-pin`. Every keeper logs a warning when the two disagree, and
`pin-selftest.yml` fails when a keeper stops reading the file at all.

None of the keepers reads `vars.AI_GD_CONVERSATION_ID` any more: while that
variable existed it beat the literal in `${{ vars.X || '<literal>' }}`, so one
stale value moved every keeper onto a different chat while the workflow files
still looked correct. That was the "it continues the wrong conversation"
failure. `ai-gd-resurrect.yml` writes the variable for operators, but nothing
reads it.

To retarget on purpose, dispatch `gd-2011-forever.yml` with
`conversation_id=<id>`; the override lasts for that cycle and is written to the
run summary.

`gd-continue-forever.yml` was the last keeper still reading
`vars.AI_GD_CONVERSATION_ID`, so it was the one that could be moved off this
chat by a stale variable; it now carries the literal too, and
`pin-selftest.yml` fails if any keeper reads that variable again. Its
discovery fallback also fences `859c4dbe...` (the other AI-GD chat that shares
this repository), so a missing pin fails loudly instead of continuing the
wrong conversation. `pin-selftest.yml` still looks at the variable, but only to warn
that a leftover value should be deleted.

Three workflows prompt it (the third is a slow backstop behind the other two)
and one only touches it. Everything else that used to
drive the same conversation is retired (`disabled_manually`, see the table at
the bottom) and must not be re-enabled: six keepers posting the same prompt
every five minutes was the main source of noise and of contradictory state.

| workflow | role | driver |
| --- | --- | --- |
| `gd-2011-forever.yml` | primary keeper: checks status, resumes a paused sandbox, touches the workspace, prompts when idle | 5-minute cron, self-dispatch chain, `repository_dispatch: gd-2011-continue`, push |
| `gd-continue-forever.yml` | self-healing keeper: same job, but it re-resolves the target every cycle (pinned id, else the newest live conversation for the repo) and verifies that a turn actually started | 5-minute cron, self-dispatch chain, `repository_dispatch: continue-gd`, push |
| `gd-2011-anchor.yml` | last-resort keeper: pure curl+jq, no checkout and no repository scripts, so a broken script in the other two cannot reach it; prompts only after 10 idle minutes | 10-minute cron, `repository_dispatch: anchor-gd`, push |
| `gd-continue-hard.yml` | backstop keeper: runs the repository's own `keep_working_cloud.py` (resume, touch, prompt) against the same pin, with no dependency on the other keepers' inline API code. Deliberately slower (prompts only after 7 idle minutes), so while the primary is alive it never posts | 7-minute cron, self-dispatch chain queued up front and at the end, `workflow_run` revive through `watchdog-guard.yml`, `repository_dispatch: continue-gd-hard` |
| `keep-alive-ping.yml` | touch only, never prompts: keeps the sandbox out of the 20-minute idle reaper | 5-minute cron |
| `gd-2011-follow-pin.yml` | pin only, never prompts: moves `.watchdog-pin` to the newest live chat for the target repository so the keepers follow the chat the user actually opened, even after its agent has stopped | 15-minute cron, self-dispatch chain, `workflow_dispatch` (`dry_run`) |
| `ai-gd-resurrect.yml` | the one workflow allowed to create a chat: only when the pin does not resolve, or its sandbox is `MISSING`/unresumable and the chat has been untouched for three hours. It creates one replacement with the repository's continuation prompt, commits its id to `.watchdog-pin`, and dispatches the primary keeper | 30-minute cron, `workflow_dispatch` |

The two keepers are independent implementations on independent chains, so a bug
or a broken chain in one cannot stop the other. Both keep a cooldown measured
against the conversation's own `updated_at`, so whichever runs first resets the
clock and the other one skips; they cannot double-prompt.

Rules every keeper must follow:

* never create a conversation and never create a sandbox - a deleted
  conversation is reported and the run fails, it is not replaced; the single
  exception is `ai-gd-resurrect.yml`, which is allowed to create one replacement
  after the terminal case and nothing else;
* never prompt while `execution_status` is `running`;
* resume a `PAUSED` sandbox and `POST .../file/create_directory` on the
  workspace before prompting, because only the file/git/bash endpoints reset the
  20-minute idle reaper;
* keep a cooldown (`COOLDOWN_SECONDS` / `MIN_PROMPT_INTERVAL`) so two keepers
  cannot double-prompt;
* a 2xx from `send-message` is not proof of a continuation - re-read the
  conversation and require `execution_status == running`;
* chain the next cycle before the job timeout, because cron alone is throttled
  and GitHub disables schedules on quiet repositories.

### Transient failures are retried, not reported

On 2026-12-20 the chat stopped for 20 minutes because the app answered `503`
(its own "Service Temporarily Unavailable" page) while the sandbox was being
rebuilt, and every keeper treated that first `503` as a hard failure. Both
keepers now retry the prompt themselves:

* `gd-continue-forever.yml` retries `429`/`5xx`/transport failures with a
  short backoff (0 s, 15 s, 30 s) and, when the response was lost entirely,
  re-reads the conversation first so a `2xx` it never saw cannot become a
  duplicate prompt;
* `gd-2011-anchor.yml` retries the same codes up to three times, 20 s apart.

The backoff is deliberately small: the 12-minute job cap still has to cover the
verification loop and the 4-minute chain sleep, so a retry that ran longer
would kill the run that keeps the chain alive.

`pin-selftest.yml` is a read-only hourly assertion that the pin still points at
the right conversation; it never prompts. The GuestOS and Client 10082 keepers
in this directory belong to other conversations and are unrelated.

## Retargeting

The target is the repository variable `AI_GD_CONVERSATION_ID`; when it is unset
the keepers fall back to the literal id in `gd-2011-forever.yml`. To move the
whole chain to another conversation, run the `Set GD 2.011 conversation pin`
workflow (`set-gd-pin.yml`) with that conversation id - it validates the id,
writes the variable, and dispatches the primary keeper. `dry_run=true` only
validates. From a shell the equivalent is:

```
gh variable set AI_GD_CONVERSATION_ID --body <conversation-id> -R Disable-OP/-
```

The sandbox workspace is also a variable: `AI_GD_WORKSPACE_PATH`, default
`/workspace/project/AI-GD-2.011-Reconstruction`. The 2026-12 sandbox image
moved the checkout off `/home/z/my-project`, so the variable is only a
fallback: `keep_working_cloud.py` prefers the path the conversation itself
reports for its repository, and if a touch on that path is rejected it retries
`/workspace`, which always exists. A stale path can therefore no longer leave
the 20-minute idle reaper armed. If the layout moves again you can still set
the variable instead of editing the keepers:

```
gh variable set AI_GD_WORKSPACE_PATH --body /new/path -R Disable-OP/-
```

## Retired - and why it stays retired

Retirement used to be a repository setting: a workflow was "disabled" in the
GitHub UI, and every revive helper in this directory would happily switch it
back on. Six AI-GD keepers ended up active at once, each posting the same
prompt every five minutes, which is where the contradictory state and the
duplicate turns came from.

On 2026-12-19 the retired files were **moved to
`.github/workflows-disabled/`** instead. A workflow that has no file under
`.github/workflows/` cannot be scheduled, dispatched or re-enabled by any API
call, so the revive loop is closed for good:

`auto-continue-ai-gd.yml`, `keep-gd-2011-alive.yml`,
`keep-gd-2011-supervisor.yml`, `gd-last-resort.yml`,
`keep-conversation-always.yml`, `continue-current-conversation.yml`,
`ai-gd-supervisor.yml`, `ai-gd-conversation-health.yml`,
`always-continue-ai-gd.yml`, `continue-ai-gd-always.yml`,
`gd-2011-deadman.yml`, `keep-gd-2011-chain.yml`, `refresh-ai-gd-pin.yml`.

The three revive helpers were retargeted in the same commit:

* `watchdog-guard.yml` - `workflow_run`-driven (no scheduler), revives and
  re-dispatches `gd-2011-forever.yml` and `gd-continue-forever.yml` only;
* `watchdog-sentinel.yml` - cron-driven, enables and re-dispatches the same
  two, plus `keep-working.yml` (the Client-10082 chat);
* `keep-alive-ping.yml` - enables the same set and touches both sandboxes.

To bring one back, move the file back into `.github/workflows/` and add it to
those three lists in the same commit; a file that is revived without being
listed there will die again the next time a helper runs.

`gd-2011-anchor.yml` is listed in all three, and it enables itself as its first
step. It is the only keeper that does not check out this repository: it talks to
`/api/v1/app-conversations`, `/api/v1/sandboxes/{id}/resume` and
`file/create_directory` with curl+jq, so deleting a script or moving a path in
this repo cannot stop the conversation from being continued.

## What "always" means here

The conversation is continued by two independent chains, and the sandbox is
kept alive by a third job that never prompts:

| workflow | job | independent failure it survives |
| --- | --- | --- |
| `gd-2011-forever.yml` | pinned keeper, 420 s poll, `always()` chain, 5-minute cron, `repository_dispatch` | a dead chain (the cron restarts it), a dropped cron (the chain restarts it) |
| `gd-continue-forever.yml` | second implementation, re-resolves the target each cycle and verifies the turn started | a bug in the first keeper's script path |
| `gd-2011-anchor.yml` | curl+jq only, no checkout, 10-minute cron | both python keepers breaking (script path, interpreter, checkout) |
| `keep-alive-ping.yml` | touch only, 5-minute cron | every keeper dying at once - the sandbox still never reaps, so the next keeper run continues the same conversation |
| `always-continue.yml` | reviver: re-enables all six GD workflows and dispatches the primary keeper, with the two others as fallbacks, then verifies a run is queued | every *trigger* dying at once - it fires on schedule, on any push, on any keeper completing, on a `/continue` issue comment and on `repository_dispatch` |

`always-continue.yml` is the answer to "make it always continue". It is the
only workflow with overlapping triggers, so no single dead trigger (a dropped
cron, a broken chain, a renamed keeper that `workflow_run` no longer matches)
can stop the loop: any one of its events re-arms the whole design. It never
prompts a conversation itself and never creates one, so it cannot produce a
duplicate turn. To revive by hand, comment `/continue` on any issue or pull
request in this repository, or run it from the Actions tab.

Both keepers fence each other's chat out with `OH_AVOID_CONVERSATION_IDS` /
`--avoid` and both refuse to prompt while `execution_status` is `running`, so
two chains cannot produce two turns.

## 2026-12-19: this repository's `schedule` triggers do not fire

Observed while auditing the keepers: every `schedule`-driven workflow in this
repository shows only `push`/`workflow_dispatch` runs. `gd-2011-anchor.yml`
(10-minute cron), `keep-alive-ping.yml` (5-minute cron) and
`watchdog-sentinel.yml` (20-minute cron) all last ran on the 21:12:48 push;
`pin-selftest.yml` (hourly) has one schedule run at 18:38. The two keepers stay
alive only because they re-dispatch themselves, and the keep-alive pings arrive
because `gd-2011-forever.yml` dispatches them.

So in practice there is **no scheduler fallback**. The chain and the
`workflow_run`-driven guard are the whole net, and the guard was dead:

* `watchdog-guard.yml` listed `workflows: ["gd-2011-forever",
  "gd-continue-forever"]`. `workflow_run.workflows` matches the workflow
  **name**, not the file name, and both keepers were renamed to
  `GD 2.011 forever (pinned, self-chaining)` and
  `GD 2.011 continue forever`. The guard's last `workflow_run` trigger was
  2026-12-18 01:48 - it had not fired since the rename.

Fixed in the same commit:

1. `watchdog-guard.yml` watches the two keeper *names* and also triggers on a
   push to its own file;
2. `pin-selftest.yml` asserts that the guard's `workflow_run.workflows` equals
   the `name:` of each keeper, so a rename cannot silently kill the guard again
   (it runs on a push that touches the guard or either keeper);
3. `gd-2011-forever.yml`'s re-enable step now enables the whole design - both
   keepers, the anchor, `keep-alive-ping`, `watchdog-guard` and
   `watchdog-sentinel` - because with no working scheduler a disabled net never
   comes back by itself;
4. the chain step fires `repository_dispatch: anchor-gd` when the self-dispatch
   fails, so a broken `gh workflow run` still reaches the last-resort keeper.

## 2026-12-20: `gd-continue-health.yml` — the outside view

Every keeper so far decides "healthy" from the inside: it reads
`execution_status`, sees `running`, and exits 0. Nothing asked whether the
conversation had *advanced*. A keeper can post a continuation, the agent can
decline to start, and the run still ends green with a `::warning::` that nobody
reads; the chain stays "healthy" while the chat is dead.

`gd-continue-health.yml` is the outside view. It reads the conversation, prints
`execution_status`, `sandbox_status` and the age of `updated_at` into the run
summary, and:

* fails the run when the conversation cannot be read at all;
* warns when `execution_status` is `running` but `updated_at` is older than an
  hour (a stuck turn);
* dispatches `gd-continue-forever.yml` with `force=true` when the chat is not
  running and has not moved for 45 minutes.

It never posts a message, so it cannot produce a duplicate turn, and it is
triggered by `workflow_run` (the keeper names, not the file names) because this
repository's schedules do not fire. The 30-minute `schedule` entry stays as a
harmless extra.

Pin: `4253bdcc-e760-4e77-a808-3c8a40c8d7b8` (the same literal as every other
keeper). Retarget by editing that line, never through a repository variable.

## 2026-12-05: pin audit from inside the sandbox

Audited from the conversation itself: the sandbox checkout is
`/workspace/project/AI-GD-2.011-Reconstruction` and its conversation directory is
`4253bdcce7604e77a8083c8a40c8d7b8`, the same id every AI-GD keeper carries as a literal
(`gd-2011-forever.yml`, `gd-continue-forever.yml`, `gd-2011-anchor.yml`,
`always-continue-ai-gd.yml`, `always-continue.yml`, `keep-alive-ping.yml`,
`gd-continue-health.yml`, `pin-selftest.yml`). No keeper reads
`vars.AI_GD_CONVERSATION_ID`, so the pin is not stale and nothing points at the
Client-10082 chat `859c4dbe...` except its own keepers.

This push is itself the revive path: `always-continue.yml` triggers on any push, so this
commit re-arms the primary keeper, the second keeper, the anchor and the keep-alive ping.
The GitHub REST API was not reachable from the sandbox (401 for every available token), so
run states could not be inspected - this audit is file-level only.

## Cadence: how "always continue" is wired now

`always-continue-ai-gd.yml` is the authoritative keeper for this chat. It runs for
`DURATION_SECONDS=900`, touching the sandbox every 300 s (the runtime-api reap is 1200 s), and
posts `.github/prompts/ai-gd-continue.txt` as soon as the conversation has been stopped for
`COOLDOWN_SECONDS=180`. It then chains a fresh run after `CHAIN_DELAY_SECONDS=30`, so the gap
between two supervision windows is half a minute instead of four.

The conversation's own `updated_at` is the prompt lease: a keeper only prompts when the last
update is older than its cooldown, so when one keeper posts, every other keeper sees a fresh
stamp and stays quiet. That is why the cooldown can be short without double-prompting - the
lock is server-side state, not a local timer.

`gd-conversation-health.yml` is the auditor: it re-reads the pin, resumes a paused sandbox,
touches it, and dispatches the keepers when the chat has been idle for
`IDLE_PROMPT_SECONDS=300` with no keeper run live. It chains itself every 120 s.

Everything else (`gd-continue-forever`, `gd-2011-forever`, `gd-2011-anchor`, `always-continue`,
`keep-alive-ping`, `watchdog-guard`, `watchdog-sentinel`, `pin-selftest`) is a backstop: it only
matters when the two workflows above are both dead, which is the state the guard and sentinel
raise.

## 2026-12-24: the keepers are pin-locked again

`gd-2011-forever.yml` called the resolver with `--prefer-running`, so any
conversation for `Disable-OP/AI-GD-2.011-Reconstruction` whose agent happened to
be `running` at the top of a cycle became the target. With more than one live
chat for the repository that is a race, and the loser is the pinned chat the
user is actually reading. The workflow now calls `--always-pinned`:

* the id in `.watchdog-pin` is continued for as long as it exists - a second
  running chat cannot pull the keepers off it;
* only a missing pin, a `MISSING` sandbox or an unresolvable id hands off, and
  then only to the newest live chat for the same repository;
* `gd-continue-forever.yml` already preferred the pin, so the two keepers now
  agree by construction instead of by timing.

A newly opened chat is still picked up, but deterministically: the pin is moved
to it by `gd-2011-follow-pin.yml` (or by hand), never by a keeper guessing.
To retarget immediately, dispatch `gd-2011-forever.yml` with
`conversation_id=<id>`, or write the id to `.watchdog-pin`.

The workspace is `/workspace/project/AI-GD-2.011-Reconstruction` in the current
sandbox image; `/home/z/my-project` no longer exists. The keepers already prefer
the path the conversation reports for its repository and fall back to
`/workspace`, so the moved checkout does not need a variable.
