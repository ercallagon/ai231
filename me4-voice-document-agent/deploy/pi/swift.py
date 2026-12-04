#!/usr/bin/python3
"""swift: set up, run and update Swift (ME4) on a Raspberry Pi, all inside ~/ai231/me4-voice-document-agent.

    swift start        load and connect everything, then listen for "Hey Swift"; returns when ready
    swift stop         stop Swift and release every process, the microphone and the speaker
    swift status       running or stopped, readiness, memory, CPU, boot setting, temperature
    swift restart      stop, then start
    swift configure    add or change keys (hidden input), Spotify, Home Assistant, audio devices, start mode, boot
    swift update       install the latest published release; keeps configuration, data and unchanged packages
    swift rollback     go back to the version before the last update
    swift doctor       read-only health check of the installation, keys, audio and system
    swift --version

First installation (Raspberry Pi OS or Debian 13, 64-bit, as your normal user), once:

    mkdir -p ~/ai231/me4-voice-document-agent && cd ~/ai231/me4-voice-document-agent
    curl -fsSL -o swift https://raw.githubusercontent.com/ercallagon/ai231/main/me4-voice-document-agent/deploy/pi/swift.py
    chmod +x swift && ./swift setup

This file is a thin front end over the installed release's setup.py (installer and lifecycle). Releases and
environments live in var/runtime, settings and credentials in var/config, data in var/data and var/log. The
command is linked as ~/.local/bin/swift (swift-me4 if another program is called swift). Setup never starts Swift
or enables it at boot; only the systemd unit files sit outside the folder, where systemd needs them.
"""

import argparse
import getpass
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

VERSION = "1.3.22"
REPOSITORY = "https://github.com/ercallagon/ai231.git"
PROJECT = "me4-voice-document-agent"
RELEASE_FILE = f"{PROJECT}/deploy/pi/release.json"  # on main: the approved release and its bundle checksums
HOME = Path.home()
APP = HOME / "ai231" / PROJECT  # the one folder Swift uses
ROOT = APP / "var" / "runtime"
CONFIG = APP / "var" / "config"
UNITS = HOME / ".config" / "systemd" / "user"
LEGACY = ((HOME / "swift-me4", ROOT), (HOME / ".config" / "me4-voice", CONFIG))  # before 1.1
ENV = CONFIG / "pi-lan.env"
CREDENTIALS = CONFIG / "credentials"
CLI = APP / "swift"
LOCAL_BIN = HOME / ".local" / "bin"
PYTHON = "/usr/bin/python3.13"
PREREQUISITES = ("git", "openssl", "python3-venv")
# uv builds the full bundle on a Pi that has no Swift environment yet (first installation only).
UV = ("0.13.7", "https://github.com/astral-sh/uv/releases/download/0.13.7/uv-aarch64-unknown-linux-gnu.tar.gz",
      "71279f8d3c67241e807b9d8db872d1bf541579fb9f08b7d1eb1682196d1e57dc")
KEYS = (("openrouter", "OpenRouter key (answers; required)", True),
        ("deepgram", "Deepgram key (speech; required for voice)", True),
        ("tavily", "Tavily key (web research; optional)", False),
        ("github", "GitHub fine-grained token (repositories; optional)", False))


def say(text=""):
    print(text, flush=True)


def run(command, **kwargs):
    return subprocess.run(command, **({"text": True, "check": True} | kwargs))


def git(*args, capture=False):
    return run(["git", "-C", str(ROOT / "src"), *args], capture_output=capture).stdout


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_env(path):
    values = {}
    for line in Path(path).read_text().splitlines() if Path(path).is_file() else []:
        key, sep, value = line.strip().removeprefix("export ").partition("=")
        if sep and key and not key.startswith("#"):
            values[key.strip()] = value.strip().strip("\"'")
    return values


def qualified_profile(folder):
    """The installed release's qualified intelligence settings (deploy/pi/qualification.env)."""
    return read_env(Path(folder) / "deploy/pi/qualification.env")


def installed():
    """The release the services run (from pi-lan.env), or None before the first setup."""
    source = read_env(ENV).get("PYTHONPATH", "")
    folder = Path(source).parent if source.endswith("/src") else None
    return folder if folder and (folder / "RELEASE").is_file() and \
        folder.resolve().parent == (ROOT / "releases").resolve() else None


def version_of(folder):
    text = (folder / "deploy" / "pi" / "swift.py").read_text() if (folder / "deploy" / "pi" / "swift.py").is_file() else ""
    found = re.search(r'^VERSION = "([^"]+)"', text, re.M)
    return found[1] if found else f"pre-{VERSION} build {folder.name}"


def module(folder):
    """The release's setup.py as a module: its settings, credential names and helpers, reused as they are."""
    spec = importlib.util.spec_from_file_location("me4_setup", folder / "deploy" / "pi" / "setup.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def setup_py(folder, *args):
    """Run the release's installer or lifecycle command; its hints then name swift commands."""
    return subprocess.run([sys.executable, "-I", str(folder / "deploy" / "pi" / "setup.py"), *args],
                          env=os.environ | {"ME4_CLI": "1"}).returncode


def require_installed():
    folder = installed()
    if folder is None:
        raise SystemExit(f"Swift is not set up on this computer yet. Run: cd {APP} && ./swift setup")
    return folder


def running():
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", "me4-pi-lan.service"]).returncode == 0


# ---------- approved release: fetch, build, verify ----------

def approved(repository):
    """The approved release named on main, read from a sparse checkout of the repository in var/runtime/src."""
    source = ROOT / "src"
    if not (source / ".git").is_dir():
        ROOT.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", "-q", "--filter=blob:none", "--no-checkout", repository, str(source)])
        git("sparse-checkout", "set", "--no-cone", f"/{PROJECT}/")
    git("fetch", "-q", "--filter=blob:none", repository, "main")
    meta = json.loads(git("show", f"FETCH_HEAD:{RELEASE_FILE}", capture=True))
    checks = {"version": r"\d+\.\d+\.\d+", "tag": r"[A-Za-z0-9._-]+", "commit": r"[0-9a-f]{40}",
              "code_only_on": r"[0-9a-f]{12}", "code_sha256": r"[0-9a-f]{64}", "full_sha256": r"[0-9a-f]{64}"}
    if not all(re.fullmatch(pattern, str(meta.get(key, ""))) for key, pattern in checks.items()):
        raise SystemExit("The release description on GitHub is incomplete; nothing was changed.")
    return meta | {"repository": repository}


def sums_ok(folder):
    sums = folder / "SHA256SUMS"
    if not sums.is_file():
        return False
    for line in sums.read_text().splitlines():
        digest, _, name = line.partition("  ")
        if not (folder / name).is_file() or sha256(folder / name) != digest:
            return False
    return True


def environment_ready(project):
    """True when the Python environment this release needs is already built (then no wheels are fetched)."""
    return (module(project).venv_path(project, PYTHON) / ".complete").is_file()


def ensure_uv():
    version, url, digest = UV
    binary = ROOT / "tools" / f"uv-{version}" / "uv"
    if binary.is_file():
        return binary
    from urllib.request import urlopen

    say(f"Downloading uv {version} (builds the Python environment on this Pi; first installation only) ...")
    with urlopen(url, timeout=300) as response:  # noqa: S310 (fixed https URL)
        body = response.read()
    if hashlib.sha256(body).hexdigest() != digest:
        raise SystemExit("uv did not match its pinned SHA-256; nothing was installed.")
    binary.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=binary.parent) as tmp:
        archive = Path(tmp) / "uv.tar.gz"
        archive.write_bytes(body)
        with tarfile.open(archive) as bundle:
            member = next(m for m in bundle.getmembers() if m.name.endswith("/uv") and m.isfile())
            partial = Path(tmp) / "uv"
            partial.write_bytes(bundle.extractfile(member).read())
        partial.chmod(0o755)
        os.replace(partial, binary)
    return binary


def stage(meta, force_full=False):
    """Build the approved release from its tag, check the bundle against the published SHA-256 and every file
    against SHA256SUMS, and only then place it in var/runtime/releases. A mismatch changes nothing."""
    rev = meta["commit"][:12]
    target = ROOT / "releases" / rev
    if target.exists():
        if sums_ok(target):
            return target
        raise SystemExit(f"A damaged copy of version {meta['version']} is in {target}; remove it and rerun.")
    git("fetch", "-q", "--filter=blob:none", meta["repository"], "tag", meta["tag"])
    git("-c", "advice.detachedHead=false", "checkout", "-q", "--detach", meta["tag"])
    if git("rev-parse", "HEAD", capture=True).strip() != meta["commit"]:
        raise SystemExit("The release tag does not point at the approved commit; nothing was changed.")
    project = ROOT / "src" / PROJECT
    full = force_full or not environment_ready(project)
    ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT, prefix="staging.") as tmp:
        tmp = Path(tmp)
        command = [sys.executable, "-I", str(project / "deploy" / "pi" / "build_release.py"), "bundle", "HEAD", str(tmp)]
        env = dict(os.environ)
        if full:
            say("Preparing every pinned Python package for this Pi (about 250 MB; several minutes) ...")
            env |= {"UV": str(ensure_uv()), "UV_NO_CONFIG": "1", "UV_CACHE_DIR": str(tmp / "uv-cache"),
                    "UV_PYTHON_DOWNLOADS": "never", "UV_PYTHON_PREFERENCE": "only-system"}
        else:
            command += ["--code-only", meta["code_only_on"]]
        say(f"Preparing Swift {meta['version']} ...")
        built = subprocess.run(command, cwd=project, env=env, capture_output=True, text=True,
                               preexec_fn=lambda: os.umask(0o022))
        if built.returncode:
            raise SystemExit("Preparing the release failed; nothing was installed:\n"
                             + "\n".join((built.stderr or built.stdout).strip().splitlines()[-8:]))
        bundle = tmp / f"swift-me4-{rev}-aarch64.tar.gz"
        if sha256(bundle) != meta["full_sha256" if full else "code_sha256"]:
            raise SystemExit("Integrity check failed: the build does not match the published checksum. "
                             "Nothing was installed.")
        unpacked = tmp / "unpacked"
        unpacked.mkdir()
        with tarfile.open(bundle) as archive:
            archive.extractall(unpacked, filter="data")
        if not sums_ok(unpacked / rev):
            raise SystemExit("Integrity check failed: a file does not match SHA256SUMS. Nothing was installed.")
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(unpacked / rev, target)
    say(f"Swift {meta['version']} downloaded and verified.")
    return target


# ---------- one folder ----------

def install_cli(folder):
    """APP/swift becomes the installed release's own front end, linked from ~/.local/bin as swift when no other
    program has that name, else as swift-me4. Returns the name to type."""
    APP.mkdir(parents=True, exist_ok=True)
    partial = APP / ".swift.partial"
    shutil.copyfile(folder / "deploy" / "pi" / "swift.py", partial)
    partial.chmod(0o755)
    os.replace(partial, CLI)
    (APP / "swift.py").unlink(missing_ok=True)  # 1.1's front end; ./swift replaces it
    LOCAL_BIN.mkdir(parents=True, exist_ok=True)
    other = foreign_swift()
    names = ["swift-me4"] if other else ["swift", "swift-me4"]
    for name in names:
        link = LOCAL_BIN / name
        if link.exists() and not link.is_symlink():
            say(f"{link} exists and is not Swift's; it was left alone.")
            continue
        link.unlink(missing_ok=True)
        link.symlink_to(CLI)
    if other:
        say(f"Another program is already called swift ({other}); it was left alone. Swift's command is swift-me4.")
    if str(LOCAL_BIN) not in os.environ.get("PATH", "").split(os.pathsep):
        say(f"Open a new terminal (or log in again) so that {LOCAL_BIN} is on your PATH; until then use ./swift here.")
    return command_name()


def foreign_swift():
    """Another program called swift on PATH or in ~/.local/bin (for example the Swift language), or None."""
    for directory in [*os.environ.get("PATH", "").split(os.pathsep), str(LOCAL_BIN)]:
        candidate = Path(directory or ".") / "swift"
        if (candidate.is_file() or candidate.is_symlink()) and candidate.resolve() != CLI.resolve():
            if candidate.is_symlink() and "swift-me4/bin/swift" in os.readlink(candidate):
                continue  # Swift's own link from before 1.1
            return candidate
    return None


def command_name():
    for name in ("swift", "swift-me4"):
        link = LOCAL_BIN / name
        if link.is_symlink() and link.resolve() == CLI.resolve():
            return name
    return "./swift"


def migrate():
    """Releases before 1.1 kept Swift in ~/swift-me4 and ~/.config/me4-voice. Move both into APP once (Swift
    stopped), rewrite the paths in the settings, backups and unit files, and remove the old command links."""
    pending = [(old, new) for old, new in LEGACY if old.exists() or old.is_symlink()]
    links = [HOME / ".local" / "bin" / name for name in ("swift", "swift-me4")]
    links = [link for link in links if link.is_symlink() and "swift-me4/bin/swift" in os.readlink(link)]
    if not pending and not links:
        return
    if running():
        raise SystemExit("Swift is running: stop it first (swift stop), then run this again.")
    for old, new in pending:
        if old.is_symlink():
            if old.resolve() != new.resolve():
                raise SystemExit(f"{old} links to {old.resolve()}, not {new}; nothing was moved.")
            old.unlink()
        elif new.exists():
            raise SystemExit(f"Both {old} and {new} exist; keep one and run setup again. Nothing was moved.")
        else:
            new.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.move(str(old), str(new))
    rewrite = [*CONFIG.glob("pi-lan.env*"), *(ROOT / "backups").glob("*/pi-lan.env"), *(ROOT / "backups").glob("*/*.service"),
               *(ROOT / "backups").glob("*/dropins/*/*.conf"), *UNITS.glob("me4*.service"), *UNITS.glob("me4*.service.d/*.conf")]
    pairs = [(str(old), str(new)) for old, new in LEGACY] + [("%h/.config/me4-voice", f"%h/{CONFIG.relative_to(HOME)}")]
    for path in rewrite:
        text = path.read_text()
        new_text = text
        for old, new in pairs:
            new_text = new_text.replace(old, new)
        if new_text != text:
            mode = path.stat().st_mode & 0o777
            partial = path.with_name(path.name + ".partial")
            partial.write_text(new_text)
            partial.chmod(mode)
            os.replace(partial, path)
    for link in links:
        link.unlink()
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    say(f"Moved Swift's files into {APP}/var (from ~/swift-me4 and ~/.config/me4-voice).")


def prune():
    """Keep the installed release, the one the rollback backup restores, and their environments; remove the rest."""
    keep, environments = set(), set()
    latest = ROOT / "backups" / "latest"
    for env_file in (ENV, latest / "pi-lan.env"):
        values = read_env(env_file)
        if values.get("PYTHONPATH", "").endswith("/src"):
            keep.add(Path(values["PYTHONPATH"]).parent.name)
        if values.get("ME4_PYTHON"):
            environments.add(Path(values["ME4_PYTHON"]).parents[1].name)
    if not keep:
        return
    for folder, wanted in ((ROOT / "releases", keep), (ROOT / "venvs", environments)):
        for entry in folder.iterdir() if folder.is_dir() and wanted else []:
            if entry.is_dir() and entry.name not in wanted:
                shutil.rmtree(entry)
    current_backup = latest.resolve() if latest.is_symlink() else None
    for entry in (ROOT / "backups").iterdir() if (ROOT / "backups").is_dir() else []:
        if entry.is_dir() and not entry.is_symlink() and entry.resolve() != current_backup:
            shutil.rmtree(entry)


# ---------- commands ----------

def preflight():
    if os.geteuid() == 0:
        raise SystemExit("Run swift as your normal user, not with sudo.")
    if not Path(PYTHON).is_file():
        raise SystemExit("Swift needs Python 3.13 (Raspberry Pi OS or Debian 13, 64-bit). Nothing was changed.")
    missing = [p for p in PREREQUISITES if "install ok installed" not in subprocess.run(
        ["dpkg-query", "-W", "-f=${Status}", p], capture_output=True, text=True).stdout]
    if missing:
        say(f"Installing {', '.join(missing)} (your password may be asked) ...")
        run(["sudo", "apt-get", "install", "-y", *missing])


def setup(args, update=False):
    preflight()
    current = installed()
    if update and current is None:
        raise SystemExit(f"Swift is not set up yet. Run: cd {APP} && ./swift setup")
    migrate()
    current = installed()
    if not update and current and not args.download_only:
        name = install_cli(current)
        say(f"Swift is already set up in {APP}. Update it with: {name} update. Keys and integrations: "
            f"{name} configure.")
        return 0
    meta = approved(args.repository)
    if update and current and current.name == meta["commit"][:12] and not args.download_only:
        install_cli(current)
        say(f"Swift is up to date (version {meta['version']}).")
        return 0
    folder = stage(meta, args.full)
    if args.download_only:
        say(f"Downloaded and verified; nothing installed. Install it with: {'swift update' if current else './swift setup'}")
        return 0
    if not ENV.is_file():
        say("Setting up this Pi: microphone and speaker, models, dashboard certificate and sign-in token ...")
        if code := setup_py(folder, "init", *([f"--microphone={args.microphone}"] if args.microphone else []),
                            *([f"--speaker={args.speaker}"] if args.speaker else [])):
            return code
    missing = [] if update else [stem for stem, _, _ in KEYS if not (CREDENTIALS / f"{stem}.env").is_file()]
    if missing:
        say("Enter your keys when asked (typing is hidden; press Enter to skip an optional one):")
        for stem, label, _ in KEYS:
            if stem in missing:
                say(f"  {label}")
    was_running = running()
    if code := setup_py(folder, "install", *(["--add-credential", *missing] if missing else []),
                        *(["--start"] if was_running else [])):
        return code
    name = install_cli(folder)
    prune()
    if not update and sys.stdin.isatty():
        integrations(folder, offer=True)
    if not module(folder).lingering():
        say(f"So that Swift keeps running after you log out, run once: sudo loginctl enable-linger {getpass.getuser()}")
    if read_env(CREDENTIALS / "voice.env").get("ME4_VOICE_TOKEN"):
        # Shown once, at first setup on an interactive terminal; an update never prints it. 2026-12-02: the 1.3.12
        # update printed it into a captured remote log, so it was rotated.
        if not update and sys.stdout.isatty():
            show_token()
        else:
            say(f"Dashboard sign-in token unchanged. To see it on this Pi's own terminal: {name} token")
    say(f"Swift {meta['version']} is {'running' if was_running else 'installed and stopped'} in {APP}."
        + ("" if was_running else f" Start it with: {name} start"))
    return 0


def configure(args):
    folder = require_installed()
    tools = module(folder)
    changed = []
    asked = any((args.microphone, args.speaker, args.start_mode, args.boot, args.spotify, args.home_assistant, getattr(args, "devices", None)))
    if args.keys or not asked:
        say("Keys are stored in owner-only files and never shown. Press Enter to keep a key"
            " (or type - to remove an optional one).")
        for stem, label, required in KEYS:
            path = CREDENTIALS / f"{stem}.env"
            value = getpass.getpass(f"{label} [{'set' if path.is_file() else 'not set'}]: ").strip()
            if value == "-" and not required and path.is_file():
                path.unlink()
                changed.append(stem)
            elif value and value != "-":
                CREDENTIALS.mkdir(parents=True, exist_ok=True, mode=0o700)
                tools.write_private(path, f"{tools.SECRETS[stem][0]}={value}\n")
                changed.append(stem)
    settings = {}
    if args.microphone:
        settings["ME4_MICROPHONE"] = tools.audio_device("microphone", None if args.microphone == "auto" else args.microphone)
    if args.speaker:
        settings["ME4_SPEAKER"] = tools.audio_device("speaker", None if args.speaker == "auto" else args.speaker)
    if args.start_mode:
        settings["ME4_START_MODE"] = args.start_mode
    if getattr(args, "devices", None):
        settings["ME4_DEVICE_BACKEND"] = args.devices
        if args.devices == "pi":
            say("RGB LED uses BCM 17/27/22 and TM1637 uses BCM 23/24. The user needs GPIO access.")
            say("If needed run: sudo usermod -aG gpio $USER, then log out and in.")
    if settings:
        lines, seen = [], set()
        for line in ENV.read_text().splitlines():
            key = line.partition("=")[0].strip()
            if key in settings:
                line, _ = f"{key}={settings[key]}", seen.add(key)
            lines.append(line)
        lines += [f"{key}={value}" for key, value in settings.items() if key not in seen]
        tools.write_private(ENV, "\n".join(lines) + "\n")
        for key, value in settings.items():
            say(f"{key} = {value}")
    if args.spotify or args.home_assistant or not asked:
        changed += integrations(folder, offer=not asked, spotify=args.spotify, home=args.home_assistant)
    if args.boot and setup_py(folder, "boot", args.boot):
        return 1
    if changed and setup_py(folder, "credentials"):
        say("A key was not accepted; run swift configure again to correct it.")
    if (changed or settings) and running():
        say("Swift is running: restart it to use the new settings (swift restart).")
    return 0


def yes(question):
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


def integrations(folder, offer=False, spotify=False, home=False):
    """Optional Spotify and Home Assistant, set up interactively: no file to edit. Returns what changed."""
    other = CREDENTIALS / "other.env"
    stored = read_env(other)
    changed = []
    has_spotify = bool(stored.get("ME4_SPOTIFY_REFRESH_TOKEN"))
    if spotify or (offer and yes(f"Spotify (music control; optional, {'connected' if has_spotify else 'not set up'}). "
                                 "Set it up now?")):
        say("Spotify: create an app at https://developer.spotify.com/dashboard, add the redirect URI shown below, "
            "then paste its client ID and secret. After you approve in the browser, its page will not load: copy "
            "that page's full address and paste it here.")
        values = read_env(ENV)
        code = subprocess.run([values.get("ME4_PYTHON", sys.executable), "-m", "me4_voice.spotify_auth",
                               "--credentials", str(other)],
                              env=os.environ | {"PYTHONPATH": str(folder / "src")}).returncode
        if code == 0:
            changed.append("spotify")
    services = APP / "var" / "config" / "mcp-services.json"
    has_home = services.is_file() and '"home"' in services.read_text()
    if home or (offer and yes(f"Home Assistant (smart home; optional, {'connected' if has_home else 'not set up'}). "
                              "Set it up now?")):
        say("Home Assistant: enable its MCP Server integration (Settings > Devices & services > Add > Model Context "
            "Protocol Server) and create a long-lived access token (your profile > Security).")
        base = input("Home Assistant address [http://homeassistant.local:8123]: ").strip() or \
            "http://homeassistant.local:8123"
        token = getpass.getpass("Long-lived access token (hidden): ").strip()
        if not re.match(r"^https?://[^\s/]+", base) or not token:
            say("Home Assistant was not set up: an http(s) address and a token are needed.")
        else:
            tools = module(folder)
            config = json.loads((folder / "deploy/pi/mcp-services.example.json").read_text())
            entry = config["services"][0] | {"url": base.rstrip("/") + "/api/mcp"}
            current = json.loads(services.read_text()) if services.is_file() else {"services": []}
            current["services"] = [s for s in current.get("services", []) if s.get("name") != "home"] + [entry]
            tools.write_private(services, json.dumps(current, indent=1) + "\n")
            stored = read_env(other) | {"ME4_HOME_ASSISTANT_TOKEN": token}
            CREDENTIALS.mkdir(parents=True, exist_ok=True, mode=0o700)
            tools.write_private(other, "".join(f"{key}={value}\n" for key, value in stored.items()))
            say(f"Home Assistant set up: {entry['url']} (token stored owner-only).")
            changed.append("home_assistant")
    return changed


def doctor(args):
    folder = installed()
    problems = []

    def check(ok, good, bad, warn=False):
        say(f"{'OK  ' if ok else 'WARN' if warn else 'FAIL'}  {good if ok else bad}")
        if not ok and not warn:
            problems.append(bad)

    if folder is None:
        say(f"FAIL  Swift is not set up. Run: cd {APP} && ./swift setup")
        return 1
    say(f"Swift {version_of(folder)} (build {folder.name})")
    check(sums_ok(folder), "installed files match their checksums", "installed files do not match their checksums")
    if not args.offline:
        try:
            meta = approved(args.repository)
            check(meta["commit"][:12] == folder.name, "this is the latest approved version",
                  f"version {meta['version']} is available: swift update", warn=True)
        except (subprocess.CalledProcessError, OSError, ValueError):
            check(False, "", "could not reach GitHub to check for updates", warn=True)
    values = read_env(ENV)
    python = Path(values.get("ME4_PYTHON", ""))
    check((python.parents[1] / ".complete").is_file() if python.parts else False, "Python environment complete",
          "Python environment incomplete: swift update rebuilds it")
    for key, label in (("ME4_BGE_MODEL", "retrieval model"), ("ME4_TESSDATA", "OCR model")):
        check(Path(values.get(key, "/nonexistent")).exists(), f"{label} present", f"{label} missing ({key})")
    for key, want in qualified_profile(folder).items():
        have = values.get(key)
        check(have == want, f"{key}={want} (qualified)",
              f"{key} is missing: not the qualified configuration (run the release's setup.py install to restore it)"
              if have is None else f"{key}={have} overrides the qualified {want}", warn=have is not None)
    tools = module(folder)
    wake = Path(values.get("ME4_WAKE_ASSETS", "/nonexistent")).parent
    wake_ok = all((wake / name).is_file() and sha256(wake / name) == digest
                  for name, digest in getattr(tools, "WAKE_FILES", {}).items())
    check(wake_ok, "hands-free models verified", "hands-free models missing or changed (swift update restores them)",
          warn=values.get("ME4_START_MODE") == "text")
    for key, label in (("ME4_MICROPHONE", "microphone"), ("ME4_SPEAKER", "speaker")):
        device = values.get(key, "")
        card = re.search(r"CARD=([^,]+)", device)
        if device.startswith("pipewire:"):
            say(f"OK    {label}: PipeWire node, checked when Swift starts")
        else:
            check(bool(card) and Path(f"/proc/asound/{card[1]}").exists(), f"{label} connected ({device})",
                  f"{label} not found ({device or 'not configured'}): connect it or run swift configure --{label} auto")
    links = tools.legacy_boot_links() if hasattr(tools, "legacy_boot_links") else []
    check(not links, f"no automatic start (boot start: {tools.boot_state()})",
          f"an old automatic start is registered: {', '.join(map(str, links))}; swift update removes it")
    old = [str(old) for old, _ in LEGACY if old.exists() or old.is_symlink()]
    check(not old, f"everything is inside {APP}", f"old locations remain ({', '.join(old)}): swift update moves them")
    other = foreign_swift()
    check(other is None, f"the command is {command_name()}", f"another program is called swift ({other}); Swift's "
          "command is swift-me4", warn=True)
    data = [key for key, value in values.items() if key in ("ME4_DB", "ME4_JOBS_DB", "ME4_UPLOADS_DIR", "ME4_VOICE_LOG")
            and "/scratch/" in value]
    check(not data, "data kept in var/data and var/log", f"{', '.join(data)} still under scratch/: swift update "
          "copies them into var/data", warn=True)
    free = shutil.disk_usage(APP).free / 2**30
    check(free >= 2, f"{free:.1f} GiB free", f"only {free:.1f} GiB free", warn=True)
    say("Keys (free read-only checks with each provider):")
    if setup_py(folder, "credentials"):
        problems.append("keys")
    say("Status:")
    setup_py(folder, "status")
    say("All checks passed." if not problems else f"{len(problems)} problem(s) found.")
    return 1 if problems else 0


def show_token():
    """The dashboard sign-in token, printed only to an interactive terminal (never into a pipe, file or log)."""
    token = read_env(CREDENTIALS / "voice.env").get("ME4_VOICE_TOKEN")
    if not token:
        say("No dashboard token is set up yet; run swift setup.")
        return 1
    if not sys.stdout.isatty():
        say("Not shown: swift token prints the dashboard token only to an interactive terminal.")
        return 1
    say(f"Dashboard sign-in token (a browser remembers it for 30 days): {token}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="swift", description=__doc__.splitlines()[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     epilog="\n".join(__doc__.splitlines()[2:12]))
    parser.add_argument("--version", action="store_true", help="show the installed version")
    sub = parser.add_subparsers(dest="command")
    for name, text in (("setup", "first-time setup (or repair) of Swift on this Pi"),
                       ("update", "install the latest approved release")):
        command = sub.add_parser(name, help=text)
        command.add_argument("--repository", default=REPOSITORY, help=argparse.SUPPRESS)
        command.add_argument("--download-only", action="store_true", help="download and verify, install nothing")
        command.add_argument("--full", action="store_true", help=argparse.SUPPRESS)  # rebuild every package
        command.add_argument("--microphone", help="setup: capture device (default: the first USB microphone)")
        command.add_argument("--speaker", help="setup: playback device (default: the first USB speaker)")
    for name, text in (("start", "start Swift; returns when it is ready"), ("restart", "stop, then start")):
        command = sub.add_parser(name, help=text)
        command.add_argument("--mode", choices=("handsfree", "disarmed", "text"),
                             help="this start only: handsfree (default), disarmed (arm from the dashboard) or text")
    sub.add_parser("stop", help="stop Swift and release everything it uses")
    sub.add_parser("status", help="running state, readiness and resources")
    sub.add_parser("rollback", help="return to the version before the last update")
    sub.add_parser("token", help="show the dashboard sign-in token (interactive terminal only)")
    settings = sub.add_parser("configure", help="change keys or settings")
    settings.add_argument("--keys", action="store_true", help="change keys (the default with no other option)")
    settings.add_argument("--microphone", metavar="DEVICE|auto", help="capture device, or auto to detect USB")
    settings.add_argument("--speaker", metavar="DEVICE|auto", help="playback device, or auto to detect USB")
    settings.add_argument("--start-mode", choices=("handsfree", "disarmed", "text"), help="what start does with audio")
    settings.add_argument("--boot", choices=("on", "off"), help="start Swift at boot (default off)")
    settings.add_argument("--devices", choices=("pi", "simulated"), help="physical GPIO devices or simulation")
    settings.add_argument("--spotify", action="store_true", help="connect Spotify (one-time sign-in)")
    settings.add_argument("--home-assistant", action="store_true", help="connect Home Assistant (address and token)")
    health = sub.add_parser("doctor", help="read-only health check")
    health.add_argument("--offline", action="store_true", help="do not check GitHub for a newer version")
    health.add_argument("--repository", default=REPOSITORY, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.version:
        folder = installed()
        say(f"swift {version_of(folder) if folder else VERSION + ' (not set up)'}")
        return 0
    if args.command is None:
        parser.print_help()
        return 0
    if os.geteuid() == 0:
        raise SystemExit("Run swift as your normal user, not with sudo.")
    if args.command in ("setup", "update"):
        return setup(args, update=args.command == "update")
    if args.command == "configure":
        return configure(args)
    if args.command == "doctor":
        return doctor(args)
    if args.command == "token":
        return show_token()
    folder = require_installed()
    if args.command != "rollback" and "def start_swift" not in (folder / "deploy/pi/setup.py").read_text():
        raise SystemExit("The installed version predates the swift command; run swift update first.")
    extra = ["--mode", args.mode] if getattr(args, "mode", None) else []
    code = setup_py(folder, args.command, *extra)
    if args.command == "rollback" and code == 0 and (back := installed()):
        say(f"Now on Swift {version_of(back)}.")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
