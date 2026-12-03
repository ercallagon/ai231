"""The swift command: a thin front end over the release's setup.py (offline; git and the real build_release.py)."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
CLI = PROJECT / "deploy/pi/swift.py"
CONFIG = "ai231/me4-voice-document-agent/var/config"
RUNTIME = "ai231/me4-voice-document-agent/var/runtime"
GIT_ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@invalid", "GIT_COMMITTER_NAME": "test",
           "GIT_COMMITTER_EMAIL": "test@invalid", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}


def load(home):
    with patch.dict(os.environ, {"HOME": str(home)}):
        spec = importlib.util.spec_from_file_location(f"swift_cli_{abs(hash(home))}", CLI)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class SwiftCommandTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))  # setup.py's paths follow HOME
        self.swift = load(self.home)

    def fake_release(self, rev="abc123def456", version='VERSION = "1.0.0"'):
        folder = self.home / RUNTIME / "releases" / rev
        (folder / "deploy/pi").mkdir(parents=True)
        (folder / "src").mkdir()
        (folder / "RELEASE").write_text(rev + "\n")
        (folder / "deploy/pi/setup.py").write_text(
            "import json, os, sys\n"
            "def start_swift(): pass\n"
            "print(json.dumps({'argv': sys.argv[1:], 'cli': os.environ.get('ME4_CLI')}))\n")
        (folder / "deploy/pi/swift.py").write_text(f"{version}\n")
        config = self.home / CONFIG
        config.mkdir(parents=True, exist_ok=True)
        (config / "pi-lan.env").write_text(f"PYTHONPATH={folder / 'src'}\nME4_PYTHON=/x/venvs/v1/bin/python\n")
        return folder

    def cli(self, *args, path=None):
        env = {"HOME": str(self.home), "PATH": path or "/usr/bin:/bin", "LANG": "C.UTF-8"}
        result = subprocess.run([sys.executable, "-I", str(CLI), *args], capture_output=True, text=True, env=env,
                                timeout=60)
        return result.returncode, result.stdout + result.stderr

    def test_lifecycle_commands_run_the_installed_release_with_swift_hints(self):
        code, out = self.cli("start")
        self.assertNotEqual(code, 0)
        self.assertIn("not set up", out)
        self.assertIn(f"swift {self.swift.VERSION} (not set up)", self.cli("--version")[1])
        self.fake_release()
        code, out = self.cli("start", "--mode", "text")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out), {"argv": ["start", "--mode", "text"], "cli": "1"})
        for command in ("stop", "status", "restart", "rollback"):
            self.assertEqual(json.loads(self.cli(command)[1].splitlines()[0])["argv"], [command])
        self.assertIn("Now on Swift 1.0.0.", self.cli("rollback")[1])
        self.assertEqual(self.cli("--version")[1].strip(), "swift 1.0.0")

    def test_a_release_without_lifecycle_commands_is_named_not_driven(self):
        folder = self.fake_release("0123456789ab", version="")
        (folder / "deploy/pi/setup.py").write_text("raise SystemExit(5)\n")
        code, out = self.cli("start")
        self.assertNotEqual(code, 0)
        self.assertIn("predates the swift command", out)
        self.assertIn(f"swift pre-{self.swift.VERSION} build 0123456789ab", self.cli("--version")[1])

    def test_an_older_installation_is_moved_into_the_one_folder_once(self):
        old_root, old_config = self.home / "swift-me4", self.home / ".config/me4-voice"
        (old_root / "releases/aaaaaaaaaaaa/src").mkdir(parents=True)
        (old_root / "releases/aaaaaaaaaaaa/RELEASE").write_text("aaaaaaaaaaaa\n")
        (old_root / "venvs/v1").mkdir(parents=True)
        (old_config / "credentials").mkdir(parents=True)
        (old_config / "credentials/openrouter.env").write_text("ME4_OPENROUTER_API_KEY=keep\n")
        (old_config / "pi-lan.env").write_text(f"PYTHONPATH={old_root}/releases/aaaaaaaaaaaa/src\n"
                                               f"ME4_PYTHON={old_root}/venvs/v1/bin/python\n")
        os.chmod(old_config / "pi-lan.env", 0o600)
        units = self.home / ".config/systemd/user"
        (units / "me4-pi-lan.service.d").mkdir(parents=True)
        (units / "me4-pi-lan.service").write_text("EnvironmentFile=%h/.config/me4-voice/pi-lan.env\n")
        (units / "me4-pi-lan.service.d/swift-credentials.conf").write_text(
            f"EnvironmentFile=-{old_config}/credentials/openrouter.env\n")
        local = self.home / ".local/bin"
        local.mkdir(parents=True)
        (local / "swift").symlink_to(old_root / "bin/swift")
        (local / "other").write_text("someone else's\n")
        with patch.object(self.swift, "running", return_value=False), patch.object(self.swift.subprocess, "run"):
            self.swift.migrate()
            self.swift.migrate()  # nothing left to do: harmless
        root, config = self.home / RUNTIME, self.home / CONFIG
        self.assertFalse(old_root.exists() or old_config.exists() or (local / "swift").is_symlink())
        self.assertEqual((local / "other").read_text(), "someone else's\n")
        self.assertEqual((config / "credentials/openrouter.env").read_text(), "ME4_OPENROUTER_API_KEY=keep\n")
        self.assertEqual((config / "pi-lan.env").read_text(), f"PYTHONPATH={root}/releases/aaaaaaaaaaaa/src\n"
                                                              f"ME4_PYTHON={root}/venvs/v1/bin/python\n")
        self.assertEqual(stat.S_IMODE((config / "pi-lan.env").stat().st_mode), 0o600)
        self.assertEqual((units / "me4-pi-lan.service").read_text(),
                         "EnvironmentFile=%h/ai231/me4-voice-document-agent/var/config/pi-lan.env\n")
        self.assertIn(f"{config}/credentials/openrouter.env", (units / "me4-pi-lan.service.d/swift-credentials.conf").read_text())
        self.assertEqual(self.swift.installed(), root / "releases/aaaaaaaaaaaa")

    def test_the_command_is_swift_unless_another_program_has_the_name(self):
        folder = self.fake_release()
        (folder / "deploy/pi/swift.py").write_text("#!/usr/bin/python3\nVERSION = \"1.3.1\"\n")
        (self.home / "ai231/me4-voice-document-agent/swift.py").write_text("1.1 front end\n")
        local = self.home / ".local/bin"
        with patch.dict(os.environ, {"PATH": f"{local}:/usr/bin:/bin"}):
            self.assertEqual(self.swift.install_cli(folder), "swift")
            self.assertEqual(self.swift.install_cli(folder), "swift", "rerunning is harmless")
        cli = self.home / "ai231/me4-voice-document-agent/swift"
        self.assertEqual((local / "swift").resolve(), cli)
        self.assertEqual(stat.S_IMODE(cli.stat().st_mode), 0o755)
        self.assertFalse((self.home / "ai231/me4-voice-document-agent/swift.py").exists())
        (local / "swift").unlink()
        toolchain = self.home / "usr-bin"
        toolchain.mkdir()
        (toolchain / "swift").write_text("#!/bin/sh\necho swift-lang\n")
        (toolchain / "swift").chmod(0o755)
        with patch.dict(os.environ, {"PATH": f"{toolchain}:{local}:/usr/bin:/bin"}):
            self.assertEqual(self.swift.install_cli(folder), "swift-me4")
        self.assertFalse((local / "swift").exists(), "the Swift language keeps its name")
        self.assertEqual(self.cli("--version", path=f"{local}:/usr/bin:/bin")[1].strip(), "swift 1.3.1")

    def test_home_assistant_is_set_up_without_editing_a_file(self):
        folder = self.fake_release()
        shutil.copy(PROJECT / "deploy/pi/setup.py", folder / "deploy/pi/setup.py")
        shutil.copy(PROJECT / "deploy/pi/mcp-services.example.json", folder / "deploy/pi/mcp-services.example.json")
        answers = iter(["n", "y", "http://ha.lan:8123/"])  # Spotify no, Home Assistant yes, its address
        with patch("builtins.input", side_effect=lambda prompt="": next(answers)), \
                patch.object(self.swift.getpass, "getpass", return_value="ha-token-value"):
            self.assertEqual(self.swift.integrations(folder, offer=True), ["home_assistant"])
        config = self.home / CONFIG
        services = json.loads((config / "mcp-services.json").read_text())["services"]
        self.assertEqual([(s["name"], s["url"]) for s in services], [("home", "http://ha.lan:8123/api/mcp")])
        self.assertEqual((config / "credentials/other.env").read_text(), "ME4_HOME_ASSISTANT_TOKEN=ha-token-value\n")
        for name in ("mcp-services.json", "credentials/other.env"):
            self.assertEqual(stat.S_IMODE((config / name).stat().st_mode), 0o600)
        from me4_voice import mcp_services
        self.assertEqual([s["name"] for s in mcp_services.load(config / "mcp-services.json", {})], ["home"])

    def test_a_running_swift_is_not_moved(self):
        (self.home / "swift-me4").mkdir()
        with patch.object(self.swift, "running", return_value=True), self.assertRaises(SystemExit):
            self.swift.migrate()
        self.assertTrue((self.home / "swift-me4").is_dir())

    def test_token_is_never_written_to_a_pipe_or_log(self):
        self.fake_release()
        credentials = self.home / CONFIG / "credentials"
        credentials.mkdir(parents=True)
        (credentials / "voice.env").write_text("ME4_VOICE_TOKEN=secret-dashboard-token-value-0123456789\n")
        code, out = self.cli("token")  # captured output, as in an ssh log
        self.assertEqual(code, 1)
        self.assertNotIn("secret-dashboard-token", out)
        self.assertIn("interactive terminal", out)
        with patch.object(self.swift.sys.stdout, "isatty", return_value=True), \
                patch.object(self.swift, "say") as said:
            self.assertEqual(self.swift.show_token(), 0)
        self.assertIn("secret-dashboard-token-value-0123456789", said.call_args.args[0])

    def test_update_keeps_only_the_installed_release_and_the_rollback_target(self):
        root = self.home / RUNTIME
        for rev in ("aaaaaaaaaaaa", "bbbbbbbbbbbb", "cccccccccccc"):
            (root / "releases" / rev).mkdir(parents=True)
        for venv in ("v1", "v2", "v3"):
            (root / "venvs" / venv / "bin").mkdir(parents=True)
        backup = root / "backups/20261201-before-aaaaaaaaaaaa"
        backup.mkdir(parents=True)
        (root / "backups/20261101-before-bbbbbbbbbbbb").mkdir()
        (root / "backups/latest").symlink_to(backup.name)
        (backup / "pi-lan.env").write_text(f"PYTHONPATH={root}/releases/bbbbbbbbbbbb/src\n"
                                           f"ME4_PYTHON={root}/venvs/v2/bin/python\n")
        env = self.home / CONFIG / "pi-lan.env"
        env.parent.mkdir(parents=True)
        env.write_text(f"PYTHONPATH={root}/releases/aaaaaaaaaaaa/src\nME4_PYTHON={root}/venvs/v1/bin/python\n")
        self.swift.prune()
        self.assertEqual(sorted(p.name for p in (root / "releases").iterdir()), ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
        self.assertEqual(sorted(p.name for p in (root / "venvs").iterdir()), ["v1", "v2"])
        self.assertEqual(sorted(p.name for p in (root / "backups").iterdir()), [backup.name, "latest"])

    def test_configure_selects_gpio_or_simulation(self):
        folder = self.fake_release()
        shutil.copy(PROJECT / "deploy/pi/setup.py", folder / "deploy/pi/setup.py")
        args = self.swift.main.__globals__["argparse"].Namespace(
            keys=False, microphone=None, speaker=None, start_mode=None, boot=None,
            spotify=False, home_assistant=False, devices="pi")
        with patch.object(self.swift, "running", return_value=False):
            self.assertEqual(self.swift.configure(args), 0)
        env = self.home / CONFIG / "pi-lan.env"
        self.assertIn("ME4_DEVICE_BACKEND=pi\n", env.read_text())
        args.devices = "simulated"
        with patch.object(self.swift, "running", return_value=False):
            self.assertEqual(self.swift.configure(args), 0)
        self.assertIn("ME4_DEVICE_BACKEND=simulated\n", env.read_text())

    def test_configure_stores_keys_hidden_and_owner_only(self):
        folder = self.fake_release()
        shutil.copy(PROJECT / "deploy/pi/setup.py", folder / "deploy/pi/setup.py")
        credentials = self.home / CONFIG / "credentials"
        credentials.mkdir(parents=True, mode=0o700)
        (credentials / "tavily.env").write_text("ME4_TAVILY_API_KEY=old\n")
        (credentials / "openrouter.env").write_text("ME4_OPENROUTER_API_KEY=keep-me\n")
        answers = iter(["", "dg-new-value", "-", "gh-new-value"])  # openrouter, deepgram, tavily, github
        args = self.swift.main.__globals__["argparse"].Namespace(keys=True, microphone=None, speaker=None,
                                                                 start_mode="text", boot=None,
                                                                 spotify=False, home_assistant=False)
        with patch.object(self.swift.getpass, "getpass", side_effect=lambda prompt: next(answers)) as asked, \
                patch.object(self.swift, "setup_py", return_value=0) as checked, \
                patch.object(self.swift, "running", return_value=False):
            self.assertEqual(self.swift.configure(args), 0)
        self.assertEqual(asked.call_count, 4)
        self.assertEqual((credentials / "openrouter.env").read_text(), "ME4_OPENROUTER_API_KEY=keep-me\n")
        self.assertEqual((credentials / "deepgram.env").read_text(), "ME4_DEEPGRAM_API_KEY=dg-new-value\n")
        self.assertEqual((credentials / "github.env").read_text(), "ME4_GITHUB_TOKEN=gh-new-value\n")
        self.assertFalse((credentials / "tavily.env").exists(), "- removes an optional key")
        for name in ("deepgram.env", "github.env"):
            self.assertEqual(stat.S_IMODE((credentials / name).stat().st_mode), 0o600)
        checked.assert_called_once_with(folder, "credentials")
        self.assertIn("ME4_START_MODE=text\n", (self.home / CONFIG / "pi-lan.env").read_text())


@unittest.skipUnless(shutil.which("git"), "git not installed")
class StagingTests(unittest.TestCase):
    """swift setup/update build the approved tag and place it only after both checksums match."""

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, GIT_ENV | {"HOME": str(self.home)}))
        repo = self.home / "origin"
        project = repo / "me4-voice-document-agent"
        for name in ("src/me4_voice", "tests", "deploy/pi"):
            (project / name).mkdir(parents=True)
        for name in ("requirements.txt", "requirements-voice.txt", "requirements-pi.txt", "requirements-handsfree.txt",
                     "requirements-test.txt", "deploy/pi/requirements-aarch64.lock", "deploy/pi/requirements-x86_64.lock"):
            (project / name).write_text(f"# {name}\n")
        for name in ("build_release.py", "setup.py", "swift.py"):
            shutil.copy(PROJECT / "deploy/pi" / name, project / "deploy/pi" / name)
        (project / "src/me4_voice/__init__.py").write_text("")
        (project / "tests/test_x.py").write_text("")
        git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout
        git("init", "-q", "-b", "main")
        git("add", ".")
        git("commit", "-q", "-m", "base")
        self.base = git("rev-parse", "--short=12", "HEAD").strip()
        (project / "src/me4_voice/__init__.py").write_text("VERSION = 2\n")
        git("commit", "-qam", "a code change")
        self.commit = git("rev-parse", "HEAD").strip()
        git("tag", "-a", "swift-test-tag", "-m", "test release")
        reference = self.home / "reference"
        subprocess.run([sys.executable, "-I", str(project / "deploy/pi/build_release.py"), "bundle", "HEAD",
                        str(reference), "--code-only", self.base], check=True, capture_output=True, cwd=project)
        self.code_sha = sha256(next(reference.glob("*.tar.gz")))
        self.git, self.repo, self.project = git, repo, project

    def publish(self, code_sha):
        meta = {"version": "1.0.0", "tag": "swift-test-tag", "commit": self.commit, "code_only_on": self.base,
                "code_sha256": code_sha, "full_sha256": "0" * 64}
        (self.project / "deploy/pi/release.json").write_text(json.dumps(meta))
        self.git("add", ".")
        self.git("commit", "-qm", "approve")

    def staged(self, swift):
        swift.PYTHON = sys.executable  # the laptop has no /usr/bin/python3.13; the venv identity uses it
        meta = swift.approved(self.repo.as_uri())
        venv = swift.module(self.project).venv_path(self.project, sys.executable)  # same requirement files
        venv.mkdir(parents=True)
        (venv / ".complete").write_text("")  # an existing environment: the code-only bundle is built
        return swift.stage(meta)

    def test_a_verified_build_is_placed_and_a_mismatch_changes_nothing(self):
        self.publish("f" * 64)
        swift = load(self.home)
        with self.assertRaises(SystemExit) as refused:
            self.staged(swift)
        self.assertIn("Integrity check failed", str(refused.exception))
        self.assertFalse((swift.ROOT / "releases").exists(), "nothing is placed when the checksum differs")
        self.assertFalse(list(swift.ROOT.glob("staging.*")), "no staging folder is left behind")

        self.publish(self.code_sha)
        swift = load(self.home)
        swift.PYTHON = sys.executable
        folder = swift.stage(swift.approved(self.repo.as_uri()))
        self.assertEqual(folder, swift.ROOT / "releases" / self.commit[:12])
        self.assertTrue(swift.sums_ok(folder))
        self.assertEqual((folder / "src/me4_voice/__init__.py").read_text(), "VERSION = 2\n")
        self.assertEqual(swift.stage(swift.approved(self.repo.as_uri())), folder, "an intact staged copy is reused")
        (folder / "src/me4_voice/__init__.py").write_text("tampered\n")
        with self.assertRaises(SystemExit) as damaged:
            swift.stage(swift.approved(self.repo.as_uri()))
        self.assertIn("damaged copy", str(damaged.exception))

    def test_an_incomplete_release_description_is_refused(self):
        (self.project / "deploy/pi/release.json").write_text(json.dumps({"version": "1.0.0", "tag": "x"}))
        self.git("add", ".")
        self.git("commit", "-qm", "broken")
        swift = load(self.home)
        with self.assertRaises(SystemExit) as refused:
            swift.approved(self.repo.as_uri())
        self.assertIn("incomplete", str(refused.exception))


if __name__ == "__main__":
    unittest.main()
