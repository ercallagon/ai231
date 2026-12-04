"""deploy/pi/setup.py in a sandbox HOME that mimics today's Pi deployment.

Real: the script, file moves, permissions, env rewriting, SQLite backups and restores, preflight and the unittest
gate (with a stand-in module list). Stubs (mock evidence): systemctl, journalctl, curl, dpkg-query, sudo and
systemd-run, so no service, package or network is touched. A live run on the Pi remains the deployment itself.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
SHA = "0123abc"
SECRETS = {"ME4_VOICE_TOKEN": "voice-secret-1", "ME4_DEEPGRAM_API_KEY": "dg-secret-2",
           "ME4_OPENROUTER_API_KEY": "or-secret-3", "ME4_SPOTIFY_CLIENT_SECRET": "spot-secret-4"}
STUBS = {
    "systemctl": r'''
import json, os, sys
home = os.environ["HOME"]; state_file = f"{home}/stub-state.json"
state = json.load(open(state_file))
args = [a for a in sys.argv[1:] if a != "--user"]
open(f"{home}/stub-log", "a").write(" ".join(args) + "\n")
names = [a.removesuffix(".service") for a in args[1:]]
if args[0] == "is-active":
    print("\n".join(state.get(n, "inactive") for n in names)); sys.exit(0 if all(state.get(n) == "active" for n in names) else 3)
if args[0] == "list-units":
    print(os.environ.get("STUB_SCOPES", ""))
wants = f"{home}/.config/systemd/user/default.target.wants"
if args[0] == "disable":
    for a in args[1:]:
        if os.path.islink(f"{wants}/{a}"):
            os.unlink(f"{wants}/{a}")
if args[0] == "enable":
    os.makedirs(wants, exist_ok=True)
    for a in args[1:]:
        os.symlink(f"../{a}", f"{wants}/{a}")
if args[0] == "is-enabled":
    print("enabled" if os.path.islink(f"{wants}/{args[1]}") else "disabled")
if args[0] == "show":
    print(os.environ.get("STUB_STATUS_TEXT", "Ready in 3.1 s; everything configured is connected"))
if args[0] in ("start", "stop"):
    if "me4.target" in names:  # the target pulls in both services
        names += ["me4-pi-lan", "me4-pi-lan-jobs"]
    for n in names:
        state[n] = "inactive" if args[0] == "stop" else os.environ.get("STUB_START_STATE", "active")
json.dump(state, open(state_file, "w"))
''',
    "curl": 'import os; print(os.environ.get("STUB_HTTP", "401"), end="")',
    "loginctl": 'print("Linger=no")',
    "hostname": 'print("192.0.2.44 fd00::44")',
    "arecord": 'print("card 2: Device [USB PnP Sound Device], device 0: USB Audio [USB Audio]")',
    "aplay": 'print("card 0: vc4hdmi0 [vc4-hdmi-0], device 0: MAI PCM i2s-hifi-0 []\\ncard 3: UACDemoV10 [UACDemoV1.0], device 0: USB Audio [USB Audio]")',
    "journalctl": 'pass',
    "dpkg-query": 'print("install ok installed", end="")',
    "sudo": 'import os, sys; open(os.environ["HOME"] + "/stub-log", "a").write("SUDO\\n"); sys.exit(1)',
    "systemd-run": r'''
import os, sys
args = sys.argv[1:]; open(os.environ["HOME"] + "/stub-log", "a").write("systemd-run " + " ".join(args[:args.index("--")]) + "\n")
os.execvp(args[args.index("--") + 1], args[args.index("--") + 1:])
''',
}

try:
    import aiohttp  # noqa: F401  (preflight imports the dashboard's requirements)
except ImportError:
    aiohttp = None


def setup_module():
    import importlib.util

    spec = importlib.util.spec_from_file_location("pi_setup", PROJECT / "deploy/pi/setup.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CONFIG = "ai231/me4-voice-document-agent/var/config"
RUNTIME = "ai231/me4-voice-document-agent/var/runtime"


def config_tree(home):
    """The unit files under ~/.config plus Swift's settings, keyed as me4-voice/<file> like before 1.1."""
    return tree(home / ".config") | {f"me4-voice/{k}": v for k, v in tree(home / CONFIG).items()}


def tree(root):
    """Every file's bytes under root, for exact before/after comparisons."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


@unittest.skipIf(aiohttp is None, "voice requirements not installed")
class PiSetupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        h = self.home
        self.runtime = h / "runtime"
        self.runtime.mkdir(mode=0o700)
        # Today's deployment: code and credentials scattered in scratch folders, as found on the Pi.
        old = h / "ai231/me4/scratch/run.x"
        (old / "src").mkdir(parents=True)
        (old / "configs").mkdir()
        self.private(old / "configs/voice.local.env", f"ME4_VOICE_TOKEN={SECRETS['ME4_VOICE_TOKEN']}\n")
        creds = h / "ai231/me4/scratch/zip.y/configs"
        creds.mkdir(parents=True)
        self.private(creds / "deepgram.local.env", f"ME4_DEEPGRAM_API_KEY={SECRETS['ME4_DEEPGRAM_API_KEY']}\n")
        self.private(creds / "openrouter.local.env", f"ME4_OPENROUTER_API_KEY={SECRETS['ME4_OPENROUTER_API_KEY']}\n")
        data = h / "data"
        (data / "bge").mkdir(parents=True)
        (data / "tessdata").mkdir()
        (data / "tessdata/eng.traineddata").write_bytes(b"x")
        (data / "uploads").mkdir(mode=0o700)
        for name in ("documents", "jobs"):
            with sqlite3.connect(data / f"{name}.sqlite") as db:
                db.execute("CREATE TABLE t (v TEXT)")
                db.execute("INSERT INTO t VALUES ('original')")
        tls = h / "ai231/me4/scratch/tls"
        tls.mkdir(parents=True)
        (tls / "server.pem").write_text("CERT")
        self.private(tls / "server.key", "PRIVATE KEY")
        self.env = h / f"{CONFIG}/pi-lan.env"
        self.private(self.env, "\n".join([
            "# Pi LAN dashboard", "ME4_PYTHON=/usr/bin/python3.13", f"PYTHONPATH={old / 'src'}:/elsewhere/deps",
            f"ME4_DB={data / 'documents.sqlite'}", f"ME4_JOBS_DB={data / 'jobs.sqlite'}", f"ME4_BGE_MODEL={data / 'bge'}",
            f"ME4_TESSDATA={data / 'tessdata'}", f"ME4_UPLOADS_DIR={data / 'uploads'}",
            f"ME4_VOICE_LOG={data / 'voice.jsonl'}", "ME4_MICROPHONE=plughw:CARD=USBMic,DEV=0",
            "ME4_SPEAKER=plughw:CARD=USBSpeaker,DEV=0", f"ME4_TLS_CERT={tls / 'server.pem'}",
            f"ME4_TLS_KEY={tls / 'server.key'}", f"ME4_SPOTIFY_CLIENT_SECRET={SECRETS['ME4_SPOTIFY_CLIENT_SECRET']}", ""]))
        units = h / ".config/systemd/user"
        for service, files in (("me4-pi-lan", ("deepgram", "openrouter")), ("me4-pi-lan-jobs", ("openrouter",))):
            (units / f"{service}.service.d").mkdir(parents=True)
            (units / f"{service}.service").write_text(f"[Unit]\nDescription=old {service}\n")
            self.private(units / f"{service}.service.d/pi-local-providers.conf", "[Service]\n" + "".join(
                f"EnvironmentFile=%h/ai231/me4/scratch/zip.y/configs/{f}.local.env\n" for f in files))
        # The approved release, staged as UPGRADE.md step 1 does.
        self.release = h / f"{RUNTIME}/releases" / SHA
        shutil.copytree(PROJECT / "src", self.release / "src", ignore=shutil.ignore_patterns("__pycache__"))
        (self.release / "deploy/pi").mkdir(parents=True)
        for name in ("setup.py", "me4-pi-lan.service", "me4-pi-lan-jobs.service", "me4.target",
                     "me4-echo-cancel.service", "pi-lan.env.example", "setup-lan-tls.sh"):
            shutil.copy2(PROJECT / "deploy/pi" / name, self.release / "deploy/pi" / name)
        for path in PROJECT.glob("requirements*.txt"):
            shutil.copy2(path, self.release / path.name)
        for path in (PROJECT / "deploy/pi").glob("requirements-*.lock"):
            shutil.copy2(path, self.release / "deploy/pi" / path.name)
        (self.release / "RELEASE").write_text(SHA + "\n")
        (self.release / "tests").mkdir()
        (self.release / "deploy/pi/qualification-tests.txt").write_text("# sandbox stand-in\ntest_sandbox_gate\n")
        self.gate(passing=True)
        # A built environment: this interpreter, plus a stand-in for FastEmbed (not installed on the laptop).
        stub = h / "stub-site/fastembed"
        stub.mkdir(parents=True)
        (stub / "__init__.py").write_text("")
        self.venv = h / "venv"
        (self.venv / "bin").mkdir(parents=True)
        python = self.venv / "bin/python"
        python.write_text(f'#!/bin/sh\nPYTHONPATH="{h / "stub-site"}${{PYTHONPATH:+:$PYTHONPATH}}" exec {sys.executable} "$@"\n')
        python.chmod(0o755)
        (self.venv / ".complete").write_text("")
        self.bin = h / "stub-bin"
        self.bin.mkdir()
        for name, body in STUBS.items():
            (self.bin / name).write_text(f"#!{sys.executable}\n{body}")
            (self.bin / name).chmod(0o755)
        (h / "stub-state.json").write_text(json.dumps({"me4-pi-lan": "active", "me4-pi-lan-jobs": "active"}))
        self.before = config_tree(h) | {f"data/{k}": v for k, v in tree(data).items()}

    @staticmethod
    def private(path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o600)

    def gate(self, passing):
        (self.release / "tests/test_sandbox_gate.py").write_text(
            "import unittest\nclass Gate(unittest.TestCase):\n    def test_gate(self):\n"
            f"        self.assertTrue({passing})\n")

    def setup(self, *args, stdin="", **env):
        result = subprocess.run(
            [sys.executable, str(self.release / "deploy/pi/setup.py"), *args], input=stdin, text=True,
            capture_output=True, cwd=self.home, timeout=300, start_new_session=True,  # no tty: getpass reads stdin
            env={"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "C.UTF-8",
                 "XDG_RUNTIME_DIR": str(self.runtime)} | env)
        output = result.stdout + result.stderr
        for secret in SECRETS.values():
            self.assertNotIn(secret, output, "a secret was printed")
        return result.returncode, output

    def install(self, *args, **env):
        # --no-wake: the hands-free models are not downloaded here (test_install_adds_the_hands_free_models).
        return self.setup("install", "--venv", str(self.venv), "--health-wait", "3", "--no-wake", *args, **env)

    def log(self):
        path = self.home / "stub-log"
        return path.read_text().splitlines() if path.exists() else []

    def rows(self, name):
        with sqlite3.connect(self.home / f"data/{name}.sqlite") as db:
            return [row[0] for row in db.execute("SELECT v FROM t")]

    def test_check_is_read_only_and_names_what_install_will_do(self):
        code, out = self.setup("check", "--venv", str(self.venv))
        self.assertEqual(code, 0, out)
        self.assertIn("Credential voice      (ME4_VOICE_TOKEN): collect from", out)
        self.assertIn("configs/voice.local.env", out)
        self.assertIn("Credential tavily     (ME4_TAVILY_API_KEY): not configured (optional)", out)
        self.assertIn("ME4_SPOTIFY_CLIENT_SECRET", out)
        self.assertIn("pi-local-providers.conf", out)
        self.assertEqual(config_tree(self.home) | {f"data/{k}": v for k, v in tree(self.home / "data").items()},
                         self.before)
        self.assertEqual(self.log(), [])

    def test_install_moves_every_credential_to_owner_only_files_and_switches_after_the_gate(self):
        code, out = self.install("--run-tests")
        self.assertEqual(code, 0, out)
        self.assertIn(f"Swift {SHA} is installed and stopped", out)
        config = self.home / CONFIG
        creds = config / "credentials"
        self.assertEqual(stat.S_IMODE(creds.stat().st_mode), 0o700)
        expected = {"voice.env": "ME4_VOICE_TOKEN", "deepgram.env": "ME4_DEEPGRAM_API_KEY",
                    "openrouter.env": "ME4_OPENROUTER_API_KEY", "other.env": "ME4_SPOTIFY_CLIENT_SECRET"}
        self.assertEqual(sorted(p.name for p in creds.iterdir()), sorted(expected))
        for name, key in expected.items():
            self.assertEqual(stat.S_IMODE((creds / name).stat().st_mode), 0o600)
            self.assertEqual((creds / name).read_text(), f"{key}={SECRETS[key]}\n")
        env = self.env.read_text()
        for secret in SECRETS.values():
            self.assertNotIn(secret, env, "pi-lan.env holds no secrets")
        self.assertIn(f"PYTHONPATH={self.release / 'src'}\n", env)
        self.assertIn(f"ME4_PYTHON={self.venv / 'bin/python'}\n", env)
        self.assertIn(f"ME4_TLS_KEY={config / 'tls/server.key'}\n", env)
        self.assertIn(f"ME4_DEVICE_DB={self.home / RUNTIME / 'data/devices.sqlite'}\n", env)
        self.assertIn("# Pi LAN dashboard\n", env, "other lines are kept")
        self.assertEqual((config / "tls/server.key").read_text(), "PRIVATE KEY")
        self.assertEqual(stat.S_IMODE((config / "tls/server.key").stat().st_mode), 0o600)
        units = self.home / ".config/systemd/user"
        dashboard = (units / "me4-pi-lan.service.d/swift-credentials.conf").read_text()
        worker = (units / "me4-pi-lan-jobs.service.d/swift-credentials.conf").read_text()
        self.assertIn("credentials/voice.env", dashboard)
        self.assertNotIn("deepgram", worker, "the worker gets only what it uses")
        self.assertNotIn("scratch", dashboard + worker)
        self.assertEqual([p.name for p in (units / "me4-pi-lan.service.d").iterdir()], ["swift-credentials.conf"])
        self.assertEqual((units / "me4-pi-lan.service").read_bytes(),
                         (self.release / "deploy/pi/me4-pi-lan.service").read_bytes())
        log = self.log()
        self.assertIn("systemd-run --user --scope --quiet --property=TasksMax=256 --property=MemoryMax=1536M", log)
        order = [line.split()[0] for line in log if line.split()[0] in ("stop", "daemon-reload", "enable", "start")]
        self.assertTrue((units / "me4.target").is_file())
        self.assertLess(log.index(next(l for l in log if l.startswith("is-active me4-pi-lan"))),
                        log.index(next(l for l in log if l.startswith("stop"))), "states are read before the stop")
        self.assertEqual(order, ["stop", "daemon-reload"], "gate first, then stop, back up, switch; never enable or start")
        self.assertIn("is-active me4-pi-lan\nis-active me4-pi-lan-jobs".split("\n")[0], log)
        self.assertNotIn("SUDO", log)
        backup = (self.home / f"{RUNTIME}/backups/latest").resolve()
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
        with sqlite3.connect(backup / "me4_jobs_db.sqlite") as db:
            self.assertEqual([r[0] for r in db.execute("SELECT v FROM t")], ["original"])
        for source in ("ai231/me4/scratch/zip.y/configs/deepgram.local.env", "ai231/me4/scratch/run.x/configs/voice.local.env"):
            self.assertTrue((self.home / source).is_file(), "originals are left for the owner to remove after acceptance")

        # Idempotent: a second run changes nothing and restarts nothing.
        mark = len(self.log())
        code, out = self.install()
        self.assertEqual(code, 0, out)
        self.assertIn(f"Already installed at {SHA}. Nothing changed.", out)
        self.assertFalse([line for line in self.log()[mark:] if line.split()[0] in ("stop", "start", "daemon-reload")])

        # Rollback restores configuration, units, drop-ins and databases exactly, and leaves Swift stopped.
        with sqlite3.connect(self.home / "data/jobs.sqlite") as db:
            db.execute("UPDATE t SET v='written by the new release'")
        code, out = self.setup("rollback")
        self.assertEqual(code, 0, out)
        restored = config_tree(self.home)
        for path, content in self.before.items():
            if not path.startswith("data/"):
                self.assertEqual(restored.get(path), content, path)
        self.assertFalse((units / "me4-pi-lan.service.d/swift-credentials.conf").exists())
        self.assertFalse((units / "me4.target").exists(), "a unit only the newer release had is removed")
        self.assertEqual(self.rows("jobs"), ["original"])
        self.assertIn("services: inactive inactive", out)

    def jobs_table(self, *statuses):
        with sqlite3.connect(self.home / "data/jobs.sqlite") as db:
            db.execute("CREATE TABLE jobs (id TEXT, status TEXT)")
            db.executemany("INSERT INTO jobs VALUES (?, ?)", [(str(i), s) for i, s in enumerate(statuses)])

    def checkpoints(self, value):
        with sqlite3.connect(self.home / "data/jobs.checkpoints.sqlite") as db:
            db.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
            db.execute("DELETE FROM t")
            db.execute("INSERT INTO t VALUES (?)", (value,))

    def test_unfinished_background_tasks_block_install_and_a_manual_rollback(self):
        self.jobs_table("completed", "awaiting_approval")
        code, out = self.install()
        self.assertEqual(code, 1, out)
        self.assertIn("1 background task(s) are not finished", out)
        self.assertFalse([line for line in self.log() if line.split()[0] in ("stop", "start", "daemon-reload")])
        self.assertEqual(self.env.read_bytes(), self.before["me4-voice/pi-lan.env"])
        with sqlite3.connect(self.home / "data/jobs.sqlite") as db:
            db.execute("UPDATE jobs SET status='cancelled' WHERE status='awaiting_approval'")
        code, out = self.install()
        self.assertEqual(code, 0, out)
        with sqlite3.connect(self.home / "data/jobs.sqlite") as db:
            db.execute("INSERT INTO jobs VALUES ('new', 'running')")  # started on the new release
        mark = len(self.log())
        code, out = self.setup("rollback")
        self.assertNotEqual(code, 0, out)
        self.assertIn("pass --discard-tasks", out)
        self.assertFalse([line for line in self.log()[mark:] if line.split()[0] == "stop"])
        code, out = self.setup("rollback", "--discard-tasks")
        self.assertEqual(code, 0, out)

    def test_rollback_restores_task_checkpoints_or_sets_new_ones_aside(self):
        self.checkpoints("original")
        code, out = self.install()
        self.assertEqual(code, 0, out)
        backup = (self.home / f"{RUNTIME}/backups/latest").resolve()
        self.assertEqual(stat.S_IMODE((backup / "me4_jobs_checkpoints.sqlite").stat().st_mode), 0o600)
        self.checkpoints("written by the new release")
        code, out = self.setup("rollback")
        self.assertEqual(code, 0, out)
        with sqlite3.connect(self.home / "data/jobs.checkpoints.sqlite") as db:
            self.assertEqual([r[0] for r in db.execute("SELECT v FROM t")], ["original"])
        (self.home / "data/jobs.checkpoints.sqlite").unlink()
        code, out = self.install("--health-wait", "3")  # no checkpoints before this install
        self.assertEqual(code, 0, out)
        self.checkpoints("only the new release's")
        code, out = self.setup("rollback")
        self.assertEqual(code, 0, out)
        self.assertFalse((self.home / "data/jobs.checkpoints.sqlite").exists(), "the old release never resumes them")
        aside = (self.home / f"{RUNTIME}/backups/latest").resolve() / "checkpoints-set-aside.sqlite"
        with sqlite3.connect(aside) as db:
            self.assertEqual([r[0] for r in db.execute("SELECT v FROM t")], ["only the new release's"])

    def test_rollback_preserves_active_and_inflight_uploads_and_restores_indexes(self):
        root = self.home / "data" / "uploads"
        active, pending, later = "a" * 32, "b" * 32, "c" * 32
        for identity in (active, pending, later):
            (root / identity).mkdir()
            (root / identity / "archive.zip").write_bytes(b"keep original upload")
            with sqlite3.connect(root / identity / "documents.sqlite") as db:
                db.execute("CREATE TABLE t (v)")
                db.execute("INSERT INTO t VALUES (?)", (identity,))
        (root / "active.json").write_text(json.dumps({"id": active}))
        (root / "upload.json").write_text(json.dumps({"id": pending, "phase": "indexing"}))
        scope = "me4-ingest-bbbbbbbbbbbb-deadbe.scope"
        code, out = self.install(STUB_SCOPES=f"{scope} loaded active running\nunrelated.scope loaded active running")
        self.assertEqual(code, 0, out)
        self.assertIn(f"stop {scope}", self.log())
        self.assertNotIn("stop unrelated.scope", self.log())
        for identity in (active, pending):
            with sqlite3.connect(root / identity / "documents.sqlite") as db:
                db.execute("UPDATE t SET v='changed by newer release'")
        (root / "upload.json").write_text(json.dumps({"id": later}))
        code, out = self.setup("rollback")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads((root / "upload.json").read_text()), {"id": pending, "phase": "indexing"})
        aside = next((self.home / f"{RUNTIME}/backups/latest").resolve().glob("uploads-after-switch-*"))
        self.assertEqual(json.loads((aside / "upload.json").read_text()), {"id": later})
        for identity in (active, pending):
            with sqlite3.connect(root / identity / "documents.sqlite") as db:
                self.assertEqual(db.execute("SELECT v FROM t").fetchone(), (identity,))
        self.assertTrue(all((root / identity / "archive.zip").is_file() for identity in (active, pending, later)))

    def test_hands_free_settings_belong_to_the_release_and_rollback_returns_the_usb_devices(self):
        code, out = self.install("--set", "ME4_PI_ECHO_CANCEL=1", "--set", "ME4_MICROPHONE=pipewire:me4.aec.source")
        self.assertEqual(code, 0, out)
        env = self.env.read_text()
        self.assertIn("ME4_PI_ECHO_CANCEL=1\n", env)
        self.assertIn("ME4_MICROPHONE=pipewire:me4.aec.source\n", env)
        dropin = (self.home / ".config/systemd/user/me4-pi-lan.service.d/swift-credentials.conf").read_text()
        self.assertIn("[Unit]\nWants=me4-echo-cancel.service\n", dropin, "the canceller starts with the dashboard")
        self.assertNotIn("plughw:CARD=USBMic", env, "the setting replaces the old value")
        state = json.loads((self.home / "stub-state.json").read_text())
        (self.home / "stub-state.json").write_text(json.dumps(state | {"me4-echo-cancel": "active"}))  # enabled after
        code, out = self.setup("rollback")
        self.assertEqual(code, 0, out)
        self.assertTrue([line for line in self.log() if line.startswith("stop") and "me4-echo-cancel.service" in line],
                        "rollback stops the canceller, which returns the USB devices")
        self.assertIn("ME4_MICROPHONE=plughw:CARD=USBMic,DEV=0\n", self.env.read_text())
        code, out = self.install("--set", "ME4_OPENROUTER_API_KEY=x")
        self.assertEqual(code, 1, out)
        self.assertIn("--set takes a non-secret ME4_ setting", out)

    def test_an_environment_is_built_only_from_the_release_wheels(self):
        code, out = self.setup("install", "--python", sys.executable, "--no-apt", "--health-wait", "3", "--no-wake")
        self.assertEqual(code, 1, out)
        self.assertIn("This release has no wheels/ folder", out)
        self.assertFalse([line for line in self.log() if line.split()[0] in ("stop", "start", "daemon-reload")])

    def test_install_copies_scratch_data_into_var_and_keeps_evidence_ids(self):
        app = self.home / "ai231/me4-voice-document-agent"
        corpus = app / "scratch/q/zip-workflow.abc"
        (corpus / "originals").mkdir(parents=True)
        (corpus / "originals/rule.md").write_text("The cutoff is 41 seconds.")
        with sqlite3.connect(corpus / "documents.sqlite") as db:
            db.execute("CREATE VIRTUAL TABLE evidence USING fts5(id UNINDEXED, path UNINDEXED, text)")
            db.execute("INSERT INTO evidence VALUES ('E-1', ?, 'The cutoff is 41 seconds.')",
                       (str(corpus / "originals/rule.md"),))
            db.execute("CREATE TABLE progressive_config (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO progressive_config VALUES ('root', ?)", (str(corpus / "originals"),))
        dash = app / "scratch/q/dash"
        (dash / "document-uploads").mkdir(parents=True)
        (dash / "document-uploads").chmod(0o700)
        upload = dash / "document-uploads" / ("a" * 32)
        upload.mkdir()
        with sqlite3.connect(upload / "documents.sqlite") as db:
            db.execute("CREATE TABLE progressive_sources (path TEXT PRIMARY KEY)")
            db.execute("INSERT INTO progressive_sources VALUES (?)", (str(upload / "originals/a.md"),))
        with sqlite3.connect(dash / "jobs.sqlite") as db:
            db.execute("CREATE TABLE jobs (id TEXT, status TEXT)")
        (dash / "voice.jsonl").write_text('{"turn": 1}\n')
        text = self.env.read_text()
        for key, value in (("ME4_DB", corpus / "documents.sqlite"), ("ME4_JOBS_DB", dash / "jobs.sqlite"),
                           ("ME4_UPLOADS_DIR", dash / "document-uploads"), ("ME4_VOICE_LOG", dash / "voice.jsonl")):
            text = "\n".join(f"{key}={value}" if line.startswith(key + "=") else line for line in text.splitlines()) + "\n"
        self.private(self.env, text)
        code, out = self.install()
        self.assertEqual(code, 0, out)
        env = self.env.read_text()
        data = app / "var/data"
        for key, value in (("ME4_DB", data / "documents/documents.sqlite"), ("ME4_JOBS_DB", data / "jobs.sqlite"),
                           ("ME4_UPLOADS_DIR", data / "document-uploads"), ("ME4_VOICE_LOG", app / "var/log/voice-turns.jsonl")):
            self.assertIn(f"{key}={value}\n", env)
        self.assertNotIn("/scratch/", "".join(l for l in env.splitlines() if l.startswith(("ME4_DB", "ME4_JOBS", "ME4_UP", "ME4_VOICE_LOG"))))
        with sqlite3.connect(data / "documents/documents.sqlite") as db:
            self.assertEqual(db.execute("SELECT id, path FROM evidence WHERE evidence MATCH 'cutoff'").fetchall(),
                             [("E-1", str(data / "documents/originals/rule.md"))])
            self.assertEqual(db.execute("SELECT value FROM progressive_config").fetchone()[0], str(data / "documents/originals"))
        self.assertTrue((data / "documents/originals/rule.md").is_file())
        with sqlite3.connect(data / "document-uploads" / ("a" * 32) / "documents.sqlite") as db:
            self.assertEqual(db.execute("SELECT path FROM progressive_sources").fetchone()[0],
                             str(data / "document-uploads" / ("a" * 32) / "originals/a.md"))
        self.assertEqual((app / "var/log/voice-turns.jsonl").read_text(), '{"turn": 1}\n')
        with sqlite3.connect(corpus / "documents.sqlite") as db:  # the scratch original is untouched (rollback)
            self.assertEqual(db.execute("SELECT path FROM evidence").fetchone()[0], str(corpus / "originals/rule.md"))

    def test_regression_tests_run_only_when_asked_for(self):
        self.gate(passing=False)
        code, out = self.install()
        self.assertEqual(code, 0, out)
        self.assertNotIn("Qualification tests", out)

    def test_a_failing_gate_switches_nothing(self):
        self.gate(passing=False)
        code, out = self.install("--run-tests")
        self.assertEqual(code, 1, out)
        self.assertIn("Not switched: the qualification tests failed. The running services were not touched.", out)
        self.assertFalse([line for line in self.log() if line.split()[0] in ("stop", "start", "daemon-reload")])
        self.assertEqual(self.env.read_bytes(), self.before["me4-voice/pi-lan.env"])

    def test_an_unhealthy_switch_rolls_back_automatically(self):
        code, out = self.install("--start", STUB_HTTP="000")
        self.assertEqual(code, 1, out)
        self.assertIn("Health check failed: the dashboard answered HTTP 000, expected 401. Rolling back.", out)
        restored = config_tree(self.home)
        for path, content in self.before.items():
            if not path.startswith("data/"):
                self.assertEqual(restored.get(path), content, path)
        self.assertEqual(self.rows("documents"), ["original"])
        self.assertIn("services: active active", out)

    def test_install_never_enables_or_starts_and_removes_an_earlier_boot_start(self):
        wants = self.home / ".config/systemd/user/default.target.wants"
        wants.mkdir(parents=True)
        for name in ("me4-pi-lan.service", "me4-pi-lan-jobs.service"):  # as earlier releases left the Pi
            (wants / name).symlink_to(f"../{name}")
        code, out = self.install()
        self.assertEqual(code, 0, out)
        self.assertEqual(list(wants.iterdir()), [], "nothing starts at boot after an upgrade")
        self.assertIn("Removed the boot start that earlier releases enabled", out)
        self.assertIn("Stopping the running Swift for the switch", out)
        self.assertFalse([line for line in self.log() if line.split()[0] in ("enable", "start")])
        state = json.loads((self.home / "stub-state.json").read_text())
        self.assertEqual((state["me4-pi-lan"], state["me4-pi-lan-jobs"]), ("inactive", "inactive"))
        for name in ("me4-pi-lan.service", "me4-pi-lan-jobs.service", "me4-echo-cancel.service"):
            self.assertNotIn("[Install]", (PROJECT / "deploy/pi" / name).read_text().splitlines(), f"{name}: no boot hook")
        self.assertIn("PartOf=me4.target", (PROJECT / "deploy/pi/me4-pi-lan.service").read_text())
        self.assertIn("Type=notify", (PROJECT / "deploy/pi/me4-pi-lan.service").read_text())

    def test_start_status_stop_and_the_boot_opt_in(self):
        self.assertEqual(self.install()[0], 0)
        mark = len(self.log())
        code, out = self.setup("start", "--wait", "3")
        self.assertEqual(code, 0, out)
        self.assertIn("start me4.target", self.log()[mark:])
        self.assertIn("Swift is ready", out)
        self.assertIn("Ready in 3.1 s", out)
        self.assertIn("without linger Swift stops when you log out", out)
        code, out = self.setup("status")
        self.assertEqual(code, 0, out)
        self.assertIn("Boot start: off", out)
        code, out = self.setup("stop")
        self.assertEqual(code, 0, out)
        self.assertIn("Swift is stopped", out)
        self.assertTrue([line for line in self.log() if line.startswith("stop me4-pi-lan.service me4-pi-lan-jobs.service "
                                                                         "me4.target me4-echo-cancel.service")])
        code, out = self.setup("boot", "on")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.home / ".config/systemd/user/default.target.wants/me4.target").is_symlink())
        self.assertEqual(self.install("--set", "ME4_WEATHER_LOCATION=Cebu")[0], 0)
        self.assertTrue((self.home / ".config/systemd/user/default.target.wants/me4.target").is_symlink(),
                        "an upgrade keeps the owner's opt-in")
        code, out = self.setup("boot", "off")
        self.assertEqual(code, 0, out)
        self.assertFalse((self.home / ".config/systemd/user/default.target.wants/me4.target").exists())

    def test_a_start_mode_applies_to_one_start_only(self):
        self.assertEqual(self.install()[0], 0)
        run = self.home / "run"
        run.mkdir(mode=0o700)
        override = run / "me4-voice-start.env"
        code, out = self.setup("start", "--wait", "3", "--mode", "text", XDG_RUNTIME_DIR=str(run))
        self.assertEqual(code, 0, out)
        self.assertEqual(override.read_text(), "ME4_START_MODE=text\n")
        self.assertEqual(stat.S_IMODE(override.stat().st_mode), 0o600)
        self.assertIn("EnvironmentFile=-%t/me4-voice-start.env",
                      (self.home / ".config/systemd/user/me4-pi-lan.service").read_text())
        self.assertEqual(self.setup("stop", XDG_RUNTIME_DIR=str(run))[0], 0)
        self.assertFalse(override.exists(), "a later plain start uses the configured mode")
        self.assertEqual(self.setup("start", "--wait", "3", XDG_RUNTIME_DIR=str(run))[0], 0)
        self.assertFalse(override.exists())
        code, out = self.setup("start", "--mode", "loud", XDG_RUNTIME_DIR=str(run))
        self.assertNotEqual(code, 0)

    def test_a_start_that_is_not_healthy_stops_swift_again(self):
        self.assertEqual(self.install()[0], 0)
        code, out = self.setup("start", "--wait", "3", STUB_HTTP="000")
        self.assertEqual(code, 1, out)
        self.assertIn("Start failed: the dashboard answered HTTP 000, expected 401. Swift was stopped again.", out)
        state = json.loads((self.home / "stub-state.json").read_text())
        self.assertEqual(state["me4-pi-lan"], "inactive")

    def test_install_start_starts_once_and_reports_ready(self):
        code, out = self.install("--start")
        self.assertEqual(code, 0, out)
        self.assertIn(f"Swift {SHA} is running and healthy", out)
        self.assertFalse([line for line in self.log() if line.split()[0] == "enable"])

    def test_missing_required_credentials_stop_before_any_change_and_can_be_entered_hidden(self):
        (self.home / "ai231/me4/scratch/run.x/configs/voice.local.env").unlink()
        code, out = self.install()
        self.assertNotEqual(code, 0)
        self.assertIn("Required credential(s) not found: voice. Rerun with --add-credential voice", out)
        self.assertFalse((self.home / f"{CONFIG}/credentials").exists())
        self.assertEqual(self.log(), [])
        code, out = self.install("--add-credential", "voice", "tavily", stdin="typed-voice-token\ntvly-typed\n")
        self.assertEqual(code, 0, out)
        creds = self.home / f"{CONFIG}/credentials"
        self.assertEqual((creds / "voice.env").read_text(), "ME4_VOICE_TOKEN=typed-voice-token\n")
        self.assertEqual((creds / "tavily.env").read_text(), "ME4_TAVILY_API_KEY=tvly-typed\n")
        self.assertNotIn("typed-voice-token", out)
        self.assertNotIn("tvly-typed", out)
        self.assertIn("INFO  fresh web research                 Tavily key set", out)

    def test_init_refuses_an_already_configured_pi_and_changes_nothing(self):
        code, out = self.setup("init")
        self.assertEqual(code, 0, out)
        self.assertIn("Already initialised", out)
        self.assertEqual(config_tree(self.home) | {f"data/{k}": v for k, v in tree(self.home / "data").items()},
                         self.before)

    def test_init_keeps_no_model_file_whose_checksum_differs(self):
        self.env.unlink()
        fake = self.home / "fake-assets"
        for name in setup_module().ASSETS:
            (fake / name).parent.mkdir(parents=True, exist_ok=True)
            (fake / name).write_bytes(b"not the pinned model")
        code, out = self.setup("init", "--assets-from", str(fake))
        self.assertNotEqual(code, 0)
        self.assertIn("does not match its pinned SHA-256", out)
        self.assertFalse(self.env.exists(), "no configuration is written before the models verify")
        self.assertEqual(list((self.home / f"{RUNTIME}/data").rglob("*.onnx")), [])

    @unittest.skipUnless(os.environ.get("ME4_TEST_PI_ASSETS"), "ME4_TEST_PI_ASSETS (verified bge-small, tessdata) not set")
    def test_init_prepares_a_fresh_pi_that_check_then_accepts(self):
        for fresh in (CONFIG, ".config/systemd", "ai231/me4"):  # a Pi that never ran Swift
            shutil.rmtree(self.home / fresh)
        code, out = self.setup("init", "--assets-from", os.environ["ME4_TEST_PI_ASSETS"], "--hostname", "swift.local")
        self.assertEqual(code, 0, out)
        config = self.home / CONFIG
        env = self.env.read_text()
        root = self.home / RUNTIME
        app = self.home / 'ai231/me4-voice-document-agent'
        self.assertIn(f"ME4_DB={app / 'var/data/documents.sqlite'}\n", env)
        self.assertIn(f"ME4_VOICE_LOG={app / 'var/log/voice-turns.jsonl'}\n", env)
        self.assertTrue((app / 'var/data/document-uploads').is_dir() and (app / 'var/log').is_dir())
        self.assertNotIn('/scratch/', env, 'a fresh Pi never depends on scratch folders')
        self.assertIn("ME4_MICROPHONE=plughw:CARD=Device,DEV=0\n", env)
        self.assertIn("ME4_SPEAKER=plughw:CARD=UACDemoV10,DEV=0\n", env, "HDMI is skipped for the USB speaker")
        self.assertIn(f"ME4_TLS_KEY={config / 'tls/server.key'}\n", env)
        wake = root / "data/wake"
        for key, path in (("ME4_WAKE_ASSETS", wake / "gigaspeech"), ("ME4_WAKE_KEYWORDS", wake / "hey-swift-keywords.txt"),
                          ("ME4_SILERO_MODEL", wake / "silero_vad.onnx")):
            self.assertIn(f"{key}={path}\n", env, "hands-free is configured with no model path to enter")
            self.assertTrue(path.exists())
        self.assertNotIn("/home/pi", env)
        settings = [line.split("=")[0] for line in env.splitlines() if line and not line.startswith("#")]
        self.assertFalse([k for k in settings if any(w in k for w in ("TOKEN", "KEY", "SECRET"))
                          and k not in setup_module().NOT_SECRET], "no secret setting in pi-lan.env")
        token = (config / "credentials/voice.env").read_text()
        self.assertRegex(token, r"^ME4_VOICE_TOKEN=[A-Za-z0-9_-]{43}\n$")
        self.assertNotIn(token.split("=", 1)[1].strip(), out, "the token is never printed")
        for path in (self.env, config / "credentials/voice.env", config / "tls/server.key"):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600, path)
        self.assertEqual(stat.S_IMODE((app / "var/data/document-uploads").stat().st_mode), 0o700)
        self.assertIn("sudo loginctl enable-linger", out)
        self.assertIn("never starts at boot by itself", out)
        self.assertIn("install --add-credential deepgram openrouter", out)
        again = tree(config)
        self.assertEqual(self.setup("init")[0], 0)
        self.assertEqual(tree(config), again, "a second init changes nothing")
        code, out = self.setup("check", "--venv", str(self.venv))
        self.assertEqual(code, 0, out)
        self.assertIn("Credential voice      (ME4_VOICE_TOKEN): present", out)
        self.assertIn("Credential deepgram   (ME4_DEEPGRAM_API_KEY): MISSING (required)", out)

    @unittest.skipUnless(os.environ.get("ME4_TEST_PI_ASSETS"), "ME4_TEST_PI_ASSETS (with wake/) not set")
    def test_install_adds_the_hands_free_models_to_a_configuration_without_them(self):
        self.assertFalse([k for k in setup_module().WAKE_KEYS if k + "=" in self.env.read_text()])
        code, out = self.setup("install", "--venv", str(self.venv), "--health-wait", "3",
                               ME4_ASSETS_FROM=os.environ["ME4_TEST_PI_ASSETS"])
        self.assertEqual(code, 0, out)
        env = self.env.read_text()
        self.assertIn(f"ME4_WAKE_ASSETS={self.home / RUNTIME / 'data/wake/gigaspeech'}\n", env)
        self.assertIn(f"ME4_SILERO_MODEL={self.home / RUNTIME / 'data/wake/silero_vad.onnx'}\n", env)

    def test_hands_free_models_are_downloaded_once_and_kept_only_when_they_verify(self):
        import io
        import tarfile as tar
        module = setup_module()
        files = {"gigaspeech/bpe.model": b"bpe", "gigaspeech/tokens.txt": b"tokens", "silero_vad.onnx": b"vad",
                 "hey-swift-keywords.txt": module.KEYWORDS.encode()}
        archive = io.BytesIO()
        with tar.open(fileobj=archive, mode="w:bz2") as out:
            for name in ("bpe.model", "tokens.txt"):
                info = tar.TarInfo(f"kws-model/{name}")
                info.size = len(files[f"gigaspeech/{name}"])
                out.addfile(info, io.BytesIO(files[f"gigaspeech/{name}"]))
        source = self.home / "downloads"
        source.mkdir()
        (source / "kws.tar.bz2").write_bytes(archive.getvalue())
        (source / "silero_vad.onnx").write_bytes(b"vad")
        digest = lambda body: hashlib.sha256(body).hexdigest()
        target = self.home / "wake"
        with patch.multiple(module, WAKE_FILES={n: digest(b) for n, b in files.items()},
                            WAKE_ARCHIVE=((source / "kws.tar.bz2").as_uri(), digest(archive.getvalue())),
                            SILERO_URL=(source / "silero_vad.onnx").as_uri()), patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ME4_ASSETS_FROM", None)
            settings = module.fetch_wake(target)
            self.assertEqual(settings["ME4_WAKE_ASSETS"], str(target / "gigaspeech"))
            self.assertEqual((target / "gigaspeech/tokens.txt").read_bytes(), b"tokens")
            (source / "kws.tar.bz2").unlink()  # verified files are never fetched again
            self.assertEqual(module.fetch_wake(target), settings)
            (target / "silero_vad.onnx").write_bytes(b"changed")
            (source / "silero_vad.onnx").write_bytes(b"tampered")
            with self.assertRaises(SystemExit) as refused:
                module.fetch_wake(target)
            self.assertIn("pinned SHA-256", str(refused.exception))
            self.assertEqual((target / "silero_vad.onnx").read_bytes(), b"changed", "nothing unverified is kept")

    def test_the_pinned_models_match_the_published_checksums(self):
        published = {line.split()[1].removeprefix("data/"): line.split()[0]
                     for line in (PROJECT / "docs/PI-ASSETS.sha256").read_text().splitlines() if line.strip()}
        self.assertEqual(setup_module().ASSETS, published)

    def test_refuses_to_run_outside_a_staged_release(self):
        (self.release / "RELEASE").write_text("deadbee\n")
        code, out = self.setup("check", "--venv", str(self.venv))
        self.assertNotEqual(code, 0)
        self.assertIn("matching RELEASE file", out)

    def test_a_missing_interpreter_is_named_not_a_traceback(self):
        code, out = self.setup("check", "--python", str(self.home / "no-python3.13"))
        self.assertNotEqual(code, 0)
        self.assertIn("no-python3.13 not found; install it or pass --python", out)
        self.assertNotIn("Traceback", out)


class CredentialCheckTests(unittest.TestCase):
    def test_keys_are_checked_read_only_and_never_printed(self):
        import contextlib
        import io

        module = setup_module()
        seen = []

        def get_json(url, headers, data=None):
            seen.append((url, data))
            if "openrouter" in url:
                return 200, {"data": {"usage": 1.5, "limit": 10}}, {}
            if "deepgram" in url:
                return 401, None, {}
            return 200, [] if "repos" in url else {"login": "owner"}, {"github-authentication-token-expiration": "2027"}

        module.get_json = get_json
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = module.verify_credentials({"ME4_OPENROUTER_API_KEY": "or-secret", "ME4_DEEPGRAM_API_KEY": "dg-secret",
                                              "ME4_GITHUB_TOKEN": "gh-secret"})
        text = out.getvalue()
        self.assertEqual(code, 1, text)
        self.assertIn("OK    openrouter      accepted; used $1.5000 of a $10 limit", text)
        self.assertIn("FAIL  deepgram        refused (HTTP 401)", text)
        self.assertIn("accepted for owner; expires 2027", text)
        self.assertIn("OK    tavily          not configured", text)
        for secret in ("or-secret", "dg-secret", "gh-secret"):
            self.assertNotIn(secret, text)
        self.assertTrue(all(data is None for _, data in seen), "only GET requests")


class Int8ModelTests(unittest.TestCase):
    """install_int8 keeps only pinned bytes and leaves the FP16 folder untouched (stand-in files and pins)."""

    def setUp(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location("pi_setup_int8", PROJECT / "deploy/pi/setup.py")
        self.setup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.setup)
        self.models = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.models / "bge").mkdir()
        pins = {}
        for key in self.setup.ASSETS:
            if key.startswith("bge-small/"):
                name = key.split("/", 1)[1]
                (self.models / "bge" / name).write_text(f"fp16 {name}")
                pins[key] = hashlib.sha256(f"fp16 {name}".encode()).hexdigest()
        self.built = self.models / "built.onnx"
        self.built.write_text("int8 weights")
        self.enterContext(patch.dict(self.setup.ASSETS, pins))
        self.enterContext(patch.object(self.setup, "INT8_ONNX_SHA256", hashlib.sha256(b"int8 weights").hexdigest()))
        self.enterContext(patch.object(self.setup, "say", lambda *a: None))

    def test_pinned_files_make_a_sibling_folder_and_keep_fp16(self):
        target = self.setup.install_int8(self.built, self.models)
        self.assertEqual(target, self.models / "bge-int8")
        self.assertEqual((target / "model_optimized.onnx").read_text(), "int8 weights")
        self.assertEqual((target / "tokenizer.json").read_text(), "fp16 tokenizer.json")
        self.assertEqual((self.models / "bge/model_optimized.onnx").read_text(), "fp16 model_optimized.onnx")

    def test_a_wrong_file_installs_nothing(self):
        self.built.write_text("some other build")
        with self.assertRaises(SystemExit):
            self.setup.install_int8(self.built, self.models)
        self.assertFalse((self.models / "bge-int8").exists())


if __name__ == "__main__":
    unittest.main()
