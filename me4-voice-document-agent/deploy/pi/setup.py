#!/usr/bin/env python3
"""Swift ME4 on the Pi: one idempotent, reversible setup or upgrade from an approved Git release.

Everything lives in ~/ai231/me4-voice-document-agent (releases and environments in var/runtime, settings and
credentials in var/config). Normally swift.py there runs this; directly, from that folder, as the service user:

    python3 var/runtime/releases/REV/deploy/pi/setup.py init         # first time only: config, models, TLS, token
    python3 var/runtime/releases/REV/deploy/pi/setup.py check        # read-only: what install would do
    python3 var/runtime/releases/REV/deploy/pi/setup.py credentials  # read-only: are the stored keys accepted?
    python3 var/runtime/releases/REV/deploy/pi/setup.py install      # gate, back up, switch; Swift stays stopped
    python3 var/runtime/releases/REV/deploy/pi/setup.py start        # warm start; returns when Swift is ready
    python3 var/runtime/releases/REV/deploy/pi/setup.py status       # state, readiness, memory, CPU, temperature
    python3 var/runtime/releases/REV/deploy/pi/setup.py stop         # release every Swift process and device
    python3 var/runtime/releases/REV/deploy/pi/setup.py boot on|off  # opt in to (or out of) starting at boot
    python3 var/runtime/releases/REV/deploy/pi/setup.py rollback     # restore the state before the last install

The Pi is shared: Swift is stopped after boot unless the owner ran "boot on". Installing or upgrading never enables
or starts it ("install --start" starts it once, with automatic rollback if it is not healthy).

Credentials go to owner-only files under var/config/credentials/ (one per provider). Existing ones are
collected, without being printed, from where the running services find them today. Only key names and file
locations are ever printed. Databases stay where they are; install takes consistent copies before switching, and
rollback restores them, the previous environment file, unit files and drop-ins exactly.
"""

import argparse
from datetime import datetime
import getpass
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tarfile
import time

HOME = Path.home()
APP = HOME / "ai231" / "me4-voice-document-agent"  # the one folder Swift uses on the Pi
ROOT = APP / "var" / "runtime"  # releases, environments, models, backups
CONFIG = APP / "var" / "config"  # settings, credentials, TLS
DATA = APP / "var" / "data"  # documents and their indexes, uploads, tasks, devices
LOG = APP / "var" / "log"  # the voice-turn log
# Where releases before 1.1 kept them; swift.py moves both into APP once, and paths are rewritten on install.
LEGACY = ((str(HOME / "swift-me4"), str(ROOT)), (str(HOME / ".config" / "me4-voice"), str(CONFIG)),
          ("%h/.config/me4-voice", "%h/" + str(CONFIG.relative_to(HOME))))
CREDENTIALS = CONFIG / "credentials"
TLS = CONFIG / "tls"
UNITS = HOME / ".config" / "systemd" / "user"
ENV = CONFIG / "pi-lan.env"
DASHBOARD, WORKER = SERVICES = ("me4-pi-lan", "me4-pi-lan-jobs")
ECHO = "me4-echo-cancel"  # optional PipeWire echo canceller (setup-echo-cancel.sh); starts and stops with Swift
TARGET = "me4.target"  # Swift as a whole: start, stop and the boot opt-in act on it
UNIT_FILES = (*[f"{service}.service" for service in SERVICES], TARGET, f"{ECHO}.service")
DROP_IN = "swift-credentials.conf"
# file stem: (key, services that load it, required)
SECRETS = {"voice": ("ME4_VOICE_TOKEN", (DASHBOARD,), True),
           "deepgram": ("ME4_DEEPGRAM_API_KEY", (DASHBOARD,), True),
           "openrouter": ("ME4_OPENROUTER_API_KEY", SERVICES, True),
           "tavily": ("ME4_TAVILY_API_KEY", SERVICES, False),
           "github": ("ME4_GITHUB_TOKEN", SERVICES, False)}
GITHUB_TOKEN_NAMES = ("ME4_GITHUB_TOKEN",)  # the only name github.read_token accepts
OTHER = "other"  # any other secret-named setting found in pi-lan.env (for example Spotify), dashboard only
SECRET_WORDS = ("TOKEN", "KEY", "SECRET", "PASSWORD")
NOT_SECRET = {"ME4_TLS_KEY", "ME4_TLS_CERT", "ME4_WAKE_KEYWORDS"}  # paths
APT = ("python3-venv", "chromium", "python3-gpiozero", "python3-lgpio")
MCP_SHA256 = "34d5a268f65cd1e9b7107fa976f3571ccd575f9df00cec489fec79a039923a22"  # v2.1.0 Linux arm64 archive
MCP_BINARY = ROOT / "bin" / "github-mcp-server-2.1.0"
WORKER_LIMITS = ("TasksMax=256", "MemoryMax=1536M")  # the worker unit's bounds: the gate's tests run under them
DATA_KEYS = ("ME4_DB", "ME4_JOBS_DB", "ME4_DEVICE_DB")
CHECKPOINTS = "ME4_JOBS_CHECKPOINTS"  # LangGraph's task checkpoints beside the jobs database (task_graph.py)
LIVE_TASKS = ("queued", "running", "awaiting_approval", "interrupted")
HEALTH_URL = "https://localhost:8765/"
BGE_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
# The local models every install needs (the same pins and hashes as docs/PI-ASSETS.sha256).
ASSETS = {
    "bge-small/config.json": "13582bcf2effc85b7bf3d3f5532e686bc1c9ce86bb009d10f0ec33cbe92299dd",
    "bge-small/model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
    "bge-small/special_tokens_map.json": "5d5b662e421ea9fac075174bb0688ee0d9431699900b90662acd44b2a350503a",
    "bge-small/tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    "bge-small/tokenizer_config.json": "0b29c7bfc889e53b36d9dd3e686dd4300f6525110eaa98c76a5dafceb2029f53",
    "tessdata/eng.traineddata": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}


# The optional faster embedding model: what deploy/pi/build_int8_bge.py makes from the pinned FP16 file above. It
# lives beside it in bge-int8/; an index keeps using the model that built it (progressive.indexed_model).
INT8_ONNX_SHA256 = "f542c8659a170c8ef433da82141f4109f81a8396fe6c729e74ea8ec6105f77ac"


# Hands-free models (wake phrase and voice activity), from their official releases, checked file by file. The same
# bytes the Pi's room acceptance qualified (2026-11-24).
WAKE_ARCHIVE = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/"
                "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
                "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a")
WAKE_FILES = {
    "gigaspeech/bpe.model": "c8a2a0129c4ab8e463164c142f82d25649661b122c8cd0b7aab5c9e80b90ad24",
    "gigaspeech/decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx":
        "e40ff43297abe815e8898494c17e71bba2152d9d40fa3eb803f75d0f7533329a",
    "gigaspeech/encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx":
        "1e721676515bcd42a186979733981213c66c80db680e1cc582dfedf3be76e678",
    "gigaspeech/joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx":
        "eae9da0c7e1e6c6a3f4cc42d167899c388f6c6701b94cb96320e4f55df79624c",
    "gigaspeech/tokens.txt": "fd2ded4050a55d2b1578870ba8697d02371980217806b7558bd0a5cc60f3ba53",
    "silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
    "hey-swift-keywords.txt": "77acac964e6ae41e34113076a0eb4c0676984026e7c196971c284c94bba04592",
}
SILERO_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
KEYWORDS = "\u2581HE Y \u2581S W IF T @HEY_SWIFT\n"  # "Hey Swift" in the KWS model's BPE tokens
WAKE_KEYS = ("ME4_WAKE_ASSETS", "ME4_WAKE_KEYWORDS", "ME4_SILERO_MODEL")


def relocate(text):
    """A path or setting from before 1.1 (~/swift-me4, ~/.config/me4-voice) rewritten into APP."""
    for old, new in LEGACY:
        text = text.replace(old, new)
    return text


def hint(command):
    """How to run a setup command: "swift ..." through the swift command, else this script."""
    return f"swift {command}" if os.environ.get("ME4_CLI") else f"python3 {Path(__file__).resolve()} {command}"


def asset_url(name):
    if name.startswith("bge-small/"):
        return f"https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q/resolve/{BGE_REVISION}/{name.split('/', 1)[1]}"
    return "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/eng.traineddata"


def say(text=""):
    print(text, flush=True)


def is_secret(key):
    return key not in NOT_SECRET and any(word in key for word in SECRET_WORDS)


def read_lines(path):
    """[(line, key or None)] as systemd's EnvironmentFile reads them. Never sourced."""
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        key = None
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.removeprefix("export ").split("=", 1)[0].strip()
        out.append((line, key))
    return out


def read_env(path):
    values = {}
    if Path(path).is_file():
        for line, key in read_lines(path):
            if key:
                values[key] = line.split("=", 1)[1].strip().strip("\"'")
    return values


def write_private(path, text, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_name(f".{path.name}.partial")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def run(command, check=True, **kwargs):
    return subprocess.run(command, check=check, text=True, **kwargs)


def systemctl(*args, check=True):
    return run(["systemctl", "--user", *args], check=check, capture_output=True)


def release():
    """The staged release this script belongs to; its directory must be named by the approved commit."""
    folder = Path(__file__).resolve().parents[2]
    marker = folder / "RELEASE"
    sha = marker.read_text().strip() if marker.is_file() else ""
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha) or folder.name != sha or folder.parent != (ROOT / "releases").resolve():  # ROOT may be a link
        raise SystemExit(f"Run this from a release staged as {ROOT}/releases/<commit> with a matching RELEASE file.")
    return folder, sha


def dropin_files(service):
    folder = UNITS / f"{service}.service.d"
    return sorted(folder.glob("*.conf")) if folder.is_dir() else []


def dropin_env_files():
    """EnvironmentFile= paths the current drop-ins load (systemd %h expanded)."""
    files = []
    for service in SERVICES:
        for conf in dropin_files(service):
            for line in conf.read_text().splitlines():
                if line.strip().startswith("EnvironmentFile="):
                    value = line.split("=", 1)[1].strip().lstrip("-").replace("%h", str(HOME))
                    files.append(Path(value))
    return files


def old_configs(current):
    """configs/ next to the code the services run today: Swift falls back to <project>/configs/<name>.local.env."""
    return [Path(entry).parent / "configs" for entry in current.get("PYTHONPATH", "").split(":")[:1] if entry]


def credential_sources(current):
    """Where the running services can find each secret today, in the order Swift would use them."""
    sources = {}
    for stem, (key, _, _) in SECRETS.items():
        found = []
        if current.get(key):
            found.append(ENV)
        found += [path for path in dropin_env_files() if path.is_file() and read_env(path).get(key)]
        found += [path for folder in old_configs(current) for path in [folder / f"{stem}.local.env"]
                  if path.is_file() and read_env(path).get(key)]
        sources[stem] = found
    return sources


def credential_file(stem):
    return CREDENTIALS / f"{stem}.env"


def lock_file(folder):
    return folder / "deploy" / "pi" / f"requirements-{platform.machine()}.lock"


def requirement_files(folder):
    return [folder / name for name in ("requirements.txt", "requirements-voice.txt", "requirements-pi.txt",
                                       "requirements-handsfree.txt")] + [lock_file(folder)]


def checkpoint_db(jobs_db):
    return Path(jobs_db).with_suffix(".checkpoints.sqlite")


def live_tasks(current):
    """Background tasks that are not finished. Switching code under them would mix task engines' state."""
    path = current.get("ME4_JOBS_DB")
    if not path or not Path(path).is_file():
        return 0
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return db.execute(f"SELECT count(*) FROM jobs WHERE status IN ({','.join('?' * len(LIVE_TASKS))})",
                          LIVE_TASKS).fetchone()[0]
    except sqlite3.OperationalError:  # no task table yet
        return 0
    finally:
        db.close()


def venv_path(folder, python):
    digest = hashlib.sha256()
    for path in requirement_files(folder):
        digest.update(path.read_bytes() if path.is_file() else b"")
    digest.update(run([python, "-c", "import sys; print(sys.version)"], capture_output=True).stdout.encode())
    return ROOT / "venvs" / digest.hexdigest()[:12]


def missing_apt():
    missing = []
    for package in APT:
        result = run(["dpkg-query", "-W", "-f=${Status}", package], check=False, capture_output=True)
        if "install ok installed" not in result.stdout:
            missing.append(package)
    return missing


def plan(folder, sha, args):
    current = {key: relocate(value) for key, value in read_env(ENV).items()}
    sources = credential_sources(current)
    secrets = {}
    for stem, (key, _, required) in SECRETS.items():
        if credential_file(stem).is_file():
            secrets[stem] = "present"
        elif sources[stem]:
            secrets[stem] = f"collect from {sources[stem][0]}"
        elif stem in (args.add_credential or []):
            secrets[stem] = "ask (hidden prompt)"
        else:
            secrets[stem] = "MISSING (required)" if required else "not configured (optional)"
    others = sorted(key for key in current if is_secret(key) and key not in {k for k, _, _ in SECRETS.values()})
    tls = {key: current[key] for key in ("ME4_TLS_CERT", "ME4_TLS_KEY")
           if current.get(key) and not Path(current[key]).is_relative_to(CONFIG)}
    scratch = {key: current[key] for key in (*DATA_KEYS, "ME4_UPLOADS_DIR", "ME4_VOICE_LOG", "ME4_BGE_MODEL",
                                             "ME4_TESSDATA") if "/scratch/" in current.get(key, "")}
    return {"release": sha, "current": current, "secrets": secrets, "other_secrets": others, "tls": tls,
            "settings": settings(getattr(args, "set", None)),
            "scratch_data": scratch, "data_moves": data_moves(current), "apt_missing": [] if args.no_apt else missing_apt(),
            "replaced_dropins": [str(p) for s in SERVICES for p in dropin_files(s) if p.name != DROP_IN]}


def qualified(folder):
    """The release's qualified intelligence profile (deploy/pi/qualification.env), as versioned defaults.
    Overnight 2026-12-04: 1.3.13 installed by swift update ran without them and scored 52% instead of 83-90%."""
    path = Path(folder) / "deploy/pi/qualification.env"
    return read_env(path) if path.is_file() else {}


def with_defaults(current, defaults, explicit):
    """Qualified defaults fill only keys the current file lacks (an existing value is an intentional override);
    --set values always win."""
    return {key: value for key, value in defaults.items() if key not in current} | explicit


def settings(pairs):
    """--set KEY=VALUE: non-secret ME4_ settings for the new release only (rollback restores the old file)."""
    out = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep or not re.fullmatch(r"ME4_[A-Z0-9_]+", key) or is_secret(key) or "\n" in value:
            raise SystemExit(f"--set takes a non-secret ME4_ setting as KEY=VALUE: {key or pair!r}. Nothing was changed.")
        out[key] = value
    return out


def next_env(folder, venv, plan_):
    """The new pi-lan.env: every existing setting kept, secrets moved out, code and paths pointed at the release."""
    current = plan_["current"]
    changes = {"ME4_PYTHON": str(venv / "bin" / "python"), "PYTHONPATH": str(folder / "src"), **plan_["settings"]}
    if "ME4_TLS_CERT" in plan_["tls"]:
        changes["ME4_TLS_CERT"] = str(TLS / "server.pem")
    if "ME4_TLS_KEY" in plan_["tls"]:
        changes["ME4_TLS_KEY"] = str(TLS / "server.key")
    if not current.get("ME4_DEVICE_DB"):
        changes["ME4_DEVICE_DB"] = str(ROOT / "data" / "devices.sqlite")
    if not current.get("ME4_CHROMIUM") and Path("/usr/bin/chromium").is_file():
        changes["ME4_CHROMIUM"] = "/usr/bin/chromium"
    if not current.get("ME4_GITHUB_MCP_COMMAND") and MCP_BINARY.is_file():
        changes["ME4_GITHUB_MCP_COMMAND"] = f"{MCP_BINARY} stdio"
    lines, seen = [], set()
    for line, key in read_lines(ENV) if ENV.is_file() else []:
        line = relocate(line)
        if key and is_secret(key):
            continue  # now in var/config/credentials/
        if key in changes:
            if key in seen:
                continue
            line, _ = f"{key}={changes[key]}", seen.add(key)
        lines.append(line)
    lines += [f"{key}={value}" for key, value in changes.items() if key not in seen]
    return "\n".join(lines) + "\n"


def echo_enabled(env_text):
    return "ME4_PI_ECHO_CANCEL=1" in [line.strip() for line in env_text.splitlines()]


def dropin_text(service, echo=False):
    lines = ["# Written by deploy/pi/setup.py: Swift's credentials, one owner-only file per provider."]
    if service == DASHBOARD and echo:  # ME4_PI_ECHO_CANCEL=1: the canceller starts and stops with the dashboard
        lines += ["[Unit]", f"Wants={ECHO}.service"]
    lines.append("[Service]")
    for stem, (_, services, _) in SECRETS.items():
        if service in services:
            lines.append(f"EnvironmentFile=-{CREDENTIALS}/{stem}.env")
    if service == DASHBOARD:
        lines.append(f"EnvironmentFile=-{CREDENTIALS}/{OTHER}.env")
    return "\n".join(lines) + "\n"


def show(plan_, folder, venv):
    say(f"Release {plan_['release']} at {folder}")
    say(f"Python environment: {venv} ({'ready' if (venv / '.complete').is_file() else 'will be built'})")
    say(f"System packages to install: {', '.join(plan_['apt_missing']) or 'none'}")
    for stem, state in plan_["secrets"].items():
        say(f"Credential {stem:<10} ({SECRETS[stem][0]}): {state}")
    if plan_["other_secrets"]:
        say(f"Secret settings moved out of pi-lan.env into credentials/{OTHER}.env: {', '.join(plan_['other_secrets'])}")
    for key, path in plan_["tls"].items():
        say(f"{key}: copied from {path} into {TLS}")
    for path in plan_["replaced_dropins"]:
        say(f"Drop-in replaced (kept in the backup): {path}")
    for key, (source, target, _) in plan_["data_moves"].items():
        say(f"{key}: copied from {source} to {target} (the scratch copy is left untouched)")
    if MCP_BINARY.is_file():
        say(f"GitHub MCP server: {MCP_BINARY}")
    for key, value in plan_["settings"].items():
        say(f"Setting for this release: {key}={value}")


def ensure_venv(folder, python):
    venv = venv_path(folder, python)
    if (venv / ".complete").is_file():
        return venv
    if venv.exists():  # an interrupted build: start again (it is marked complete only at the end)
        shutil.rmtree(venv)
    venv.parent.mkdir(parents=True, exist_ok=True)
    say(f"Building the Python environment {venv.name} (system packages visible for gpiozero and lgpio)…")
    wheels, lock = folder / "wheels", lock_file(folder)
    if not wheels.is_dir() or not lock.is_file():
        raise SystemExit(f"This release has no wheels/ folder or {lock.name}: stage it from the bundle that "
                         "deploy/pi/build_release.py makes. Nothing was changed.")
    run([python, "-m", "venv", "--system-site-packages", str(venv)])
    # Offline and reproducible: only the release's wheels, each checked against the lock's hashes; no resolver.
    run([str(venv / "bin" / "python"), "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check",
         "--no-index", "--find-links", str(wheels), "--only-binary", ":all:", "--no-deps", "--require-hashes",
         "-r", str(lock)])
    freeze = run([str(venv / "bin" / "python"), "-m", "pip", "freeze"], capture_output=True).stdout
    (venv / "freeze.txt").write_text(freeze)
    (venv / ".complete").write_text(datetime.now().isoformat())
    return venv


def install_mcp(archive):
    digest = hashlib.sha256(Path(archive).read_bytes()).hexdigest()
    if digest != MCP_SHA256:
        raise SystemExit("The GitHub MCP archive does not match the v2.1.0 arm64 release checksum; nothing installed.")
    with tarfile.open(archive) as bundle:
        member = bundle.getmember("github-mcp-server")
        if not member.isfile():
            raise SystemExit("Unexpected GitHub MCP archive layout.")
        data = bundle.extractfile(member).read()
    MCP_BINARY.parent.mkdir(parents=True, exist_ok=True)
    temporary = MCP_BINARY.with_name(MCP_BINARY.name + ".partial")
    temporary.write_bytes(data)
    os.chmod(temporary, 0o700)
    os.replace(temporary, MCP_BINARY)
    version = run([str(MCP_BINARY), "--version"], capture_output=True).stdout
    say(f"GitHub MCP server installed: {' '.join(version.split()[:5])}")


def collect_credentials(plan_, args):
    CREDENTIALS.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(CREDENTIALS, 0o700)
    current = plan_["current"]
    sources = credential_sources(current)
    for stem, (key, _, _) in SECRETS.items():
        target = credential_file(stem)
        if target.is_file():
            if stem in (args.add_credential or []):
                say(f"Credential {stem}: kept the existing file (delete {target} to replace it).")
            continue
        value = next((read_env(path).get(key) for path in sources[stem]), None)
        if not value and stem in (args.add_credential or []):
            value = getpass.getpass(f"{key} (input hidden, empty to skip): ").strip()
        if value:
            write_private(target, f"{key}={value}\n")
            say(f"Credential {stem}: stored in {target} (owner-only).")
    if plan_["other_secrets"]:
        target = credential_file(OTHER)
        kept = read_env(target)
        text = "".join(f"{key}={value}\n" for key, value in (kept | {
            key: current[key] for key in plan_["other_secrets"] if key not in kept}).items())
        write_private(target, text)
    for key, name in (("ME4_TLS_CERT", "server.pem"), ("ME4_TLS_KEY", "server.key")):
        if key in plan_["tls"] and not (TLS / name).is_file():
            write_private(TLS / name, "")
            shutil.copyfile(plan_["tls"][key], TLS / name)
            os.chmod(TLS / name, 0o600)


def gate(folder, venv, env_file, current, run_tests=False):
    """Preflight with the new environment before anything is switched: configuration, credentials, models and
    imports, in seconds. The regression tests are a developer check, run only with --run-tests."""
    python = str(venv / "bin" / "python")
    base = {"PATH": "/usr/bin:/bin", "HOME": str(HOME), "LANG": "C.UTF-8", "LANGSMITH_TRACING": "false",
            "HF_HUB_OFFLINE": "1"}
    files = [env_file, *(credential_file(stem) for stem in [*SECRETS, OTHER] if credential_file(stem).is_file())]
    say("Preflight with the new configuration:")
    preflight = run([python, "-m", "me4_voice.preflight", *[arg for f in files for arg in ("--env", str(f))]],
                    check=False, cwd=folder, env=base | {"PYTHONPATH": str(folder / "src")})
    if preflight.returncode:
        return "preflight did not print Ready."
    if not run_tests:
        return None
    modules = [line.strip() for line in (folder / "deploy" / "pi" / "qualification-tests.txt").read_text().splitlines()
               if line.strip() and not line.startswith("#")]
    test_env = base | {"PYTHONPATH": f"{folder / 'src'}:{folder / 'tests'}"}
    if Path("/usr/bin/chromium").is_file():
        test_env["ME4_TEST_CHROMIUM"] = "/usr/bin/chromium"
    if current.get("ME4_TESSDATA"):
        test_env["ME4_TEST_TESSDATA"] = current["ME4_TESSDATA"]
    if MCP_BINARY.is_file():
        test_env["ME4_TEST_GITHUB_MCP"] = str(MCP_BINARY)
    command = [python, "-m", "unittest", "-q", *modules]
    if scope := shutil.which("systemd-run"):  # the worker's own task and memory bounds
        command = [scope, "--user", "--scope", "--quiet", *[f"--property={limit}" for limit in WORKER_LIMITS],
                   "--", *command]
        test_env |= {key: os.environ[key] for key in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
                     if key in os.environ}  # systemd-run --user reaches the user manager through these
    say(f"Qualification tests ({len(modules)} modules, under {' '.join(WORKER_LIMITS)})…")
    started = time.monotonic()
    tests = run(command, check=False, cwd=folder, env=test_env, timeout=1800)
    if tests.returncode:
        return "the qualification tests failed"
    say(f"Qualification tests passed in {time.monotonic() - started:.0f} s.")
    return None


def backup_database(source, target):
    with sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    os.chmod(target, 0o600)


def data_moves(current):
    """Data that a qualification run left under a scratch/ folder, and where install copies it: documents (the
    index with its originals) and uploads into var/data, the voice log into var/log, models into var/runtime.
    Returns {key: (source, target, new value)}."""
    moves = {}
    for key, target in (("ME4_DB", DATA / "documents"), ("ME4_UPLOADS_DIR", DATA / "document-uploads"),
                        ("ME4_JOBS_DB", DATA / "jobs.sqlite"), ("ME4_DEVICE_DB", DATA / "devices.sqlite"),
                        ("ME4_VOICE_LOG", LOG / "voice-turns.jsonl"), ("ME4_BGE_MODEL", ROOT / "data/models/bge"),
                        ("ME4_TESSDATA", ROOT / "data/models/tessdata")):
        value = current.get(key, "")
        if "/scratch/" not in value:
            continue
        source = Path(value)
        if key == "ME4_DB" and "scratch" not in source.parent.name:  # the index travels with its originals
            moves[key] = (source.parent, target, str(target / source.name))
        elif key == "ME4_DB":
            moves[key] = (source, DATA / source.name, str(DATA / source.name))
        else:
            moves[key] = (source, target, str(target))
    return moves


def rewrite_paths(db_path, pairs):
    """Absolute paths stored in an index, uploads or tasks database follow the data's new folder. Evidence IDs use
    paths relative to the indexed folder, so they do not change."""
    with sqlite3.connect(db_path) as db:
        tables = db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall()
        virtual = [name for name, sql in tables if (sql or "").upper().startswith("CREATE VIRTUAL")]
        for name, _ in tables:
            if name.startswith("sqlite_") or any(name.startswith(v + "_") for v in virtual):
                continue  # FTS5 shadow tables change through their table
            columns = [row[1] for row in db.execute(f'PRAGMA table_info("{name}")') if row[2].upper() in ("", "TEXT")]
            for column in columns:
                for old, new in pairs:
                    db.execute(f'UPDATE "{name}" SET "{column}" = replace("{column}", ?, ?) '
                               f'WHERE instr("{column}", ?) > 0', (old, new, old))


def copy_data(moves):
    """Copy (never move) each item to its permanent place with Swift stopped; databases through SQLite's backup.
    The scratch originals stay untouched, so rollback still finds them. An earlier copy is set aside, not lost."""
    pairs = [(str(source), str(target)) for source, target, _ in moves.values()]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for source, target, _ in moves.values():
        if not source.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if target.exists():
            target.rename(target.with_name(f"{target.name}.before-{stamp}"))
        partial = target.with_name(f".{target.name}.partial")
        if partial.exists():
            shutil.rmtree(partial) if partial.is_dir() else partial.unlink()
        if source.is_dir():
            shutil.copytree(source, partial, symlinks=True,
                            ignore=shutil.ignore_patterns("*.sqlite", "*.sqlite-wal", "*.sqlite-shm"))
            for db in source.rglob("*.sqlite"):
                backup_database(db, partial / db.relative_to(source))
            for path in [*partial.rglob("*.sqlite"), *partial.rglob("*.json")]:
                if path.suffix == ".sqlite":
                    rewrite_paths(path, pairs)
                else:
                    text = path.read_text(errors="replace")
                    new = text
                    for old, replacement in pairs:
                        new = new.replace(old, replacement)
                    if new != text:
                        path.write_text(new)
        elif source.suffix == ".sqlite":
            backup_database(source, partial)
            rewrite_paths(partial, pairs)
            if checkpoint_db(source).is_file():
                backup_database(checkpoint_db(source), checkpoint_db(target))
        else:
            shutil.copy2(source, partial)
        os.replace(partial, target)
        say(f"Copied {source} to {target}")


def service_states():
    return {service: systemctl("is-active", service, check=False).stdout.strip() for service in (*SERVICES, ECHO)}


def upload_identity(pointer):
    content = json.loads(pointer.read_text())
    identity = content.get("id", "") if isinstance(content, dict) else ""
    if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{32}", identity):
        raise ValueError(f"Invalid corpus ID in {pointer.name}.")
    return identity


def stop_ingest_scopes(path, every=False):
    # Scoped imports are outside the dashboard's cgroup. Closing them leaves SQLite checkpoints intact.
    if every:
        prefix = "me4-ingest-"
        pattern = rf"{prefix}[a-f0-9]{{12}}-[a-f0-9]{{6}}\.scope"
    elif not path or not (pointer := Path(path) / "upload.json").is_file():
        return
    else:
        prefix = f"me4-ingest-{upload_identity(pointer)[:12]}-"
        pattern = rf"{prefix}[a-f0-9]{{6}}\.scope"
    listing = systemctl("list-units", "--type=scope", "--state=active", "--no-legend", "--plain", f"{prefix}*.scope")
    scopes = [line.split()[0] for line in listing.stdout.splitlines() if line.strip()]
    matching = [scope for scope in scopes if re.fullmatch(pattern, scope)]
    if matching:
        systemctl("stop", *matching)


def backup_uploads(path, folder):
    if not path or not (root := Path(path).resolve()).is_dir():
        return None
    copied = {"root": str(root), "pointers": [], "indexes": []}
    snapshot = folder / "uploads"
    snapshot.mkdir(mode=0o700)
    with (root / "upload.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        identities = set()
        for name in ("active.json", "upload.json"):
            source = root / name
            if source.is_file():
                identities.add(upload_identity(source))
                shutil.copy2(source, snapshot / name)
                copied["pointers"].append(name)
        for identity in sorted(identities):
            database = root / identity / "documents.sqlite"
            if database.is_file():
                backup_database(database, snapshot / f"{identity}.sqlite")
                copied["indexes"].append(identity)
        copied["identities"] = sorted(identities)
    return copied


def restore_uploads(copied, folder):
    if not copied:
        return
    root = Path(copied["root"])
    snapshot = folder / "uploads"
    aside = folder / f"uploads-after-switch-{time.time_ns()}"
    aside.mkdir(mode=0o700)
    for identity in copied["identities"]:
        destination = root / identity / "documents.sqlite"
        if destination.is_file():
            backup_database(destination, aside / f"{identity}.sqlite")
        if identity in copied["indexes"]:
            shutil.copyfile(snapshot / f"{identity}.sqlite", destination)
        elif destination.is_file():
            destination.unlink()  # The completed snapshot is in aside. The old release starts from the archive.
        for suffix in ("-wal", "-shm"):
            Path(str(destination) + suffix).unlink(missing_ok=True)
    for name in ("active.json", "upload.json"):
        destination = root / name
        if destination.is_file():
            shutil.copy2(destination, aside / name)
        if name in copied["pointers"]:
            write_private(destination, (snapshot / name).read_text())
        elif destination.is_file():
            destination.unlink()  # The newer pointer was saved above and its archive remains in place.


def take_backup(sha, current, states):
    """Consistent copies, taken with the services stopped; states are those from before the stop."""
    folder = ROOT / "backups" / f"{datetime.now():%Y%m%d-%H%M%S}-before-{sha}"
    folder.mkdir(parents=True, mode=0o700)
    manifest = {"release": sha, "created": datetime.now().isoformat(), "active": states, "env": ENV.is_file(),
                "units": [], "dropins": {}, "databases": {},
                "echo_cancel": states.get(ECHO, "inactive")}
    if ENV.is_file():
        shutil.copy2(ENV, folder / "pi-lan.env")
    manifest["boot"] = boot_state()
    for name in UNIT_FILES:
        if (UNITS / name).is_file():
            shutil.copy2(UNITS / name, folder / name)
            manifest["units"].append(name)
    for service in SERVICES:
        manifest["dropins"][service] = [conf.name for conf in dropin_files(service)]
        for conf in dropin_files(service):
            (folder / "dropins" / service).mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copy2(conf, folder / "dropins" / service / conf.name)
    paths = {key: current[key] for key in DATA_KEYS if current.get(key)}
    if current.get("ME4_JOBS_DB"):
        paths[CHECKPOINTS] = manifest["checkpoints"] = str(checkpoint_db(current["ME4_JOBS_DB"]))
    for key, path in paths.items():
        if Path(path).is_file():
            backup_database(path, folder / f"{key.lower()}.sqlite")
            manifest["databases"][key] = path
    manifest["uploads"] = backup_uploads(current.get("ME4_UPLOADS_DIR"), folder)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1))
    latest = ROOT / "backups" / "latest"
    temporary = latest.with_name("latest.partial")
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(folder.name)
    os.replace(temporary, latest)
    return folder


def healthy(started_at, wait_s=60):
    deadline = time.monotonic() + wait_s
    problem = "services did not become active"
    while time.monotonic() < deadline:
        states = systemctl("is-active", *SERVICES, check=False).stdout.split()
        if states == ["active"] * len(SERVICES):
            code = run(["curl", "-sk", "-o", "/dev/null", "-w", "%{http_code}", "--max-time", "5", HEALTH_URL],
                       check=False, capture_output=True).stdout.strip()
            journal = run(["journalctl", "--user", "-u", DASHBOARD, "-u", WORKER, "--since", started_at,
                           "--no-pager", "-q"], check=False, capture_output=True).stdout
            if "Traceback" in journal:
                return "a service logged a traceback"
            if code == "401":
                return None
            problem = f"the dashboard answered HTTP {code or 'nothing'}, expected 401"
        time.sleep(2)
    return problem


def release_units(folder):
    """The unit files this release installs: both services and the target, plus the echo canceller's unit when
    setup-echo-cancel.sh installed one (its rendered configuration stays the owner's)."""
    names = [f"{service}.service" for service in SERVICES] + [TARGET]
    if (UNITS / f"{ECHO}.service").is_file():
        names.append(f"{ECHO}.service")
    return [name for name in names if (folder / "deploy" / "pi" / name).is_file()]


def matches_current(env_text, folder):
    if not ENV.is_file() or ENV.read_text() != env_text:
        return False
    for name in release_units(folder):
        if not (UNITS / name).is_file() or (UNITS / name).read_bytes() != (folder / "deploy" / "pi" / name).read_bytes():
            return False
    for service in SERVICES:
        if [c.name for c in dropin_files(service)] != [DROP_IN] or \
                (UNITS / f"{service}.service.d" / DROP_IN).read_text() != dropin_text(service, echo_enabled(env_text)):
            return False
    return not legacy_boot_links()


def legacy_boot_links():
    """Boot links that earlier releases created for the units themselves (not the owner's opt-in, me4.target)."""
    wants = UNITS / "default.target.wants"
    return [link for name in UNIT_FILES if name != TARGET for link in [wants / name] if link.is_symlink()]


def switch(folder, env_text):
    """Install the release's configuration and units. Never enables or starts anything."""
    if legacy_boot_links():  # earlier releases enabled the services at boot; only "boot on" may do that now
        systemctl("disable", *[name for name in UNIT_FILES if name != TARGET], check=False)
        say("Removed the boot start that earlier releases enabled for the services. To start Swift at boot, opt in "
            f"with: {hint('boot on')}")
    write_private(ENV, env_text)
    for name in release_units(folder):
        shutil.copyfile(folder / "deploy" / "pi" / name, UNITS / name)
        os.chmod(UNITS / name, 0o644)
    for service in SERVICES:
        for conf in dropin_files(service):
            if conf.name != DROP_IN:
                conf.unlink()  # its copy is in the backup
        write_private(UNITS / f"{service}.service.d" / DROP_IN, dropin_text(service, echo_enabled(env_text)))
    systemctl("daemon-reload")


def install(args):
    folder, sha = release()
    python = args.python
    venv = Path(args.venv) if args.venv else venv_path(folder, python)
    plan_ = plan(folder, sha, args)
    show(plan_, folder, venv)
    missing = [stem for stem, state in plan_["secrets"].items() if state.startswith("MISSING")]
    if missing:
        raise SystemExit(f"Required credential(s) not found: {', '.join(missing)}. " + (
            f"Add them with: {hint('configure')}" if os.environ.get("ME4_CLI") else
            f"Rerun with --add-credential {' '.join(missing)} to enter them (hidden).") + " Nothing was changed.")
    if busy := live_tasks(plan_["current"]):
        raise SystemExit(f"{busy} background task(s) are not finished (queued, running, waiting for approval or "
                         "interrupted). Finish or cancel them in Tasks, then run install again. Nothing was changed.")
    if plan_["apt_missing"]:
        run(["sudo", "apt-get", "install", "-y", "--no-install-recommends", *plan_["apt_missing"]])
    if not args.venv:
        venv = ensure_venv(folder, python)
    if args.github_mcp_archive:
        install_mcp(args.github_mcp_archive)
    collect_credentials(plan_, args)
    if not args.no_wake and not any(plan_["current"].get(key) for key in WAKE_KEYS):
        plan_["settings"] = fetch_wake(ROOT / "data" / "wake") | plan_["settings"]  # --set still wins
    plan_["settings"] = with_defaults(plan_["current"], qualified(folder), plan_["settings"])
    if getattr(args, "int8_model", None):  # opt-in; rollback restores the previous settings, and the FP16 folder stays in place
        plan_["settings"]["ME4_BGE_MODEL"] = str(install_int8(args.int8_model, ROOT / "data" / "models"))
    gate_env = next_env(folder, venv, plan_)  # the data is copied only once Swift is stopped
    plan_["settings"] = {key: value for key, (_, _, value) in plan_["data_moves"].items()} | plan_["settings"]
    env_text = next_env(folder, venv, plan_)
    if matches_current(env_text, folder):
        say(f"Already installed at {sha}. Nothing changed.")
        return start_swift(args.health_wait) if args.start else 0
    candidate = CONFIG / f"pi-lan.env.{sha}"
    write_private(candidate, gate_env)
    if problem := gate(folder, venv, candidate, plan_["current"], args.run_tests):
        say(f"Not switched: {problem}. The running services were not touched.")
        return 1
    states = service_states()  # recorded in the backup: a rollback after a failed --start restarts what ran
    was_running = any(state == "active" for state in states.values())
    if was_running:
        say("Stopping the running Swift for the switch; it stays stopped unless you pass --start.")
    stop_units()
    try:
        stop_ingest_scopes(plan_["current"].get("ME4_UPLOADS_DIR"))
        backup = take_backup(sha, plan_["current"], states)
    except (OSError, ValueError, sqlite3.Error, subprocess.CalledProcessError) as error:
        active = [f"{service}.service" for service, state in states.items() if state == "active"]
        if active:
            systemctl("start", *active)
        say(f"Not switched: backup failed ({type(error).__name__}).")
        return 1
    say(f"Backed up the previous configuration and databases to {backup}")
    undo = hint("rollback") if os.environ.get("ME4_CLI") else f"python3 {Path(__file__).resolve()} rollback {backup}"
    try:
        copy_data(plan_["data_moves"])
        write_private(candidate, env_text)
        switch(folder, env_text)
    except (OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        say(f"Switch failed: {type(error).__name__}. Rolling back.")
        rollback(backup, start=was_running)
        return 1
    if not args.start:
        say(f"Swift {'' if os.environ.get('ME4_CLI') else sha + ' '}is installed and stopped. Start it with: "
            f"{hint('start')}")
        say(f"Boot start: {boot_state()}. To undo the install: {undo}")
        return 0
    if problem := start_swift(args.health_wait, stop_on_failure=False, report=False):
        say(f"Health check failed: {problem}. Rolling back.")
        rollback(backup, start=was_running)
        return 1
    say(f"Swift {sha} is running and healthy. To undo: {undo}")
    return 0


def rollback(folder, discard_tasks=True, start=False):
    folder = Path(folder).resolve()
    manifest = json.loads((folder / "manifest.json").read_text())
    if not discard_tasks and (busy := live_tasks(read_env(ENV) if ENV.is_file() else {})):
        raise SystemExit(f"{busy} background task(s) are not finished; rollback restores the task database from "
                         "before the install, which drops them. Finish or cancel them, or pass --discard-tasks. "
                         "Nothing was changed.")
    stop_units()
    if manifest.get("uploads"):
        current = read_env(ENV) if ENV.is_file() else {}
        stop_ingest_scopes(current.get("ME4_UPLOADS_DIR"))
    if manifest["env"]:
        write_private(ENV, (folder / "pi-lan.env").read_text())
    for name in UNIT_FILES:
        if name in manifest["units"]:
            shutil.copyfile(folder / name, UNITS / name)
            os.chmod(UNITS / name, 0o644)
        elif (UNITS / name).is_file() and name != f"{ECHO}.service":  # installed by the newer release
            if name == TARGET:
                systemctl("disable", TARGET, check=False)
            (UNITS / name).unlink()
    if legacy_boot_links():  # a restored older unit is never started at boot by itself
        systemctl("disable", *[name for name in UNIT_FILES if name != TARGET], check=False)
    for service in SERVICES:
        for conf in dropin_files(service):
            conf.unlink()
        for conf_name in manifest["dropins"].get(service, []):
            target = UNITS / f"{service}.service.d" / conf_name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / "dropins" / service / conf_name, target)
    for key, path in manifest["databases"].items():
        shutil.copyfile(folder / f"{key.lower()}.sqlite", path)
        for suffix in ("-wal", "-shm"):
            Path(path + suffix).unlink(missing_ok=True)
    restore_uploads(manifest.get("uploads"), folder)
    stray = manifest.get("checkpoints")
    if stray and CHECKPOINTS not in manifest["databases"] and Path(stray).is_file():
        os.replace(stray, folder / "checkpoints-set-aside.sqlite")  # written after the backup: kept, not resumed
        for suffix in ("-wal", "-shm"):
            Path(stray + suffix).unlink(missing_ok=True)
    systemctl("daemon-reload")
    active = [f"{service}.service" for service, state in manifest["active"].items() if state == "active"]
    if start and active:
        systemctl("start", *active, check=False)
    states = systemctl("is-active", *SERVICES, check=False).stdout.split()
    say(f"Restored the state from before {manifest['release']} ({folder.name}); services: {' '.join(states)}. "
        f"Boot start: {boot_state()}.")
    if not start:
        say("Swift stays stopped; start the restored release with setup.py start (or rollback --start).")
        return 0
    return 0 if all(state == "active" for state, service in zip(states, SERVICES)
                    if manifest["active"].get(service) == "active") else 1


def boot_state():
    state = systemctl("is-enabled", TARGET, check=False).stdout.strip() or "not installed"
    return "on (opted in)" if state == "enabled" else "off"


def lingering():
    return run(["loginctl", "show-user", getpass.getuser(), "--property=Linger"], check=False,
               capture_output=True).stdout.strip() == "Linger=yes"


def stop_units():
    systemctl("stop", *UNIT_FILES, check=False)


def own_processes():
    """PIDs of this user's processes in a Swift cgroup (services, echo canceller, import scopes)."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            cgroup = (entry / "cgroup").read_text()
        except OSError:
            continue
        if re.search(r"/(me4-pi-lan(-jobs)?\.service|me4-echo-cancel\.service|me4-ingest-[a-f0-9-]+\.scope)(/|$)",
                     cgroup, re.M):
            found.append(int(entry.name))
    return found


MODES = ("handsfree", "disarmed", "text")


def start_override():
    """The one-start mode file the dashboard unit reads (EnvironmentFile=-%t/me4-voice-start.env)."""
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "me4-voice-start.env"


def start_swift(wait_s=60, stop_on_failure=True, report=True, mode=None):
    """Start Swift and return once it is ready, or stop it again if it is not healthy. Returns 0 (or None when
    report is False) on success, else 1 (or the problem)."""
    if not ENV.is_file() or not (UNITS / f"{DASHBOARD}.service").is_file():
        raise SystemExit("Swift is not installed: run init and install first. Nothing was started.")
    if not lingering():
        say(f"Note: without linger Swift stops when you log out. Keep it running: sudo loginctl enable-linger "
            f"{getpass.getuser()}")
    override = start_override()
    if mode:  # this start only; the configured ME4_START_MODE (or its default) applies again afterwards
        write_private(override, f"ME4_START_MODE={mode}\n")
    else:
        override.unlink(missing_ok=True)
    refresh_dashboard_certificate()
    started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clock = time.monotonic()
    say("Starting Swift: loading models, connecting speech and MCP services, checking audio ...")
    units = [TARGET] if (UNITS / TARGET).is_file() else \
        [f"{service}.service" for service in SERVICES]  # a release from before me4.target (after a rollback)
    systemctl("start", *units, check=False)  # returns after the dashboard's warm start reports ready
    problem = healthy(started_at, wait_s)
    if problem:
        if stop_on_failure:
            stop_units()
            say(f"Start failed: {problem}. Swift was stopped again. Logs: journalctl --user -u {DASHBOARD} "
                f"-u {WORKER} --since '{started_at}'")
        return 1 if report else problem
    if report:
        say(f"Swift is ready ({time.monotonic() - clock:.1f} s). {readiness()}")
        report_dashboard_addresses()
        say(f"Stop it with: {hint('stop')}")
        return 0
    return None


def readiness():
    return systemctl("show", f"{DASHBOARD}.service", "--property=StatusText", "--value", check=False).stdout.strip()


def stop_swift():
    clock = time.monotonic()
    stop_units()
    start_override().unlink(missing_ok=True)  # a later plain start uses the configured mode again
    stop_ingest_scopes(None, every=True)
    units = systemctl("list-units", "--all", "--no-legend", "--plain", "--state=active,activating,deactivating",
                      "me4-*", check=False).stdout.split()
    left = [name for name in units if name.startswith("me4-") and "." in name]
    processes = own_processes()
    if left or processes:
        say(f"Still running after the stop: units {', '.join(left) or 'none'}; processes {processes or 'none'}.")
        return 1
    say(f"Swift is stopped ({time.monotonic() - clock:.1f} s): no Swift unit or process remains; the microphone, "
        f"speaker and GPIO are released. Data, models and indexes are kept. Boot start: {boot_state()}.")
    return 0


def temperature():
    try:
        celsius = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        return "unknown"
    throttled = run(["vcgencmd", "get_throttled"], check=False, capture_output=True).stdout.strip() \
        if shutil.which("vcgencmd") else ""
    return f"{celsius:.1f} °C" + (f", {throttled}" if throttled else "")


def status_swift():
    for name in (f"{DASHBOARD}.service", f"{WORKER}.service", f"{ECHO}.service"):
        fields = dict(line.split("=", 1) for line in systemctl(
            "show", name, "--property=ActiveState,SubState,MemoryCurrent,CPUUsageNSec,LoadState",
            check=False).stdout.splitlines() if "=" in line)
        if fields.get("LoadState") == "not-found":
            continue
        memory = fields.get("MemoryCurrent", "")
        cpu = fields.get("CPUUsageNSec", "")
        say(f"{name:<24} {fields.get('ActiveState', '?')} ({fields.get('SubState', '?')})"
            + (f", memory {int(memory) / 2**20:.0f} MiB" if memory.isdigit() else "")
            + (f", CPU time {int(cpu) / 1e9:.1f} s" if cpu.isdigit() else ""))
    if line := readiness():
        say(f"Readiness: {line}")
    say(f"Boot start: {boot_state()}. Keeps running after logout (linger): {'yes' if lingering() else 'no'}.")
    say(f"Temperature: {temperature()}")
    report_dashboard_addresses()
    return 0


def network_ipv4s():
    """Current non-loopback IPv4 addresses, read at use time so DHCP changes need no reconfiguration."""
    result = run(["hostname", "-I"], check=False, capture_output=True)
    addresses = []
    for value in result.stdout.split():
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            continue
        if address.version == 4 and not address.is_loopback and value not in addresses:
            addresses.append(value)
    return addresses


def dashboard_hostname():
    """Use the Pi's existing Avahi hostname; do not change its system hostname or network services."""
    name = platform.node().split(".")[0]
    return f"{name}.local" if name else ""


def report_dashboard_addresses():
    name = dashboard_hostname()
    addresses = network_ipv4s()
    if name:
        say(f"Dashboard URL (hostname): https://{name}:8765/")
    say(f"Current network IPv4: {', '.join(addresses) if addresses else 'none detected'}")
    if addresses:
        say(f"Dashboard URL (IP fallback): https://{addresses[0]}:8765/")


def refresh_dashboard_certificate():
    """Add current DHCP addresses to the leaf certificate while retaining its key and trusted local CA."""
    cert, key, ca, ca_key = (TLS / name for name in ("server.pem", "server.key", "ca.pem", "ca.key"))
    addresses = network_ipv4s()
    if not addresses or not all(path.is_file() for path in (cert, key, ca, ca_key)):
        return False
    try:
        current = run(["openssl", "x509", "-in", str(cert), "-noout", "-ext", "subjectAltName"],
                      check=True, capture_output=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return False
    missing = [address for address in addresses if f"IP Address:{address}" not in current]
    if not missing:
        return False
    name = dashboard_hostname()
    if name and not re.fullmatch(r"[A-Za-z0-9-]+\.local", name):
        name = ""
    try:
        with tempfile.TemporaryDirectory(prefix="swift-tls-", dir=TLS) as temporary:
            temp = Path(temporary)
            ext, csr, signed = temp / "server.ext", temp / "server.csr", temp / "server.pem"
            serial = temp / "ca.srl"
            sans = ([f"DNS:{name}"] if name else []) + [f"IP:{address}" for address in addresses]
            ext.write_text("basicConstraints = critical,CA:FALSE\nkeyUsage = critical,digitalSignature\n"
                           "extendedKeyUsage = serverAuth\nsubjectAltName = " + ",".join(sans) + "\n")
            run(["openssl", "req", "-new", "-key", str(key), "-out", str(csr), "-subj",
                 f"/CN={name or 'Swift ME4'}"], check=True, capture_output=True)
            run(["openssl", "x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key),
                 "-CAserial", str(serial), "-CAcreateserial", "-days", "90", "-extfile", str(ext),
                 "-out", str(signed)], check=True, capture_output=True)
            os.chmod(signed, 0o644)
            os.replace(signed, cert)
    except (OSError, subprocess.CalledProcessError):
        return False
    say("Dashboard TLS certificate refreshed for the current network address; the trusted CA and sign-in token "
        "were kept.")
    return True


def boot(on):
    if on:
        if not (UNITS / TARGET).is_file():
            raise SystemExit("Install this release first: me4.target is not installed. Nothing was changed.")
        systemctl("enable", TARGET)
        say("Boot start is on: Swift starts at boot" + (" without a login." if lingering() else
            f" once you log in (for boot without a login: sudo loginctl enable-linger {getpass.getuser()})."))
    else:
        systemctl("disable", *UNIT_FILES, check=False)
        say(f"Boot start is off: Swift stays stopped after boot until you run {hint('start')}.")
    return 0


def get_json(url, headers, data=None):
    """One request, 10 s, no retry. Returns (HTTP status, JSON body or None, response headers)."""
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    request = Request(url, data=data, headers={"User-Agent": "swift-me4-setup", **headers})
    try:
        with urlopen(request, timeout=10) as response:  # noqa: S310 (fixed https URLs)
            return response.status, json.loads(response.read() or b"null"), response.headers
    except HTTPError as error:
        return error.code, None, error.headers
    except (URLError, OSError, ValueError) as error:
        return None, type(error).__name__, {}


def verify_credentials(values):
    """Free, read-only provider checks of the stored keys. Prints outcomes and limits, never a key."""
    checks = []
    if key := values.get("ME4_OPENROUTER_API_KEY"):
        code, body, _ = get_json("https://openrouter.ai/api/v1/key", {"Authorization": f"Bearer {key}"})
        data = (body or {}).get("data", {}) if isinstance(body, dict) else {}
        limit = data.get("limit")
        checks.append(("openrouter", code == 200, f"accepted; used ${data.get('usage', 0):.4f}"
                       + (f" of a ${limit} limit" if limit is not None else ", no key limit") if code == 200
                       else f"refused (HTTP {code or body})"))
    if key := values.get("ME4_DEEPGRAM_API_KEY"):
        code, body, _ = get_json("https://api.deepgram.com/v1/projects", {"Authorization": f"Token {key}"})
        checks.append(("deepgram", code == 200, f"accepted; {len((body or {}).get('projects', []))} project(s)"
                       if code == 200 else f"refused (HTTP {code or body})"))
    if key := values.get("ME4_TAVILY_API_KEY"):
        code, body, _ = get_json("https://api.tavily.com/usage", {"Authorization": f"Bearer {key}"})
        usage = (body or {}).get("key", {}) if isinstance(body, dict) else {}
        checks.append(("tavily", code == 200, f"accepted; {usage.get('usage', '?')} of "
                       f"{usage.get('limit') or 'unlimited'} credits used" if code == 200
                       else f"refused (HTTP {code or body})"))
    if key := next((values[name] for name in GITHUB_TOKEN_NAMES if values.get(name)), ""):
        auth = {"Authorization": f"Bearer {key}", "Accept": "application/vnd.github+json"}
        code, body, headers = get_json("https://api.github.com/user", auth)
        if code == 200:
            repos_code, repos, _ = get_json("https://api.github.com/user/repos?per_page=100&affiliation=owner,"
                                            "collaborator", auth)
            expiry = headers.get("github-authentication-token-expiration") or "no expiry"
            checks.append(("github", True, f"accepted for {body.get('login')}; expires {expiry}; "
                           f"{len(repos) if repos_code == 200 else '?'} repositories visible. Fine-grained "
                           "permissions (for example Pages write) cannot be listed; the first write reports them"))
        else:
            checks.append(("github", False, f"refused (HTTP {code or body})"))
    for name, key in (("spotify", "ME4_SPOTIFY_REFRESH_TOKEN"), ("home assistant", "ME4_HOME_ASSISTANT_TOKEN")):
        if values.get(key):  # a Spotify refresh may rotate the token, so neither is exercised here
            checks.append((name, True, "present; checked on first use (Spotify) or at start (MCP services)"))
    for stem, (key, _, required) in SECRETS.items():
        if stem != "voice" and not values.get(key) and not (stem == "github" and any(map(values.get, GITHUB_TOKEN_NAMES))):
            checks.append((stem, not required, "not configured" + ("" if not required else " (required)")))
    for name, passed, detail in checks:
        say(f"{'OK  ' if passed else 'FAIL'}  {name:<15} {detail}")
    return 0 if all(passed for _, passed, _ in checks) else 1


def credentials():
    values = {}
    for path in sorted(CREDENTIALS.glob("*.env")) if CREDENTIALS.is_dir() else []:
        values |= read_env(path)
    if not values:
        raise SystemExit(f"No credentials in {CREDENTIALS}; install collects them (install --add-credential ...).")
    return verify_credentials(values)


def audio_device(kind, given):
    """plughw:CARD=<id>,DEV=<n> for the first USB card that arecord -l / aplay -l lists, unless given."""
    if given:
        return given
    tool = "arecord" if kind == "microphone" else "aplay"
    try:
        listing = run([tool, "-l"], check=False, capture_output=True).stdout
    except OSError:
        listing = ""
    for card, device, line in re.findall(r"^card \d+: (\w+) \[.*?\], device (\d+): (.*)$", listing, re.M):
        if "usb" in (card + line).lower():
            return f"plughw:CARD={card},DEV={device}"
    raise SystemExit(f"No USB {kind} found by {tool} -l. Connect it, or pass --{kind} plughw:CARD=...,DEV=0. "
                     "Nothing was changed.")


def lan_address(given):
    if given:
        return given
    found = run(["hostname", "-I"], check=False, capture_output=True).stdout.split()
    address = next((a for a in found if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", a) and not a.startswith("127.")), "")
    if not address:
        raise SystemExit("No LAN IPv4 address found; connect the network or pass --address. Nothing was changed.")
    return address


def fetch_assets(data, source):
    """Each model file once, from --assets-from or its pinned URL, kept only if its SHA-256 matches."""
    from urllib.request import urlopen

    for name, digest in ASSETS.items():
        target = data / name
        if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if source:
            body = (Path(source) / name).read_bytes()
        else:
            say(f"Downloading {name} ...")
            with urlopen(asset_url(name), timeout=120) as response:  # noqa: S310 (fixed https URLs)
                body = response.read()
        if hashlib.sha256(body).hexdigest() != digest:
            raise SystemExit(f"{name} does not match its pinned SHA-256; it was not kept. Rerun init to retry.")
        partial = target.with_name(f".{target.name}.partial")
        partial.write_bytes(body)
        os.replace(partial, target)
    say(f"Models verified in {data}.")


def install_int8(source, models):
    """models/bge-int8 from a built INT8 file and the FP16 folder's tokenizer files, each kept only if its SHA-256
    matches. The FP16 folder is read, never changed. Returns the new folder."""
    pins = {name.split("/", 1)[1]: digest for name, digest in ASSETS.items() if name.startswith("bge-small/")}
    pins["model_optimized.onnx"] = INT8_ONNX_SHA256
    bodies = {}
    for name, digest in pins.items():
        path = Path(source) if name == "model_optimized.onnx" else models / "bge" / name
        body = path.read_bytes() if path.is_file() else b""
        if hashlib.sha256(body).hexdigest() != digest:
            raise SystemExit(f"INT8 model: {path} is missing or does not match its pinned SHA-256. Nothing was changed.")
        bodies[name] = body
    target = models / "bge-int8"
    target.mkdir(parents=True, exist_ok=True)
    for name, body in bodies.items():
        partial = target / f".{name}.partial"
        partial.write_bytes(body)
        os.replace(partial, target / name)
    say(f"INT8 embedding model verified in {target}.")
    return target


def fetch_wake(folder, source=None):
    """The hands-free models in folder (gigaspeech/, silero_vad.onnx, hey-swift-keywords.txt): copied from
    source/wake/ or downloaded once, each kept only if its SHA-256 matches. Returns the three settings."""
    from io import BytesIO
    from urllib.request import urlopen

    def fits(name, body):
        return hashlib.sha256(body).hexdigest() == WAKE_FILES[name]

    def keep(name, body):
        if not fits(name, body):
            raise SystemExit(f"Hands-free model {name} does not match its pinned SHA-256; it was not kept.")
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f".{target.name}.partial")
        partial.write_bytes(body)
        os.replace(partial, target)

    def download(url, digest=None):
        say(f"Downloading {url.rsplit('/', 1)[1]} ...")
        with urlopen(url, timeout=300) as response:  # noqa: S310 (fixed https URLs)
            body = response.read()
        if digest and hashlib.sha256(body).hexdigest() != digest:
            raise SystemExit(f"{url.rsplit('/', 1)[1]} does not match its pinned SHA-256; nothing was kept.")
        return body

    source = source or os.environ.get("ME4_ASSETS_FROM")  # an offline copy (bge-small/, tessdata/, wake/)
    missing = [name for name in WAKE_FILES if not ((folder / name).is_file() and fits(name, (folder / name).read_bytes()))]
    if source:
        for name in missing:
            keep(name, (Path(source) / "wake" / name).read_bytes())
    else:
        if "hey-swift-keywords.txt" in missing:
            keep("hey-swift-keywords.txt", KEYWORDS.encode())
        if "silero_vad.onnx" in missing:
            keep("silero_vad.onnx", download(SILERO_URL, WAKE_FILES["silero_vad.onnx"]))
        if any(name.startswith("gigaspeech/") for name in missing):
            with tarfile.open(fileobj=BytesIO(download(*WAKE_ARCHIVE)), mode="r:bz2") as archive:
                members = {Path(m.name).name: m for m in archive.getmembers() if m.isfile()}
                for name in [n for n in missing if n.startswith("gigaspeech/")]:
                    keep(name, archive.extractfile(members[Path(name).name]).read())
    if missing:
        say(f"Hands-free models verified in {folder}.")
    return {"ME4_WAKE_ASSETS": str(folder / "gigaspeech"), "ME4_WAKE_KEYWORDS": str(folder / "hey-swift-keywords.txt"),
            "ME4_SILERO_MODEL": str(folder / "silero_vad.onnx")}


def init(args):
    """First-time preparation of a Pi that has never run Swift. Refuses when pi-lan.env exists."""
    folder, sha = release()
    if ENV.is_file():
        say(f"Already initialised: {ENV} exists. Nothing changed. Use check and install.")
        return 0
    microphone = audio_device("microphone", args.microphone)
    speaker = audio_device("speaker", args.speaker)
    hostname = args.hostname or f"{platform.node().split('.')[0]}.local"
    address = lan_address(args.address)
    if not re.fullmatch(r"[A-Za-z0-9-]+\.local", hostname):
        raise SystemExit(f"--hostname must look like NAME.local, not {hostname!r}. Nothing was changed.")
    data = ROOT / "data"
    fetch_assets(data, args.assets_from)
    wake = fetch_wake(data / "wake", args.assets_from)
    for folder_ in (DATA / "document-uploads", LOG):
        folder_.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(folder_, 0o700)
    tls = CONFIG / "tls"
    if not tls.exists():
        CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
        run(["bash", str(folder / "deploy/pi/setup-lan-tls.sh"), str(tls), hostname, address])
        say(f"Import {tls / 'ca.pem'} on each laptop or phone that opens the dashboard; compare the SHA-256 "
            "fingerprint above.")
    token = credential_file("voice")
    if not token.is_file():
        import secrets

        write_private(token, f"ME4_VOICE_TOKEN={secrets.token_urlsafe(32)}\n")
        say(f"Dashboard sign-in token created in {token} (owner-only); read it there with cat when signing in.")
    lines = []
    for line in (folder / "deploy/pi/pi-lan.env.example").read_text().splitlines():
        line = line.replace("/home/pi/me4-data", str(DATA)).replace("/home/pi/me4-log", str(LOG)).replace("/home/pi/swift-me4", str(ROOT)).replace("/home/pi/.config/me4-voice", str(CONFIG)).replace("/home/pi/", f"{HOME}/")
        if line.startswith("ME4_MICROPHONE="):
            line = f"ME4_MICROPHONE={microphone}"
        elif line.startswith("ME4_SPEAKER="):
            line = f"ME4_SPEAKER={speaker}"
        elif line.startswith("ME4_TLS_CERT="):
            line = f"ME4_TLS_CERT={tls / 'server.pem'}"
        elif line.startswith("ME4_TLS_KEY="):
            line = f"ME4_TLS_KEY={tls / 'server.key'}"
        elif (key := line.removeprefix("# ").partition("=")[0]) in wake:
            line = f"{key}={wake[key]}"  # hands-free is on by default; ME4_START_MODE=text turns Pi audio off
        lines.append(line)
    write_private(ENV, "\n".join(lines) + "\n")
    say(f"Wrote {ENV}: microphone {microphone}, speaker {speaker}, dashboard https://{hostname}:8765/ "
        f"(or https://{address}:8765/).")
    linger = run(["loginctl", "show-user", getpass.getuser(), "--property=Linger"], check=False,
                 capture_output=True).stdout.strip()
    if linger != "Linger=yes":
        say("So that a started Swift keeps running after you log out (it still never starts at boot by itself), "
            f"run once: sudo loginctl enable-linger {getpass.getuser()}")
    if not os.environ.get("ME4_CLI"):
        say(f"Next: {hint('install --add-credential deepgram openrouter [tavily github]')}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "install"):
        command = sub.add_parser(name)
        command.add_argument("--python", default="/usr/bin/python3.13", help="interpreter for the environment")
        command.add_argument("--venv", help="use this already-built environment instead of building one")
        command.add_argument("--add-credential", nargs="*", choices=list(SECRETS), default=[],
                             help="ask (hidden) for these credentials when no existing one is found")
        command.add_argument("--github-mcp-archive", help="github-mcp-server_Linux_arm64.tar.gz (v2.1.0) to install")
        command.add_argument("--no-apt", action="store_true", help="do not check or install system packages")
        command.add_argument("--no-wake", action="store_true",
                             help="do not add the hands-free models to a configuration that has none")
        command.add_argument("--health-wait", type=int, default=60, help="seconds to wait for healthy services")
        command.add_argument("--run-tests", action="store_true",
                             help="developers: also run the regression tests (qualification-tests.txt) on this device")
        command.add_argument("--int8-model", metavar="FILE",
                             help="install only: use this INT8 BGE file (deploy/pi/build_int8_bge.py) for new indexes")
        command.add_argument("--set", action="append", metavar="KEY=VALUE",
                             help="a non-secret ME4_ setting for this release (repeatable), e.g. hands-free assets")
        command.add_argument("--start", action="store_true",
                             help="install only: start Swift afterwards (rolls back automatically if unhealthy)")
    first = sub.add_parser("init", help="first-time setup of a Pi that has never run Swift")
    first.add_argument("--microphone", help="ALSA capture device (default: the first USB card arecord -l lists)")
    first.add_argument("--speaker", help="ALSA playback device (default: the first USB card aplay -l lists)")
    first.add_argument("--hostname", help="the Pi's NAME.local for the certificate (default: this host's name)")
    first.add_argument("--address", help="the Pi's LAN IPv4 for the certificate (default: from hostname -I)")
    first.add_argument("--assets-from", help="a folder with bge-small/, tessdata/ and wake/ to copy instead of "
                                             "downloading")
    undo = sub.add_parser("rollback")
    undo.add_argument("backup", nargs="?", default=str(ROOT / "backups" / "latest"))
    undo.add_argument("--discard-tasks", action="store_true", help="roll back even if background tasks are unfinished")
    undo.add_argument("--start", action="store_true", help="start the restored release if it was running before")
    for name, text in (("start", "start Swift; returns when it is ready"), ("restart", "stop, then start")):
        starting = sub.add_parser(name, help=text)
        starting.add_argument("--wait", type=int, default=60, help="seconds to wait for health")
        starting.add_argument("--mode", choices=MODES, help="this start only: handsfree (listen for the wake phrase, "
                              "no browser needed), disarmed (a dashboard arms it) or text (no Pi audio). Default: "
                              "ME4_START_MODE, else handsfree when the hands-free assets are configured")
    sub.add_parser("stop", help="stop Swift and release every process and device")
    sub.add_parser("status", help="state, readiness, memory, CPU, boot setting and temperature")
    sub.add_parser("credentials", help="free read-only checks that the stored provider keys are accepted")
    boot_command = sub.add_parser("boot", help="opt in to or out of starting Swift at boot (default off)")
    boot_command.add_argument("setting", choices=["on", "off"])
    args = parser.parse_args(argv)
    lifecycle = {"start": lambda: start_swift(args.wait, mode=args.mode), "stop": stop_swift, "status": status_swift,
                 "restart": lambda: stop_swift() or start_swift(args.wait, mode=args.mode), "credentials": credentials,
                 "boot": lambda: boot(args.setting == "on")}
    if args.command in lifecycle:
        if os.geteuid() == 0:
            raise SystemExit("Run as the service user, not root.")
        return lifecycle[args.command]()
    if args.command not in {"rollback", "init"} and not args.venv and not Path(args.python).is_file():
        raise SystemExit(f"Python interpreter {args.python} not found; install it or pass --python.")
    if os.geteuid() == 0:
        raise SystemExit("Run as the service user, not root (sudo is used only for missing system packages).")
    if args.command == "rollback":
        return rollback(args.backup, args.discard_tasks, args.start)
    if args.command == "init":
        return init(args)
    if args.command == "install":
        return install(args)
    folder, sha = release()
    show(plan(folder, sha, args), folder, Path(args.venv) if args.venv else venv_path(folder, args.python))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
