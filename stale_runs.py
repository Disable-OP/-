"""Print the IDs of workflow runs that are stuck rather than merely busy.

The ping workflow refuses to dispatch a replacement poller while any run is
`in_progress` or `queued`, which is correct only if those runs can still make
progress. A run that the outage parked in the queue forever satisfies that
test and blocks the replacement, so the conversation stays dead.

On 2026-12-07 an Actions outage did exactly that: a poller run sat queued from
19:22 with `updated_at == created_at`, the ping logged "1 active/queued run(s);
no dispatch needed" every 5 minutes, and the AI-GD conversation had no poller
until one was dispatched by hand.

The thresholds sit above every legitimate wait. The poll job caps at 14 minutes
and a chained run waits in the concurrency group behind it, so 25 minutes in
the queue is already past the normal maximum; 30 minutes in progress is past
the 15-minute job timeout.

Reads a workflow-runs JSON document on stdin, writes one run ID per line.
"""

import datetime
import json
import sys

LIMITS = {"queued": 25 * 60, "in_progress": 30 * 60}


def main():
    now = datetime.datetime.now(datetime.timezone.utc)
    for run in json.load(sys.stdin).get("workflow_runs", []):
        limit = LIMITS.get(run.get("status"))
        if limit is None:
            continue
        created = datetime.datetime.fromisoformat(
            run["created_at"].replace("Z", "+00:00"))
        if (now - created).total_seconds() > limit:
            print(run["id"])


if __name__ == "__main__":
    main()
