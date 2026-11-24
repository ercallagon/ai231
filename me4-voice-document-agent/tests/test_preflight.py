"""Deployment preflight: reports every gap, never prints secret values, opens nothing."""

import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from me4_voice import preflight


class PreflightTests(unittest.TestCase):
    def run_preflight(self, text, environ=None):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "pi-lan.env"
            key = Path(tmp) / "server.key"
            key.write_text("k")
            key.chmod(0o644)
            env.write_text(text.replace("{tmp}", tmp))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), patch.dict("os.environ", environ or {}, clear=True):
                status = preflight.main(["--env", str(env)])
        return status, out.getvalue()

    def test_secret_values_are_never_printed_and_only_swift_settings_are_read(self):
        status, out = self.run_preflight("ME4_GITHUB_TOKEN=ghp_doNotPrintThis0123\nME4_VOICE_TOKEN=\"v0ice-secret\"\n"
                                         "# ME4_OLD=1\nME4_DB=/nonexistent/x.sqlite\nME4_DB={tmp}/missing.sqlite\n",
                                         {"OTHER_SERVICE_TOKEN": "elsewhere"})
        self.assertEqual(status, 1)
        for secret in ("ghp_doNotPrintThis0123", "v0ice-secret", "elsewhere", "OTHER_SERVICE", "/nonexistent"):
            self.assertNotIn(secret, out)
        self.assertIn("PASS  me4_github_token set", out)
        self.assertIn("FAIL  me4_db                             missing", out)

    def test_private_key_permissions_and_gpio_requirements_are_checked(self):
        _, out = self.run_preflight("ME4_TLS_KEY={tmp}/server.key\nME4_DEVICE_BACKEND=pi\n")
        self.assertIn("FAIL  me4_tls_key                        not owner-only", out)
        self.assertIn("import gpiozero", out)
        self.assertIn("import me4_voice.devices", out)

    def test_new_database_locations_must_be_creatable(self):
        _, out = self.run_preflight("ME4_DEVICE_DB={tmp}/swift-me4/data/devices.sqlite\n"
                                    "ME4_JOBS_DB=/proc/swift-me4/jobs.sqlite\n")
        self.assertIn("PASS  me4_device_db location             writable", out)
        self.assertIn("FAIL  me4_jobs_db location", out)

    def test_devices_create_a_missing_data_directory(self):
        from me4_voice import devices

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "swift-me4" / "data" / "devices.sqlite"  # as on a fresh Pi upgrade
            owner = devices.Devices(str(path))
            owner.db.close()
            self.assertTrue(path.is_file())
