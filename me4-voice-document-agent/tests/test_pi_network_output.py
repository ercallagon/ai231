"""Dynamic Pi address reporting and same-origin dashboard assumptions."""

import importlib.util
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SETUP = Path(__file__).resolve().parents[1] / "deploy/pi/setup.py"
SPEC = importlib.util.spec_from_file_location("pi_setup_network_test", SETUP)
PI_SETUP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PI_SETUP)


class PiNetworkOutputTests(unittest.TestCase):
    def test_hostname_and_current_dhcp_address_are_reported_each_time(self):
        with patch.object(PI_SETUP.platform, "node", return_value="rpi5"), \
                patch.object(PI_SETUP, "run", side_effect=[
                    SimpleNamespace(stdout="192.0.2.8 10.0.0.9 2001:db8::1"),
                    SimpleNamespace(stdout="198.51.100.27 fd00::27")
                ]):
            outputs = []
            for _ in range(2):
                output = StringIO()
                with redirect_stdout(output):
                    PI_SETUP.report_dashboard_addresses()
                outputs.append(output.getvalue())

        self.assertIn("https://rpi5.local:8765/", outputs[0])
        self.assertIn("192.0.2.8", outputs[0])
        self.assertIn("https://192.0.2.8:8765/", outputs[0])
        self.assertIn("198.51.100.27", outputs[1])
        self.assertIn("https://198.51.100.27:8765/", outputs[1])
        self.assertNotIn("192.0.2.8", outputs[1])
        self.assertNotIn("2001:db8::1", outputs[0])


if __name__ == "__main__":
    unittest.main()
