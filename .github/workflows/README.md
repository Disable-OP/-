# Watchdogs

One OpenHands conversation is continued here: the Geometry Dash 2.011
reconstruction chat `4253bdcc-e760-4e77-a808-3c8a40c8d7b8` in
`Disable-OP/AI-GD-2.011-Reconstruction`.

Three workflows do that job; the third exists so a retargeted or deleted conversation cannot stop the chain. Everything else that used to drive the same
conversation is retired (`disabled_manually`) and must not be re-enabled.

| workflow | role | driver |
| --- | --- | --- |
| `gd-2011-forever.yml` | primary: checks status, resumes a paused sandbox, touches the workspace, prompts when idle | 5-minute cron, self-dispatch chain, `repository_dispatch: gd-2011-continue`, push |
| `keep-gd-2011-supervisor.yml` | backup: same job, but its driver is the 10-minute cron, so a broken chain cannot stop it | cron, manual, and a dispatch from the primary's chain step |
| `continue-current-conversation.yml` | last resort, and the only one that re-resolves the target: pinned id, else the newest live conversation for the repo | 5-minute cron, self-dispatch chain, `repository_dispatch: continue-current`, push |

Rules both of them follow, and any replacement must follow:

* never create a conversation and never create a sandbox - a deleted
  conversation is reported and the run fails, it is not replaced;
* never prompt while `execution_status` is `running`;
* resume a `PAUSED` sandbox and `POST .../file/create_directory` on the
  workspace before prompting, because only the file/git/bash endpoints reset
  the 20-minute idle reaper;
* keep a cooldown (`MIN_PROMPT_INTERVAL`) so two watchdogs cannot double-prompt.

The supervisor yields when the primary ran recently, so the two never fight.

`pin-selftest.yml` is a read-only hourly assertion that the pin still points at
the right conversation; it never prompts. `keep-alive-ping.yml` only touches
the sandbox. The GuestOS and Client 10082 keepers in this directory belong to
other conversations and are unrelated.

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
