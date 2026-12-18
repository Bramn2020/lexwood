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


def host_photo_on_fb(file_path, env):
    """Photos: host an unpublished copy on the FB Page and use its CDN URL.
    (This path works fine — only IG video reels needed the resumable-upload
    rework below.)"""
    page_id = env["FB_PAGE_ID"]
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    url = f"https://graph.facebook.com/{api_version}/{page_id}/photos"
    data = {"access_token": token, "published": "false"}
    with open(file_path, "rb") as fh:
        resp = requests.post(url, data=data, files={"source": fh}, timeout=180)
    result = resp.json()
    if resp.status_code != 200 or "error" in result:
        raise RuntimeError(f"Failed hosting {file_path} on FB: {json.dumps(result)}")
    media_id = result["id"]

    info = requests.get(
        f"https://graph.facebook.com/{api_version}/{media_id}",
        params={"access_token": token, "fields": "images"},
        timeout=60,
    ).json()
    images = info.get("images", [])
    public_url = images[0]["source"] if images else None
    if not public_url:
        raise RuntimeError(f"Could not obtain public URL for hosted photo: {info}")
    return public_url


def create_ig_video_container_resumable(file_path, caption, env):
    """Upload a Reel directly to Instagram via the resumable-upload protocol,
    instead of hosting it on an externally-fetchable URL first. This avoids
    the FB-CDN-propagation race that caused intermittent/persistent
    "Media upload has failed" (error 2207076) errors with the video_url
    approach."""
    ig_id = env["IG_BUSINESS_ACCOUNT_ID"]
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    file_size = os.path.getsize(file_path)

    # Step 1: create the container with upload_type=resumable — returns an
    # upload URI instead of expecting a video_url.
    init_url = f"https://graph.facebook.com/{api_version}/{ig_id}/media"
    init_resp = requests.post(
        init_url,
        data={
            "access_token": token,
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": caption,
        },
        timeout=60,
    ).json()
    if "error" in init_resp:
        raise RuntimeError(f"IG resumable container init error: {json.dumps(init_resp)}")
    container_id = init_resp["id"]
    upload_uri = init_resp.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{api_version}/{container_id}"

    # Step 2: upload the raw video bytes to that URI.
    with open(file_path, "rb") as fh:
        video_bytes = fh.read()
    upload_resp = requests.post(
        upload_uri,
        headers={
            "Authorization": f"OAuth {token}",
            "offset": "0",
            "file_size": str(file_size),
            "Content-Type": "application/octet-stream",
        },
        data=video_bytes,
        timeout=300,
    )
    try:
        upload_json = upload_resp.json()
    except ValueError:
        upload_json = {}
    if upload_resp.status_code != 200 or upload_json.get("success") is False:
        raise RuntimeError(
            f"IG resumable upload failed: status={upload_resp.status_code} body={upload_resp.text[:500]}"
        )

    return container_id


def _make_ig_container(entry, env):
    """Create a fresh IG media container (video or photo) and return its id."""
    ig_id = env["IG_BUSINESS_ACCOUNT_ID"]
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    file_path = os.path.join(REPO, entry["file"])
    caption = entry["caption"]
    is_video = file_path.lower().endswith((".mp4", ".mov", ".m4v"))

    if is_video:
        return create_ig_video_container_resumable(file_path, caption, env)

    public_url = host_photo_on_fb(file_path, env)
    media_url = f"https://graph.facebook.com/{api_version}/{ig_id}/media"
    resp = requests.post(
        media_url,
        data={"access_token": token, "caption": caption, "image_url": public_url},
        timeout=120,
    ).json()
    if "error" in resp:
        raise RuntimeError(f"IG media container error: {json.dumps(resp)}")
    return resp["id"]


def _wait_for_container_finished(container_id, env):
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    status_url = f"https://graph.facebook.com/{api_version}/{container_id}"
    status = {}
    for _ in range(60):
        status = requests.get(
            status_url,
            params={"access_token": token, "fields": "status_code,status"},
            timeout=30,
        ).json()
        code = status.get("status_code")
        if code == "FINISHED":
            return
        if code == "ERROR":
            raise RuntimeError(f"IG container processing failed: {status}")
        time.sleep(5)
    raise RuntimeError(f"IG container never finished processing: {status}")


def _try_publish(container_id, env):
    """Attempt media_publish on an already-FINISHED container, retrying with
    backoff on Meta's generic/internal server errors (these are seen even
    though the container finished processing fine, and the error's own
    user-facing message says to try again later)."""
    ig_id = env["IG_BUSINESS_ACCOUNT_ID"]
    token = env["FB_PAGE_ACCESS_TOKEN"]
    api_version = env["GRAPH_API_VERSION"]
    publish_url = f"https://graph.facebook.com/{api_version}/{ig_id}/media_publish"
    pub = {}
    for attempt in range(6):
        pub = requests.post(
            publish_url, data={"access_token": token, "creation_id": container_id}, timeout=60
        ).json()
        if "error" not in pub:
            return pub, None
        if attempt < 5:
            time.sleep(15 * (attempt + 1))
    return None, pub


def publish_to_ig(entry, env):
    if entry["plat"] != "ig":
        raise ValueError(f"Not an ig entry: {entry}")

    last_error = None
    # Full-attempt retry: on a persistent media_publish error, Meta's own
    # infra sometimes needs several minutes and/or a brand-new container
    # before it clears, so recreate the container from scratch between
    # attempts rather than only retrying the publish call on the same one.
    for full_attempt in range(3):
        container_id = _make_ig_container(entry, env)
        _wait_for_container_finished(container_id, env)
        pub, err = _try_publish(container_id, env)
        if err is None:
            return pub
        last_error = err
        if full_attempt < 2:
            time.sleep(120 * (full_attempt + 1))

    raise RuntimeError(f"IG publish error after retries: {json.dumps(last_error)}")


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
