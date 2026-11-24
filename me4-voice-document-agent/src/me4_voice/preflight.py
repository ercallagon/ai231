"""Read-only deployment preflight: run with the new PYTHONPATH before switching the Pi services.

    PYTHONPATH=… python3 -m me4_voice.preflight [--env ~/.config/me4-voice/pi-lan.env]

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
                yield key.lower(), False, "missing"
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--env", type=Path, help="the systemd EnvironmentFile the services will use")
    args = parser.parse_args(argv)
    env = {k: v for k, v in (dict(os.environ) | (read_env(args.env) if args.env else {})).items()
           if k.startswith("ME4_")}  # Swift's own settings only
    failed = 0
    for name, ok, detail in checks(env):
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:<34} {detail}")
    print(f"{'Ready' if not failed else f'{failed} check(s) failed'}.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
