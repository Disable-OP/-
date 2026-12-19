# Watchdogs

One OpenHands conversation is continued here: the Geometry Dash 2.011
reconstruction chat `4253bdcc-e760-4e77-a808-3c8a40c8d7b8` in
`Disable-OP/AI-GD-2.011-Reconstruction`.

## The pin is a literal

Every keeper carries the conversation id as a literal string. None of them
reads `vars.AI_GD_CONVERSATION_ID` any more: while that variable existed it beat
the literal in `${{ vars.X || '<literal>' }}`, so one stale value moved every
keeper onto a different chat while the workflow files still looked correct.
That was the "it continues the wrong conversation" failure.

To retarget on purpose, dispatch `gd-2011-forever.yml` with
`conversation_id=<id>`; the override lasts for that cycle and is written to the
run summary. `pin-selftest.yml` still looks at the variable, but only to warn
that a leftover value should be deleted.

Two workflows prompt it and one only touches it. Everything else that used to
drive the same conversation is retired (`disabled_manually`, see the table at
the bottom) and must not be re-enabled: six keepers posting the same prompt
every five minutes was the main source of noise and of contradictory state.

| workflow | role | driver |
| --- | --- | --- |
| `gd-2011-forever.yml` | primary keeper: checks status, resumes a paused sandbox, touches the workspace, prompts when idle | 5-minute cron, self-dispatch chain, `repository_dispatch: gd-2011-continue`, push |
| `gd-continue-forever.yml` | self-healing keeper: same job, but it re-resolves the target every cycle (pinned id, else the newest live conversation for the repo) and verifies that a turn actually started | 5-minute cron, self-dispatch chain, `repository_dispatch: continue-gd`, push |
| `keep-alive-ping.yml` | touch only, never prompts: keeps the sandbox out of the 20-minute idle reaper | 5-minute cron |

The two keepers are independent implementations on independent chains, so a bug
or a broken chain in one cannot stop the other. Both keep a cooldown measured
against the conversation's own `updated_at`, so whichever runs first resets the
clock and the other one skips; they cannot double-prompt.

Rules every keeper must follow:

* never create a conversation and never create a sandbox - a deleted
  conversation is reported and the run fails, it is not replaced;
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
moved the checkout off `/home/z/my-project`; if it moves again, set the
variable instead of editing the keepers:

```
gh variable set AI_GD_WORKSPACE_PATH --body /new/path -R Disable-OP/-
```

## Retired

Disabled on 2026-12-19 when `gd-continue-forever.yml` took over their jobs:
`continue-current-conversation.yml`, `keep-gd-2011-supervisor.yml`,
`keep-gd-2011-alive.yml`, `auto-continue-ai-gd.yml`, `gd-last-resort.yml`,
`gd-2011-deadman.yml`, `keep-gd-2011-chain.yml`. Re-enable one only if the two
active keepers are both failing, and disable it again once they are green.
