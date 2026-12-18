import os

REQUIRED = [
    "FB_PAGE_ACCESS_TOKEN",
    "FB_PAGE_ID",
    "IG_BUSINESS_ACCOUNT_ID",
    "GRAPH_API_VERSION",
]


def load_env():
    """Credentials come from the GitHub Actions environment (repo secrets),
    never from a committed file. This keeps the token out of the repo."""
    env = {}
    missing = []
    for k in REQUIRED:
        v = os.environ.get(k)
        if not v:
            missing.append(k)
        env[k] = v
    if missing:
        raise RuntimeError(f"Missing required environment variables: {missing}")
    return env
