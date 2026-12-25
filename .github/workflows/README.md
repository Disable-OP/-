# Watchdogs

One conversation is continued here: the Geometry Dash 2.011 reconstruction chat
for `Disable-OP/AI-GD-2.011-Reconstruction`.

## One keeper, no pin

`keep-gd-conversation-always.yml` + `keeper_always.py` are the whole keeper.
They do **not** pin a conversation id. Every run asks the OpenHands API for the
conversations of the repository and continues the newest usable one:

* a conversation whose sandbox is `MISSING` is never chosen (that sandbox
  cannot be resumed, so a dead pin cannot keep every run red);
* a conversation with `execution_status=running` wins outright, because that is
  the chat an agent is working in right now;
* otherwise the newest `updated_at` wins, so a chat started by hand - a fresh
  session after the sandbox was reaped, a second tab - is picked up on the next
  run without editing anything.

One run does five things: resolve, resume a `PAUSED` sandbox, touch the
workspace (`file/create_directory`, idempotent, so the 20-minute idle reaper
never fires), post the continuation prompt when nothing is running and the chat
has been quiet for `MIN_IDLE` seconds, then poll until `execution_status` is
`running`.

The `chain` job re-dispatches the workflow with `always() && !cancelled()`, so a
failed run still hands over to a fresh one, and the 5-minute cron is the
backstop when the chain itself cannot dispatch. The first step re-enables any
workflow GitHub disabled after 60 idle days; the last step commits a run record
under `.keeper/`, which also keeps the repository active.

Required: repository secret or variable `OPENHANDS_API_KEY`. When it is missing
`keeper-key-alarm.yml` files an issue with the one command that fixes it.

## 2026-12-25: the pile of keepers is gone

There used to be thirteen GD keepers - `always-continue.yml`,
`always-continue-ai-gd.yml`, `continue-live-gd-conversation.yml`,
`gd-2011-anchor.yml`, `gd-2011-follow-pin.yml`, `gd-2011-forever.yml`,
`gd-continue-forever.yml`, `gd-continue-hard.yml`, `gd-keep-working.yml`,
`keep-alive-ping.yml`, `ai-gd-resurrect.yml`, the two health reporters and the
pin self-test. They all fired on their own 5-30 minute cron, several of them
posted the same prompt, and each kept its own idea of which conversation to
continue: a hard pin in `.watchdog-pin`, a "switch after 600 s" rule, a
`--prefer-running` resolver, a literal in three different files.

The symptom was not a red run. It was two or three continuation prompts landing
in the same chat within a minute, and a new chat being ignored until somebody
edited the pin by hand. Everything is now in `workflows-disabled/`; the single
keeper above replaces them and needs no pin at all.
