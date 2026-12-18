#!/usr/bin/env python3
"""
Schedule a Facebook photo/video post via the Graph API's native
scheduled_publish_time. Facebook enforces this on their own servers once
scheduled, so this only needs to run once per post, any time within the
~28-day window before the target time.
"""
import json
import os
import sys
import time
import datetime as dt

import requests
import pytz

from common import load_env

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TZ = pytz.timezone("America/Toronto")


def schedule_entry(entry, env):
    if entry["plat"] != "fb":
        raise ValueError(f"Not an fb entry: {entry}")

    page_id = env["FB_PAGE_ID"]
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    file_path = os.path.join(REPO, entry["file"])
    caption = entry["caption"]
    is_video = file_path.lower().endswith((".mp4", ".mov", ".m4v"))

    local_dt = TZ.localize(dt.datetime.strptime(f"{entry['date']} {entry['time']}", "%Y-%m-%d %H:%M"))
    unix_ts = int(local_dt.timestamp())

    edge = "videos" if is_video else "photos"
    url = f"https://graph.facebook.com/{api_version}/{page_id}/{edge}"
    data = {
        "access_token": token,
        "published": "false",
        "scheduled_publish_time": unix_ts,
    }
    if is_video:
        data["description"] = caption
    else:
        data["caption"] = caption

    with open(file_path, "rb") as fh:
        resp = requests.post(url, data=data, files={"source": fh}, timeout=180)
    result = resp.json()
    if resp.status_code != 200 or "error" in result:
        raise RuntimeError(f"FB schedule error for {file_path}: {json.dumps(result)}")
    return result


def main():
    if len(sys.argv) != 2:
        print("Usage: python3 fb_post.py <plan.json index>")
        sys.exit(1)
    env = load_env()
    plan = json.load(open(os.path.join(REPO, "plan.json")))
    idx = int(sys.argv[1])
    entry = plan[idx]
    print(f"[{idx}] {entry['date']} {entry['time']} {entry['plat']} {entry['kind']} -> {entry['file']}")
    result = schedule_entry(entry, env)
    print(f"  OK: {json.dumps(result)}")


if __name__ == "__main__":
    main()
