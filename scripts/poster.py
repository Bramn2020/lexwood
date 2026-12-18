#!/usr/bin/env python3
"""
Idempotent driver run by GitHub Actions on a schedule, entirely independent
of any Claude session or usage limit.

Each run:
  - Schedules any not-yet-scheduled FB entries that have fallen within
    Facebook's ~28-day Graph API scheduling window (fb_post.py sets
    scheduled_publish_time; Facebook's own servers publish it later).
  - Publishes any not-yet-published IG entries whose target time has
    arrived (IG has no future-scheduling param, so this must run at/after
    the exact time -- the workflow's 15-minute cron cadence covers that).
  - Updates state.json (committed back to the repo by the workflow step
    that calls this) so nothing is double-posted.
Safe to re-run anytime; it only acts on entries not already recorded in
state.json.
"""
import json
import os
import sys
import datetime as dt

import pytz

from common import load_env
import fb_post
import ig_post

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TZ = pytz.timezone("America/Toronto")

FB_WINDOW_DAYS = 27  # stay one day inside FB's ~28-day cap to be safe
# No upper bound on how late an IG post can be: if a run was ever missed
# (secrets not yet set, workflow paused, etc.) this always catches up on the
# next run rather than silently skipping it. state.json prevents double-posts.

# Backoff for IG entries that keep failing (e.g. the persistent "Fatal"/
# error_subcode 2207085 seen on some Reels): without this, every 15-minute
# cron run retries the same broken entry from scratch, which is both slow
# (each attempt uploads the full video and polls for FINISHED) and hammers
# Meta's API with the exact same request over and over. Cooldown grows with
# the failure count, capped at 24h, so a persistently-broken entry is still
# retried periodically (in case it's a transient Meta-side issue that
# eventually clears) without spamming every single run.
IG_BACKOFF_CAP_MINUTES = 24 * 60


def _ig_backoff_minutes(failure_count):
    return min(IG_BACKOFF_CAP_MINUTES, 15 * (2 ** failure_count))


def load_state():
    path = os.path.join(REPO, "state.json")
    if os.path.exists(path):
        state = json.load(open(path))
    else:
        state = {"fb_scheduled_indices": [], "ig_published_indices": []}
    state.setdefault("ig_failures", {})  # {str(idx): {"count": N, "last_attempt": iso}}
    return state


def save_state(state):
    json.dump(state, open(os.path.join(REPO, "state.json"), "w"), indent=2)


def main():
    env = load_env()
    plan = json.load(open(os.path.join(REPO, "plan.json")))
    state = load_state()
    fb_done = set(state.get("fb_scheduled_indices", []))
    ig_done = set(state.get("ig_published_indices", []))
    ig_failures = state.setdefault("ig_failures", {})

    now_toronto = dt.datetime.now(TZ)
    changed = False
    errors = []

    for idx, entry in enumerate(plan):
        target_naive = dt.datetime.strptime(f"{entry['date']} {entry['time']}", "%Y-%m-%d %H:%M")
        target = TZ.localize(target_naive)

        if entry["plat"] == "fb" and idx not in fb_done:
            if target <= now_toronto + dt.timedelta(days=FB_WINDOW_DAYS):
                try:
                    print(f"Scheduling fb idx {idx} ({entry['date']} {entry['time']})")
                    fb_post.schedule_entry(entry, env)
                    fb_done.add(idx)
                    changed = True
                except Exception as e:
                    print(f"  FAILED fb idx {idx}: {e}")
                    errors.append(f"fb idx {idx}: {e}")

        elif entry["plat"] == "ig" and idx not in ig_done:
            if target <= now_toronto:
                fail_info = ig_failures.get(str(idx))
                if fail_info:
                    last_attempt = dt.datetime.fromisoformat(fail_info["last_attempt"])
                    cooldown = dt.timedelta(minutes=_ig_backoff_minutes(fail_info["count"]))
                    if now_toronto < last_attempt + cooldown:
                        continue  # still cooling down, skip this run
                try:
                    print(f"Publishing ig idx {idx} ({entry['date']} {entry['time']})")
                    ig_post.publish_to_ig(entry, env)
                    ig_done.add(idx)
                    ig_failures.pop(str(idx), None)
                    changed = True
                except Exception as e:
                    print(f"  FAILED ig idx {idx}: {e}")
                    errors.append(f"ig idx {idx}: {e}")
                    prev_count = fail_info["count"] if fail_info else 0
                    ig_failures[str(idx)] = {
                        "count": prev_count + 1,
                        "last_attempt": now_toronto.isoformat(),
                    }
                    changed = True

    if changed:
        state["fb_scheduled_indices"] = sorted(fb_done)
        state["ig_published_indices"] = sorted(ig_done)
        state["ig_failures"] = ig_failures
        save_state(state)
        print("state.json updated")
    else:
        print("Nothing due this run.")

    if errors:
        print("\n".join(errors), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
