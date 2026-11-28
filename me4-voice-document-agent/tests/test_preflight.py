"""Deployment preflight: reports every gap, never prints secret values, opens nothing."""

import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from me4_voice import preflight


class PreflightTests(unittest.TestCase):
    def run_preflight(self, text, environ=None, extra=None):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "pi-lan.env"
            key = Path(tmp) / "server.key"
            key.write_text("k")
            key.chmod(0o644)
            env.write_text(text.replace("{tmp}", tmp))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), patch.dict("os.environ", environ or {}, clear=True):
                files = [env]
                if extra is not None:  # a drop-in credential file, as the unit lists it after pi-lan.env
                    files.append(Path(tmp) / "providers.env")
                    files[-1].write_text(extra)
                status = preflight.main([arg for f in files for arg in ("--env", str(f))])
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

    def test_optional_capabilities_are_reported_truthfully_from_every_environment_file(self):
        _, out = self.run_preflight("ME4_CHROMIUM=/usr/bin/true\n",
                                         extra="ME4_OPENROUTER_API_KEY=sk-or-hidden\nME4_DEEPGRAM_API_KEY=dg-hidden\n")
        self.assertNotIn("FAIL  fresh web research", out, "an absent optional provider never fails preflight")
        self.assertTrue(out.rstrip().splitlines()[-1].endswith("."), "the verdict stays the last line")
        self.assertIn("INFO  fresh web research                 not configured: no ME4_TAVILY_API_KEY", out)
        self.assertIn("INFO  github publishing                  local only", out)
        self.assertIn("INFO  spoken and typed answers           OpenRouter key set", out)
        self.assertIn("INFO  visual photo answers               off", out)
        for secret in ("sk-or-hidden", "dg-hidden"):
            self.assertNotIn(secret, out)
        _, out = self.run_preflight("", extra="ME4_TAVILY_API_KEY=tvly-hidden\nME4_GITHUB_TOKEN=gh-hidden\n"
                                              "ME4_GITHUB_MCP_COMMAND=/nonexistent/github-mcp-server stdio\n")
        self.assertIn("INFO  fresh web research                 Tavily key set", out)
        self.assertIn("INFO  github publishing                  official MCP server", out)
        self.assertIn("FAIL  github mcp binary", out, "a configured but missing binary is a failure, not a pass")
        self.assertNotIn("hidden", out)

    def test_configured_upload_can_boot_without_a_baseline_index(self):
        _, out = self.run_preflight("ME4_DB={tmp}/new.sqlite\nME4_UPLOADS_DIR={tmp}\n")
        self.assertIn("starts empty; upload a document ZIP", out)

    def test_the_lan_dashboard_needs_its_access_token_in_the_service_environment(self):
        _, out = self.run_preflight("ME4_MICROPHONE=plughw:CARD=USBMic,DEV=0\n")
        self.assertIn("FAIL  dashboard access token             missing: the LAN dashboard will not start", out)
        _, out = self.run_preflight("ME4_MICROPHONE=plughw:CARD=USBMic,DEV=0\n", extra="ME4_VOICE_TOKEN=v-hidden\n")
        self.assertIn("PASS  dashboard access token             ME4_VOICE_TOKEN set", out)
        self.assertNotIn("v-hidden", out)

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
