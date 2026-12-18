#!/usr/bin/env python3
"""
Publish content to Instagram right now via the Graph API. Instagram has no
future-scheduling param, so the GitHub Actions workflow runs this script
only when an entry's target time has actually arrived (checked in poster.py).
"""
import json
import os
import sys
import time

import requests

from common import load_env

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def host_file_on_fb(file_path, env, is_video):
    page_id = env["FB_PAGE_ID"]
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    edge = "videos" if is_video else "photos"
    url = f"https://graph.facebook.com/{api_version}/{page_id}/{edge}"
    data = {"access_token": token, "published": "false"}
    with open(file_path, "rb") as fh:
        resp = requests.post(url, data=data, files={"source": fh}, timeout=180)
    result = resp.json()
    if resp.status_code != 200 or "error" in result:
        raise RuntimeError(f"Failed hosting {file_path} on FB: {json.dumps(result)}")
    media_id = result["id"]

    if is_video:
        # FB processes uploaded videos asynchronously; the "source" URL isn't
        # populated until processing finishes. Poll video_status until ready.
        info = {}
        for _ in range(24):  # up to ~2 minutes
            info = requests.get(
                f"https://graph.facebook.com/{api_version}/{media_id}",
                params={"access_token": token, "fields": "source,status"},
                timeout=60,
            ).json()
            video_status = (info.get("status") or {}).get("video_status")
            if info.get("source"):
                break
            if video_status == "error":
                raise RuntimeError(f"FB video processing failed: {info}")
            time.sleep(5)
        public_url = info.get("source")
        # FB's CDN URL is marked "ready" internally slightly before it's
        # reliably fetchable by IG's own external downloader. A short grace
        # period avoids spurious "Media upload has failed" (2207076) errors.
        time.sleep(10)
    else:
        info = requests.get(
            f"https://graph.facebook.com/{api_version}/{media_id}",
            params={"access_token": token, "fields": "images"},
            timeout=60,
        ).json()
        images = info.get("images", [])
        public_url = images[0]["source"] if images else None
    if not public_url:
        raise RuntimeError(f"Could not obtain public URL for hosted media: {info}")
    return public_url


def publish_to_ig(entry, env):
    if entry["plat"] != "ig":
        raise ValueError(f"Not an ig entry: {entry}")

    ig_id = env["IG_BUSINESS_ACCOUNT_ID"]
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    file_path = os.path.join(REPO, entry["file"])
    caption = entry["caption"]
    is_video = file_path.lower().endswith((".mp4", ".mov", ".m4v"))

    public_url = host_file_on_fb(file_path, env, is_video)

    media_url = f"https://graph.facebook.com/{api_version}/{ig_id}/media"
    status_url_base = f"https://graph.facebook.com/{api_version}"

    last_error = None
    for attempt in range(3):
        data = {"access_token": token, "caption": caption}
        if is_video:
            data["media_type"] = "REELS"
            data["video_url"] = public_url
        else:
            data["image_url"] = public_url

        resp = requests.post(media_url, data=data, timeout=120).json()
        if "error" in resp:
            raise RuntimeError(f"IG media container error: {json.dumps(resp)}")
        container_id = resp["id"]

        status_url = f"{status_url_base}/{container_id}"
        status = {}
        for _ in range(60):
            status = requests.get(
                status_url,
                params={"access_token": token, "fields": "status_code,status"},
                timeout=30,
            ).json()
            code = status.get("status_code")
            if code == "FINISHED":
                break
            if code == "ERROR":
                last_error = status
                break
            time.sleep(5)
        else:
            raise RuntimeError(f"IG container never finished processing: {status}")

        if status.get("status_code") == "FINISHED":
            last_error = None
            break
        # Transient download-race failure (2207076 and similar) — back off
        # and retry with a fresh container before giving up.
        time.sleep(15)
    if last_error is not None:
        raise RuntimeError(f"IG container processing failed after retries: {last_error}")

    publish_url = f"https://graph.facebook.com/{api_version}/{ig_id}/media_publish"
    pub = requests.post(
        publish_url, data={"access_token": token, "creation_id": container_id}, timeout=60
    ).json()
    if "error" in pub:
        raise RuntimeError(f"IG publish error: {json.dumps(pub)}")
    return pub


def main():
    if len(sys.argv) != 2:
        print("Usage: python3 ig_post.py <plan.json index>")
        sys.exit(1)
    env = load_env()
    plan = json.load(open(os.path.join(REPO, "plan.json")))
    idx = int(sys.argv[1])
    entry = plan[idx]
    print(f"[{idx}] {entry['date']} {entry['time']} {entry['plat']} {entry['kind']} -> {entry['file']}")
    result = publish_to_ig(entry, env)
    print(f"  OK: {json.dumps(result)}")


if __name__ == "__main__":
    main()
