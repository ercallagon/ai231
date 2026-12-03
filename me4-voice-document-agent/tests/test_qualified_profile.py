"""The qualified intelligence profile ships as versioned release defaults (overnight 2026-12-04: the Pi ran
1.3.13 without it and scored 52% instead of 83-90% on the same questions)."""

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
PROFILE = {"ME4_ANSWER_MODEL": "glm", "ME4_SEMANTIC_VERIFY": "1", "ME4_EVIDENCE_REASONING": "1",
           "ME4_STRUCTURED_CRAG": "0", "ME4_WEB_RECOVERY": "1"}


def load(name, path, home):
    with patch.dict(os.environ, {"HOME": str(home)}):
        spec = importlib.util.spec_from_file_location(f"{name}_{abs(hash(str(home)))}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class QualifiedProfile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)

    def test_release_profile_and_fresh_template_carry_the_five_settings(self):
        setup = load("setup", PROJECT / "deploy/pi/setup.py", self.home)
        self.assertEqual(setup.qualified(PROJECT), PROFILE)
        template = setup.read_env(PROJECT / "deploy/pi/pi-lan.env.example")
        self.assertEqual({key: template.get(key) for key in PROFILE}, PROFILE)

    def test_upgrade_fills_missing_keys_keeps_overrides_and_set_wins(self):
        setup = load("setup", PROJECT / "deploy/pi/setup.py", self.home)
        current = {"ME4_VISUAL_ANSWERS": "1", "ME4_SEMANTIC_VERIFY": "0"}  # an owner's deliberate override
        merged = setup.with_defaults(current, PROFILE, {"ME4_WEB_RECOVERY": "0"})
        self.assertEqual(merged, {"ME4_ANSWER_MODEL": "glm", "ME4_EVIDENCE_REASONING": "1",
                                  "ME4_STRUCTURED_CRAG": "0", "ME4_WEB_RECOVERY": "0"})
        self.assertNotIn("ME4_SEMANTIC_VERIFY", merged)  # the existing 0 stays in the file untouched
        self.assertEqual(setup.with_defaults(dict(PROFILE), PROFILE, {}), {})  # already qualified: no change

    def test_doctor_fails_a_missing_setting_and_warns_on_an_override(self):
        swift = load("swift", PROJECT / "deploy/pi/swift.py", self.home)
        self.assertEqual(swift.qualified_profile(PROJECT), PROFILE)
        env = dict(PROFILE, ME4_PYTHON="/nonexistent/bin/python")
        del env["ME4_SEMANTIC_VERIFY"]
        env["ME4_WEB_RECOVERY"] = "0"
        lines = []
        with patch.object(swift, "installed", return_value=PROJECT), patch.object(swift, "read_env", return_value=env), \
                patch.object(swift, "qualified_profile", return_value=dict(PROFILE)), \
                patch.object(swift, "version_of", return_value="test"), patch.object(swift, "sums_ok", return_value=True), \
                patch.object(swift, "say", side_effect=lambda text="", *a, **k: lines.append(str(text))), \
                patch.object(swift, "module", side_effect=RuntimeError("stop after the profile checks")):
            with self.assertRaises(RuntimeError):
                swift.doctor(SimpleNamespace(offline=True, repository=None))
        text = "\n".join(lines)
        self.assertIn("FAIL  ME4_SEMANTIC_VERIFY is missing: not the qualified configuration", text)
        self.assertIn("WARN  ME4_WEB_RECOVERY=0 overrides the qualified 1", text)
        self.assertIn("OK    ME4_ANSWER_MODEL=glm (qualified)", text)


if __name__ == "__main__":
    unittest.main()
