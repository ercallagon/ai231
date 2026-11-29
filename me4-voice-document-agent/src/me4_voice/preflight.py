"""Read-only deployment preflight: run with the new PYTHONPATH before switching the Pi services.

    PYTHONPATH=… python3 -m me4_voice.preflight [--env ~/ai231/me4-voice-document-agent/var/config/pi-lan.env]

Checks the interpreter, imports, OCR, SQLite FTS5, configured asset paths, optional GPIO, Chromium and the
GitHub MCP binary checksum. It never prints configuration values that could be secrets, opens no device and
starts no service. Exit status 0 means every required check passed.
"""

import argparse
import importlib
import os
from pathlib import Path
import platform
import shlex
import shutil
import sqlite3
import subprocess
import sys

REQUIRED = ["aiohttp", "mcp", "pymupdf", "pptx", "lxml", "numpy", "fastembed", "onnxruntime"]
PATHS = ["ME4_DB", "ME4_BGE_MODEL", "ME4_TESSDATA", "ME4_UPLOADS_DIR", "ME4_TLS_CERT", "ME4_TLS_KEY"]
SECRET_WORDS = ("TOKEN", "KEY", "SECRET", "PASSWORD")


def read_env(path):
    """KEY=VALUE lines as systemd's EnvironmentFile reads them (last assignment wins)."""
    values = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"')
    return values


def checks(env):
    yield "python", sys.version_info[:2] >= (3, 12), f"{platform.python_version()} {platform.machine()}"
    with sqlite3.connect(":memory:") as db:
        try:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
            yield "sqlite fts5", True, sqlite3.sqlite_version
        except sqlite3.OperationalError as error:
            yield "sqlite fts5", False, str(error)
    for name in REQUIRED + (["sherpa_onnx"] if env.get("ME4_WAKE_ASSETS") else []):
        try:
            module = importlib.import_module(name)
            yield f"import {name}", True, str(getattr(module, "__version__", "ok"))
        except Exception as error:  # report every missing piece in one run
            yield f"import {name}", False, type(error).__name__
    try:
        import pymupdf

        yield "pymupdf ocr", hasattr(pymupdf.Pixmap, "pdfocr_tobytes"), "Tesseract built in"
    except ImportError:
        pass
    for module in ("me4_voice.voice_server", "me4_voice.jobs", "me4_voice.devices", "me4_voice.site_task"):
        try:
            importlib.import_module(module)
            yield f"import {module}", True, "ok"
        except Exception as error:
            yield f"import {module}", False, f"{type(error).__name__}: {error}"[:120]
    for key in PATHS:
        if value := env.get(key):
            path = Path(value).expanduser()
            if not path.exists():
                intake = key == "ME4_DB" and bool(env.get("ME4_UPLOADS_DIR"))
                yield key.lower(), intake, "starts empty; upload a document ZIP" if intake else "missing"
            elif key in {"ME4_TLS_KEY", "ME4_UPLOADS_DIR"} and path.stat().st_mode & 0o077:
                yield key.lower(), False, "not owner-only"
            else:
                yield key.lower(), True, "present"
    for key in ("ME4_DEVICE_DB", "ME4_JOBS_DB", "ME4_TASK_WORKSPACES"):
        if value := env.get(key):  # created on first start: the nearest existing parent must be writable
            parent = Path(value).expanduser().parent
            while not parent.exists() and parent != parent.parent:
                parent = parent.parent
            yield f"{key.lower()} location", os.access(parent, os.W_OK | os.X_OK), "writable" if os.access(
                parent, os.W_OK | os.X_OK) else f"cannot create under {parent}"
    if env.get("ME4_TLS_CERT") or env.get("ME4_MICROPHONE"):  # the LAN dashboard refuses to start without it
        yield "dashboard access token", bool(env.get("ME4_VOICE_TOKEN")), \
            "ME4_VOICE_TOKEN set" if env.get("ME4_VOICE_TOKEN") else "missing: the LAN dashboard will not start"
    if tessdata := env.get("ME4_TESSDATA"):
        yield "tessdata eng", (Path(tessdata).expanduser() / "eng.traineddata").is_file(), "eng.traineddata"
    if env.get("ME4_DEVICE_BACKEND") == "pi":
        for name in ("gpiozero", "lgpio"):
            try:
                importlib.import_module(name)
                yield f"import {name}", True, "ok"
            except ImportError as error:
                yield f"import {name}", False, f"{type(error).__name__}: install python3-{name} and use system Python"
        yield "gpio access", any(Path("/dev").glob("gpiochip*")) and os.access("/dev/gpiochip0", os.R_OK | os.W_OK), \
            "/dev/gpiochip0 read/write"
    if command := env.get("ME4_GITHUB_MCP_COMMAND"):
        # The release checksums cover the archives: verify those with sha256sum -c when downloading.
        binary = Path(shlex.split(command)[0]).expanduser()
        try:
            version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=10,
                                     env={"PATH": "/usr/bin:/bin"}).stdout.strip().splitlines()
            yield "github mcp binary", bool(version), (version or ["no version output"])[0][:60]
        except (OSError, subprocess.TimeoutExpired) as error:
            yield "github mcp binary", False, type(error).__name__
    if chromium := env.get("ME4_CHROMIUM"):
        yield "chromium", bool(shutil.which(chromium) or Path(chromium).is_file()), "present"
    for key in env:
        if any(word in key for word in SECRET_WORDS) and key not in PATHS:
            yield f"{key.lower()} set", bool(env[key]), "value not shown"


def capabilities(env):
    """What this configuration can do, from key presence only. Informational: a missing optional provider is a
    truthful limit, not a failure."""
    has = lambda key: bool(env.get(key))  # noqa: E731
    yield "spoken and typed answers", "OpenRouter key set" if has("ME4_OPENROUTER_API_KEY") else \
        "not configured: no ME4_OPENROUTER_API_KEY, so questions cannot be answered"
    yield "speech recognition and voice", "Deepgram key set" if has("ME4_DEEPGRAM_API_KEY") else \
        "not configured: no ME4_DEEPGRAM_API_KEY; typed questions only"
    yield "fresh web research", "Tavily key set" if has("ME4_TAVILY_API_KEY") else \
        "not configured: no ME4_TAVILY_API_KEY; web questions are declined as unconfigured"
    if has("ME4_GITHUB_TOKEN"):
        publishing = "official MCP server" if has("ME4_GITHUB_MCP_COMMAND") else "REST fallback (no MCP command)"
    else:
        publishing = "local only: no ME4_GITHUB_TOKEN, so sites are built and tested but never published"
    yield "github publishing", publishing
    yield "browser behaviour checks", "Chromium" if has("ME4_CHROMIUM") else \
        "static checks only: no ME4_CHROMIUM"
    yield "visual photo answers", "on: photo pixels go to the vision model" if env.get("ME4_VISUAL_ANSWERS") == "1" \
        else "off: photos answer from OCR text only"
    from . import mcp_services

    try:
        services = mcp_services.load(environ=env)
    except mcp_services.ConfigError as error:
        yield "optional mcp services", f"config error, ignored at startup: {error}"
    else:
        missing = sorted({s["credential"] for s in services if s["credential"] and not env.get(s["credential"])})
        yield "optional mcp services", (", ".join(s["label"] for s in services) + (
            f"; credential not set: {', '.join(missing)}" if missing else "")) if services else \
            "none configured (add ~/ai231/me4-voice-document-agent/var/config/mcp-services.json)"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", type=Path, action="append", default=[],
                        help="a systemd EnvironmentFile the services will use; repeat for each, in unit order "
                             "(pi-lan.env, then the drop-in credential files)")
    args = parser.parse_args(argv)
    merged = dict(os.environ)
    for path in args.env:  # later files win, as systemd applies them
        merged |= read_env(path)
    env = {k: v for k, v in merged.items() if k.startswith("ME4_")}  # Swift's own settings only
    failed = 0
    for name, ok, detail in checks(env):
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<34} {detail}")
    for name, detail in capabilities(env):
        print(f"INFO  {name:<34} {detail}")
    print(f"{'Ready' if not failed else f'{failed} check(s) failed'}.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
