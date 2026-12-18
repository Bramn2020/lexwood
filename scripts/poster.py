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


def load_state():
    path = os.path.join(REPO, "state.json")
    if os.path.exists(path):
        return json.load(open(path))
    return {"fb_scheduled_indices": [], "ig_published_indices": []}


def save_state(state):
    json.dump(state, open(os.path.join(REPO, "state.json"), "w"), indent=2)


def main():
    env = load_env()
    plan = json.load(open(os.path.join(REPO, "plan.json")))
    state = load_state()
    fb_done = set(state.get("fb_scheduled_indices", []))
    ig_done = set(state.get("ig_published_indices", []))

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
                try:
                    print(f"Publishing ig idx {idx} ({entry['date']} {entry['time']})")
                    ig_post.publish_to_ig(entry, env)
                    ig_done.add(idx)
                    changed = True
                except Exception as e:
                    print(f"  FAILED ig idx {idx}: {e}")
                    errors.append(f"ig idx {idx}: {e}")

    if changed:
        state["fb_scheduled_indices"] = sorted(fb_done)
        state["ig_published_indices"] = sorted(ig_done)
        save_state(state)
        print("state.json updated")
    else:
        print("Nothing due this run.")

    if errors:
        print("\n".join(errors), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
