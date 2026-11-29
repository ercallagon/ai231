"""One-time Spotify sign-in for music control (ME3's `music authorize`, for ME4's credential files).

    python -m me4_voice.spotify_auth

Create an app at developer.spotify.com first and register the redirect URI exactly as below. The script asks for the
app's client ID and secret (hidden), prints Spotify's consent URL, and reads back the complete address the browser
lands on (hidden: it holds a one-time code). It checks the state, exchanges the code with PKCE, and stores the client
ID, secret and refresh token in the dashboard's owner-only credentials file. Nothing secret is printed, and no
listening port is opened: the browser's "can't connect" page after consent is expected; copy its address.
"""

import argparse
import base64
import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

REDIRECT = "http://127.0.0.1:8876/callback"
SCOPES = "user-read-playback-state user-modify-playback-state"
CREDENTIALS = Path.home() / "ai231" / "me4-voice-document-agent" / "var" / "config" / "credentials" / "other.env"
KEYS = ("ME4_SPOTIFY_CLIENT_ID", "ME4_SPOTIFY_CLIENT_SECRET", "ME4_SPOTIFY_REFRESH_TOKEN")


def read_env(path):
    values = {}
    if path.is_file():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not line.lstrip().startswith("#"):
                values[key.strip()] = value.strip()
    return values


def write_private(path, values):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    partial = path.with_name(f".{path.name}.partial")
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write("".join(f"{key}={value}\n" for key, value in values.items()))
    os.replace(partial, path)


def consent_url(accounts, client, redirect, state, verifier):
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return f"{accounts}/authorize?" + urlencode({
        "client_id": client, "response_type": "code", "redirect_uri": redirect, "scope": SCOPES, "state": state,
        "code_challenge_method": "S256", "code_challenge": challenge})


def code_from(callback, state):
    query = parse_qs(urlsplit(callback.strip()).query)
    if query.get("error"):
        raise SystemExit(f"Spotify did not authorize: {query['error'][0]}. Nothing was stored.")
    if query.get("state", [""])[0] != state:
        raise SystemExit("That address is not from this sign-in (state mismatch). Nothing was stored.")
    if not query.get("code"):
        raise SystemExit("That address has no code; copy the whole address after consent. Nothing was stored.")
    return query["code"][0]


def exchange(accounts, client, secret, code, redirect, verifier):
    basic = base64.b64encode(f"{client}:{secret}".encode()).decode()
    request = Request(f"{accounts}/api/token", method="POST", data=urlencode({
        "grant_type": "authorization_code", "code": code, "redirect_uri": redirect,
        "code_verifier": verifier}).encode(), headers={
        "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urlopen(request, timeout=30) as response:  # noqa: S310 (Spotify's accounts service)
            value = json.load(response)
    except HTTPError as error:
        raise SystemExit(f"Spotify refused the sign-in (HTTP {error.code}); check the client ID, secret and the "
                         "registered redirect URI. Nothing was stored.") from None
    if not value.get("refresh_token"):
        raise SystemExit("Spotify returned no refresh token. Nothing was stored.")
    return value["refresh_token"]


def main(argv=None, ask=input, hidden=getpass.getpass):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--redirect", default=REDIRECT, help="the redirect URI registered for the Spotify app")
    parser.add_argument("--credentials", type=Path, default=CREDENTIALS, help="owner-only file to update")
    args = parser.parse_args(argv)
    accounts = os.environ.get("ME4_SPOTIFY_ACCOUNTS", "https://accounts.spotify.com")
    stored = read_env(args.credentials)
    client = stored.get(KEYS[0]) or ask("Spotify app client ID: ").strip()
    secret = stored.get(KEYS[1]) or hidden("Spotify app client secret (hidden): ").strip()
    if not client or not secret:
        raise SystemExit("A client ID and secret are needed. Nothing was stored.")
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(64)
    print(f"Register this redirect URI in the Spotify app: {args.redirect}")
    print("Open this address, sign in and approve:\n" + consent_url(accounts, client, args.redirect, state, verifier))
    callback = hidden("Paste the complete address the browser shows after approval (hidden): ")
    refresh = exchange(accounts, client, secret, code_from(callback, state), args.redirect, verifier)
    write_private(args.credentials, stored | dict(zip(KEYS, (client, secret, refresh))))
    print(f"Stored the Spotify credentials in {args.credentials} (owner-only). Restart the dashboard to use them: "
          "systemctl --user restart me4-pi-lan.service")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
