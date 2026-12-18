# Lexwood Law social poster

Posts Facebook and Instagram content for Lexwood Law on a schedule, running
entirely on GitHub Actions — independent of any Claude session, so it keeps
working even if a Claude account hits a usage limit, the chat isn't open, or
nobody asks it to run.

- `plan.json` — the full posting schedule (platform, date/time, file, caption).
- `assets/` — the ad images and reel videos referenced by plan.json.
- `scripts/poster.py` — run every 15 minutes by `.github/workflows/poster.yml`.
  Schedules Facebook posts via the Graph API once they're inside the ~28-day
  window, and publishes Instagram posts the moment their time arrives (IG's
  API has no future-scheduling option).
- `state.json` — tracks which plan.json entries have already been handled,
  so nothing double-posts. Updated automatically by the workflow.

Credentials (Meta Page Access Token, Page ID, IG Business Account ID, Graph
API version) are stored as GitHub Actions repository secrets, never
committed to this repo.

TikTok is not included here: TikTok has no public posting/scheduling API,
so it still has to be scheduled through TikTok Studio's web UI by a
browser-driving Claude session.
