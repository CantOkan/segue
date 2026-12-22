"""Shared helpers for the write trial: settings, tokens, allowance count, API calls."""

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

HERE = Path(__file__).parent
OUT = HERE / "out"
ENV_FILE = HERE / ".env"
transport = None  # tests put an httpx.MockTransport here

GOOGLE_API = "https://www.googleapis.com/youtube/v3/"
SPOTIFY_API = "https://api.spotify.com/v1/"
SERVICES = {
    "google": {
        "auth": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "scope": "https://www.googleapis.com/auth/youtube",
    },
    "spotify": {
        "auth": "https://accounts.spotify.com/authorize",
        "token": "https://accounts.spotify.com/api/token",
        "scope": "user-library-read",
    },
}

DAILY_UNITS = 10_000
DAILY_SEARCHES = 100
WRITE_COST = 50
WRITES = {("POST", "videos/rate"), ("POST", "playlists"), ("POST", "playlistItems"), ("DELETE", "playlists")}


class ApiError(Exception):
    def __init__(self, service, status, reason):
        super().__init__(f"{service} API error: HTTP {status} {reason}")
        self.status = status
        self.reason = reason


def setting(name):
    """Environment variable first, then trial/.env. Never prints the value."""
    value = os.environ.get(name)
    if not value and ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            key, sep, val = line.partition("=")
            if sep and key.strip() == name:
                value = val.strip().strip("\"'")
    if not value:
        sys.exit(f"Missing {name}. Set it in trial/.env or as an environment variable.")
    return value


def write_json(path, data):
    """Atomic write, file mode 0600."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def read_json(path, default=None):
    path = Path(path)
    return json.loads(path.read_text()) if path.exists() else default


def token_path(service):
    return OUT / f"{service}_token.json"


def client():
    return httpx.Client(transport=transport, timeout=30)


def reason_of(response):
    """The API's reason for an error: no headers, no tokens."""
    try:
        body = response.json()
    except ValueError:
        return "unknown"
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        errors = err.get("errors")
        if errors:
            return str(errors[0].get("reason", "unknown"))[:100]
        return str(err.get("message") or err.get("status") or "unknown")[:100]
    return str(err or "unknown")[:100]


def check(service, response):
    if response.status_code >= 400:
        raise ApiError(service, response.status_code, reason_of(response))
    return response.json() if response.content else {}


def refresh(service):
    """Get a new access token. Keeps the old refresh token if the response has none."""
    tok = read_json(token_path(service))
    if not tok:
        sys.exit(f"Not signed in to {service}. Run: uv run signin.py {service}")
    data = {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}
    if service == "google":
        data["client_id"] = setting("GOOGLE_CLIENT_ID")
        data["client_secret"] = setting("GOOGLE_CLIENT_SECRET")
    else:
        data["client_id"] = setting("SPOTIFY_CLIENT_ID")
    with client() as c:
        body = check(service, c.post(SERVICES[service]["token"], data=data))
    tok = {
        **tok,
        "access_token": body["access_token"],
        "expires_at": time.time() + body.get("expires_in", 3600),
        "refresh_token": body.get("refresh_token") or tok["refresh_token"],
        "scope": body.get("scope", tok.get("scope")),
    }
    write_json(token_path(service), tok)
    return tok


def access_token(service):
    tok = read_json(token_path(service))
    if not tok:
        sys.exit(f"Not signed in to {service}. Run: uv run signin.py {service}")
    if tok["expires_at"] - 60 < time.time():
        tok = refresh(service)
    return tok["access_token"]


def _spend(method, path):
    """Count the request against today's allowance, save, and print the total."""
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    usage = read_json(OUT / "usage.json", {})
    if usage.get("date") != today:
        usage = {"date": today, "units": 0, "searches": 0}
    if path == "search":
        usage["searches"] += 1
    else:
        usage["units"] += WRITE_COST if (method, path) in WRITES else 1
    if usage["searches"] > DAILY_SEARCHES or usage["units"] > DAILY_UNITS:
        sys.exit("Daily allowance would be exceeded. Stopping before sending the request.")
    write_json(OUT / "usage.json", usage)
    print(
        f"  allowance {today} (PT): {usage['units']}/{DAILY_UNITS} units, "
        f"{usage['searches']}/{DAILY_SEARCHES} searches"
    )


def _request(service, method, url, params, body):
    params = {k: v for k, v in params.items() if v is not None}
    headers = {"Authorization": f"Bearer {access_token(service)}"}
    with client() as c:
        return check(service, c.request(method, url, params=params, json=body, headers=headers))


def google(method, path, *, body=None, **params):
    _spend(method, path)
    return _request("google", method, GOOGLE_API + path, params, body)


NO_CHANNEL = (
    "This Google account has no YouTube channel. Create one on youtube.com first "
    "(sign in there and pick 'Create a channel'), then run this again."
)


def my_channel():
    """(channel id, title) of the signed-in channel. Stops with a clear message if there is none."""
    try:
        items = google("GET", "channels", mine="true", part="snippet").get("items")
    except ApiError as e:
        if e.reason in ("youtubeSignupRequired", "channelNotFound"):
            sys.exit(NO_CHANNEL)
        raise
    if not items:
        sys.exit(NO_CHANNEL)
    return items[0]["id"], items[0]["snippet"]["title"]


def spotify(path, **params):
    return _request("spotify", "GET", SPOTIFY_API + path, params, None)
