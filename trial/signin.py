"""Sign in to Google or Spotify once and save the tokens in trial/out/."""

import argparse
import base64
import hashlib
import secrets
import socketserver
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

import common

PORT = 8321
WAIT_SECONDS = 600
CONN_TIMEOUT = 5  # seconds an idle connection may block the single-threaded server
PATHS = {"google": "/api/connect/youtube/callback", "spotify": "/api/connect/spotify/callback"}
PAGE = b"<html><body><p>Segue trial: it is safe to close this tab. Go back to the terminal.</p></body></html>"


class LocalServer(HTTPServer):
    def server_bind(self):  # skip HTTPServer's slow reverse-DNS lookup of the host name
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


def redirect_uri(service, root=False):
    return f"http://127.0.0.1:{PORT}" + ("" if root else PATHS[service])


def check_state(params, expected):
    """Return the code from the callback, or stop if the state is wrong or the user said no."""
    got = params.get("state", [""])[0]
    if not secrets.compare_digest(got, expected):
        sys.exit("Sign-in refused: the state value did not match. Nothing was saved.")
    if "error" in params:
        sys.exit(f"Sign-in failed: {params['error'][0]}")
    if "code" not in params:
        sys.exit("Sign-in failed: no code in the callback.")
    return params["code"][0]


def capture(uri, auth_url, wait=WAIT_SECONDS):
    """Listen on 127.0.0.1:8321, open the browser, return the callback's query."""
    path = urlparse(uri).path or "/"
    result = {}

    class Handler(BaseHTTPRequestHandler):
        timeout = CONN_TIMEOUT

        def do_GET(self):
            url = urlparse(self.path)
            if url.path != path:
                self.send_response(404)
                self.end_headers()
                return
            result.update(parse_qs(url.query))
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *args):
            pass

    server = LocalServer(("127.0.0.1", PORT), Handler)
    server.timeout = 1
    print(f"Open this address to sign in (also opening your browser):\n{auth_url}")
    webbrowser.open(auth_url)
    deadline = time.time() + wait
    while not result and time.time() < deadline:
        server.handle_request()
    server.server_close()
    if not result:
        sys.exit(f"Timed out after {wait // 60} minutes. Run the command again.")
    return result


def sign_in(service, root):
    cfg = common.SERVICES[service]
    uri = redirect_uri(service, root)
    client_id = common.setting("GOOGLE_CLIENT_ID" if service == "google" else "SPOTIFY_CLIENT_ID")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    query = {
        "client_id": client_id, "redirect_uri": uri, "response_type": "code", "scope": cfg["scope"],
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    }
    if service == "google":
        query.update(access_type="offline", prompt="consent")
    code = check_state(capture(uri, cfg["auth"] + "?" + urlencode(query)), state)

    data = {
        "grant_type": "authorization_code", "code": code, "redirect_uri": uri,
        "client_id": client_id, "code_verifier": verifier,
    }
    if service == "google":
        data["client_secret"] = common.setting("GOOGLE_CLIENT_SECRET")
    with common.client() as c:
        body = common.check(service, c.post(cfg["token"], data=data))
    if "refresh_token" not in body:
        sys.exit("The service returned no refresh token. Remove the app's access in your account and try again.")
    common.write_json(common.token_path(service), {
        "access_token": body["access_token"],
        "refresh_token": body["refresh_token"],
        "expires_at": time.time() + body.get("expires_in", 3600),
        "scope": body.get("scope", cfg["scope"]),
    })


def who(service):
    if service == "spotify":
        return common.spotify("me").get("display_name") or "(no display name)"
    return common.my_channel()[1]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("service", choices=["google", "spotify"])
    ap.add_argument("--root-redirect", action="store_true", help="google only: use http://127.0.0.1:8321 as redirect")
    ap.add_argument("--refresh", action="store_true", help="refresh the saved token instead of signing in")
    args = ap.parse_args(argv)
    try:
        if args.refresh:
            tok = common.refresh(args.service)
            print(f"Refresh worked. New access token valid for about {int(tok['expires_at'] - time.time()) // 60} minutes.")
            return
        sign_in(args.service, args.root_redirect and args.service == "google")
        print(f"Signed in to {args.service} as: {who(args.service)}")
    except common.ApiError as e:
        sys.exit(f"Refresh failed. {e}" if args.refresh else str(e))


if __name__ == "__main__":
    main()
