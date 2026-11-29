"""One-time Spotify sign-in against a loopback accounts double: PKCE, state check, owner-only storage, no secret
printed (offline; no Spotify)."""

import base64
import contextlib
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from me4_voice import spotify_auth

SECRET, REFRESH = "app-secret-" + "s" * 20, "refresh-" + "r" * 40


class Accounts(BaseHTTPRequestHandler):
    challenge = None

    def log_message(self, *args):
        pass

    def do_POST(self):
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        verifier = form["code_verifier"][0]
        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        ok = (self.headers["Authorization"] == "Basic " + base64.b64encode(f"client-1:{SECRET}".encode()).decode()
              and form["grant_type"] == ["authorization_code"] and form["code"] == ["one-time-code"]
              and expected == Accounts.challenge and form["redirect_uri"] == [spotify_auth.REDIRECT])
        body = json.dumps({"access_token": "a", "refresh_token": REFRESH} if ok else {"error": "invalid_grant"})
        self.send_response(200 if ok else 400)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body.encode())


class SpotifyAuthTests(unittest.TestCase):
    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Accounts)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.enterContext(patch.dict(os.environ, {"ME4_SPOTIFY_ACCOUNTS": f"http://127.0.0.1:{server.server_port}"}))
        self.file = Path(self.enterContext(tempfile.TemporaryDirectory())) / "credentials/other.env"

    def sign_in(self, callback):
        out = io.StringIO()
        answers = iter([SECRET])

        def hidden(prompt):
            if "secret" in prompt:
                return next(answers)
            url = next(line for line in out.getvalue().splitlines() if "/authorize?" in line)
            query = parse_qs(urlsplit(url).query)
            Accounts.challenge = query["code_challenge"][0]
            return callback(query["state"][0])

        with contextlib.redirect_stdout(out):
            try:
                code = spotify_auth.main(["--credentials", str(self.file)], ask=lambda _: "client-1", hidden=hidden)
            except SystemExit as error:
                code = str(error)
        for secret in (SECRET, REFRESH, "one-time-code"):
            self.assertNotIn(secret, out.getvalue() + str(code), "a secret was printed")
        return code

    def test_a_consented_sign_in_stores_the_refresh_token_owner_only_beside_other_settings(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("ME4_HOME_ASSISTANT_TOKEN=kept\n")
        code = self.sign_in(lambda state: f"{spotify_auth.REDIRECT}?code=one-time-code&state={state}")
        self.assertEqual(code, 0)
        self.assertEqual(spotify_auth.read_env(self.file), {
            "ME4_HOME_ASSISTANT_TOKEN": "kept", "ME4_SPOTIFY_CLIENT_ID": "client-1",
            "ME4_SPOTIFY_CLIENT_SECRET": SECRET, "ME4_SPOTIFY_REFRESH_TOKEN": REFRESH})
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)

    def test_a_foreign_or_refused_callback_stores_nothing(self):
        for callback, reason in ((lambda s: f"{spotify_auth.REDIRECT}?code=one-time-code&state=forged", "state"),
                                 (lambda s: f"{spotify_auth.REDIRECT}?error=access_denied&state={s}", "access_denied"),
                                 (lambda s: f"{spotify_auth.REDIRECT}?code=wrong&state={s}", "refused")):
            with self.subTest(reason=reason):
                self.assertIn(reason, self.sign_in(callback))
                self.assertFalse(self.file.exists())


if __name__ == "__main__":
    unittest.main()
