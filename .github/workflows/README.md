# Watchdogs

One conversation is continued here: the Geometry Dash 2.011 reconstruction chat
`4253bdcc-e760-4e77-a808-3c8a40c8d7b8` for
`Disable-OP/AI-GD-2.011-Reconstruction`.  (The Client 10082 chat and the GuestOS
chat have their own `keep-working*.yml` keepers.)

## The keeper

`keep-gd-conversation-always.yml` + `keeper_always.py`.  Every run continues
`PINNED_CONVERSATION_ID`; the pin is only abandoned when it is unusable (its
sandbox is `MISSING`, the chat was deleted), and then the newest conversation
for `TARGET_REPO` whose sandbox is not `MISSING` is taken instead - so a
hand-started replacement chat is picked up on the next run without an edit.  A
conversation with `execution_status=running` always wins, because that is the
chat an agent is working in right now.

The pin is also checked against `TARGET_REPO`: `keeper_always.py` refuses a pin
whose `selected_repository` is a different repository (a hand-edited or copied
id) and falls back to the newest usable conversation for the repo, so a stray
pin can never move the loop onto an unrelated chat.  The run-record step
compares the chosen id with `.watchdog-pin` itself - not with a `$PIN` variable
that only the resolve step has - so it stops writing a bogus `keeper: follow`
commit on every run.

The keeper follows the chat you are in.  A conversation takes over the pin
when it is `running` AND was updated more recently than the pin (30 s margin).
Right after a continuation the chosen chat is the freshest, so the pin stays
put; as soon as you type in another chat for the repo, that chat wins and
`.watchdog-pin` is rewritten on the next run.  The 30 s margin and the
"must be running" test are what stop two live chats from bouncing the prompt
back and forth.  Pass `follow_running: false` to a manual run, or set the
repository variable `KEEPER_FOLLOW_RUNNING=false`, to force the sticky pin
again.  `gd-pin-guard.yml` only *seeds* the pin when the file is missing or
not a conversation id; it repairs liveness (re-enable, stale dispatch) but
never overwrites a valid pin.

One run does five things: resolve, resume a `PAUSED` sandbox, touch the
workspace (`file/create_directory`, idempotent, so the 20-minute idle reaper
never fires), post the continuation prompt when nothing is running and the chat
has been quiet for `MIN_IDLE` seconds, then poll until `execution_status` is
`running`.

The `chain` job re-dispatches the workflow with `always() && !cancelled()`, so a
failed run still hands over to a fresh one.  It sleeps 110 s first: one check
every ~2.5 minutes is enough for the 120 s idle threshold and keeps the run
count near 600/day instead of the 2100 the old 10 s sleep produced.  The first
step re-enables any workflow GitHub disabled after 60 idle days; the last step
commits a run record under `.keeper/`, which also keeps the repository active.

## The heartbeat

`gd-keeper-heartbeat.yml` is the independent scheduler, because a keeper cannot
revive itself: a workflow GitHub disabled has no cron and cannot dispatch, and
this repository has lost a cron schedule before while keeping
`workflow_dispatch`.  Every ten minutes it re-enables the keeper, reads the
newest keeper run, and dispatches a fresh one when that run is missing, older
than `STALE_MINUTES` (12), or ended in `failure`/`cancelled`/`timed_out`.  It
never dispatches while a keeper run is queued or in progress.

## 2026-12-29: a run stuck in the queue no longer stalls the loop

All three loops used to treat a `queued` keeper run as healthy and wait for it.
That is right for the normal case - the chain dispatches while the previous run
is still finishing - but it is wrong when the run never starts at all: runner
shortage, a stalled concurrency group, or a GitHub incident leaves the run
`queued` for hours, the keeper's own chain sits inside that run, and every loop
that would notice keeps reporting "already running".  Run 52449069795 sat in
the queue for 20+ minutes on 2026-12-29 while the loop survived only because a
second run happened to start.

`gd-keeper-heartbeat.yml`, `gd-keeper-backstop.yml` and
`gd-keeper-sentinel.yml` now cancel every keeper run that has been `queued` /
`waiting` / `pending` / `requested` for more than `QUEUE_LIMIT_MINUTES` (20) and
dispatch a replacement in the same pass.  Cancelling a run that never started
cannot double-post: the keeper is the only writer and it posts at most one
prompt per run, after the cooldown check.

The first version of the guard looked only at the newest run, and that is not
enough: the keeper's `concurrency` group (`keep-gd-conversation`,
`cancel-in-progress: false`) queues runs FIFO, so the run that blocks is the
oldest queued one, while the newest is merely behind it.  On 2026-12-29 two
runs (52449069795 from 04:29, 52452073491 from 04:52) sat queued with no job
assigned and no run in progress, and the "newest is only 10 minutes old" answer
kept the loop stalled.  All three loops now list `?status=queued&per_page=30`
and cancel every entry past the limit.

Two independent schedulers (`*/5` on the keeper, `*/10` on the heartbeat) and
two independent dispatch paths (the chain, the heartbeat) mean a single dropped
schedule or a single failed dispatch no longer stops the conversation.

Required: repository secret or variable `OPENHANDS_API_KEY`.  When it is missing
or rejected, `keeper-key-alarm.yml` files an issue with the one command that
fixes it, and the keeper exits non-zero instead of idling green.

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
