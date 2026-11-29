"""Explicit start and stop of the voice server: warm start, systemd readiness (Type=notify), graceful release.

Real: the production entry point (python -m me4_voice.voice_server) on loopback, its speech MCP children and the
sd_notify datagram. No provider is called (no keys are set, so speech reports "unconfigured")."""

import asyncio
from contextlib import closing
import os
from pathlib import Path
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import pytest

pytest.importorskip("aiohttp")
from me4_voice import voice_server  # noqa: E402
from me4_voice.index import ingest  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]


def children(pid):
    """Every live descendant of pid (Linux /proc)."""
    found, frontier = [], [pid]
    while frontier:
        parent = frontier.pop()
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit():
                try:
                    if int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1]) == parent:
                        found.append(int(entry.name))
                        frontier.append(int(entry.name))
                except (OSError, IndexError, ValueError):
                    pass
    return found


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="needs Linux /proc")
def test_the_server_reports_ready_after_its_warm_start_and_releases_everything_on_stop():
    with tempfile.TemporaryDirectory() as folder:
        docs = Path(folder) / "docs"
        docs.mkdir()
        (docs / "handbook.md").write_text("# Restart\n\nWait 41 seconds before restarting.\n")
        with closing(sqlite3.connect(Path(folder) / "documents.sqlite")) as db:
            ingest(db, docs)
        address = Path(folder) / "notify"
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        listener.bind(str(address))
        listener.settimeout(60)
        env = {key: value for key, value in os.environ.items() if not key.startswith("ME4_")}
        env |= {"NOTIFY_SOCKET": str(address), "PYTHONPATH": str(PROJECT / "src"), "LANGSMITH_TRACING": "false"}
        server = subprocess.Popen(
            [sys.executable, "-m", "me4_voice.voice_server", "--host", "127.0.0.1", "--port", "0",
             "--db", str(Path(folder) / "documents.sqlite"), "--jobs-db", str(Path(folder) / "jobs.sqlite")],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            messages = []
            while not any("READY=1" in m for m in messages):
                messages.append(listener.recv(4096).decode())
            ready = next(m for m in messages if "READY=1" in m)
            assert "STATUS=Ready in" in ready
            assert "speech" in ready, "speech is unconfigured without a Deepgram key and is named, not hidden"
            assert any("Loading models" in m for m in messages), "status is reported while warming"
            assert children(server.pid), "the warm start opened the speech MCP children"
            server.send_signal(signal.SIGTERM)
            assert server.wait(timeout=30) == 0, server.stdout.read()
            assert not children(server.pid)
        finally:
            if server.poll() is None:
                server.kill()
            listener.close()
            output = server.stdout.read()
            server.stdout.close()
        assert "Traceback" not in output, output


def test_warm_reports_every_part_and_names_problems():
    class Speech:
        async def health(self):
            return {"asr": {"state": "ready"}, "tts": {"state": "unconfigured"}}

    reads = SimpleNamespace(ready=asyncio.Event(), tools={"get_file_contents": 1}, error=None)
    reads.ready.set()
    service = SimpleNamespace(name="home", attempted=asyncio.Event(), tools={}, error="ConnectError")
    service.attempted.set()
    voice = SimpleNamespace(speech=Speech(), reads=reads, services=SimpleNamespace(services={"home": service}),
                            document_db=lambda: None, wake=None,
                            conversations=SimpleNamespace(stats=lambda: {"conversations": 2, "turns": 5}))
    report = asyncio.run(voice_server.warm(voice, None, None, deadline_s=5))
    assert report["state"] == "ready"
    assert report["documents"]["state"] == "empty"
    assert report["github_reads"] == {"tools": 1, "error": None}
    assert report["context"]["turns"] == 5
    assert sorted(report["problems"]) == ["mcp_services", "speech"]
    assert "check: speech, mcp_services" in voice_server.readiness_line(report)


def test_a_stalled_part_times_out_instead_of_holding_the_start():
    class Speech:
        async def health(self):
            await asyncio.sleep(30)

    voice = SimpleNamespace(speech=Speech(), reads=None, services=None, document_db=lambda: None, wake=None,
                            conversations=SimpleNamespace(stats=lambda: {}))
    report = asyncio.run(voice_server.warm(voice, None, None, deadline_s=.2))
    assert report["speech"] == {"state": "timed out"} and report["problems"] == ["speech"]


def test_audio_devices_are_checked_without_being_opened(tmp_path, monkeypatch):
    assert voice_server.audio_device_present("plughw:CARD=NoSuchCard9,DEV=0") is False
    monkeypatch.setattr(voice_server.subprocess, "run", lambda *a, **k: SimpleNamespace(
        stdout='[{"type": "PipeWire:Interface:Node", "info": {"props": {"node.name": "me4.aec.source"}}}]'))
    assert voice_server.audio_device_present("pipewire:me4.aec.source") is True
    assert voice_server.audio_device_present("pipewire:me4.aec.sink") is False


def test_the_unattended_owner_holds_one_microphone_and_gives_up_on_a_failing_capture():
    async def exercise():
        app = voice_server.VoiceApp.__new__(voice_server.VoiceApp)
        app.wake, app.sockets, app.pi_owner, app.pi_mode, app.logged = object(), set(), None, None, []
        app.log = app.logged.append
        runs = []

        async def failing(owner, stop, devices, session_id):  # the capture could not open
            runs.append(session_id)
            app.pi_owner = app.pi_mode = None

        app.pi_handsfree = failing
        unattended = voice_server.Unattended(app)
        unattended.RETRY_S = 0
        assert unattended.arm(("mic", "speaker")) and unattended.owns()
        assert not unattended.arm(("mic", "speaker")), "one owner at a time"
        await unattended.task
        assert len(runs) == unattended.QUICK_FAILURES and app.pi_owner is None
        assert app.logged[-1]["errors"][0]["stage"] == "handsfree_unattended"

        async def listening(owner, stop, devices, session_id):
            await stop.wait()
            app.pi_owner = app.pi_mode = None

        app.pi_handsfree = listening
        assert unattended.arm(("mic", "speaker"))
        await asyncio.sleep(0)
        await unattended.disarm()
        assert unattended.task.done() and app.pi_owner is None
        app.pi_owner = "a dashboard tab"
        assert not unattended.arm(("mic", "speaker")), "never takes a microphone a tab owns"

    asyncio.run(exercise())


def test_start_modes_are_reported_and_text_mode_opens_no_audio():
    voice = SimpleNamespace(start_mode="text", wake=None)
    assert asyncio.run(voice_server.arm_at_start(voice, ("m", "s")))["state"] == "text only (no Pi audio)"
    voice = SimpleNamespace(start_mode="disarmed", wake=object())
    assert asyncio.run(voice_server.arm_at_start(voice, ("m", "s")))["state"].startswith("disarmed")
    report = {"ms": 1200, "problems": [], "hands_free": {"state": "listening for Hey Swift"}}
    assert voice_server.readiness_line(report) == ("Ready in 1.2 s; voice: listening for Hey Swift; everything "
                                                   "configured is connected")


WAKE = ("ME4_TEST_WAKE_MODELS", "ME4_TEST_WAKE_KEYWORDS", "ME4_TEST_SILERO", "ME4_TEST_WAKE_WAVS")
FAKE_PW_RECORD = """#!{python}
import sys, time, wave
with wave.open({clip!r}, "rb") as clip:
    pcm = clip.readframes(clip.getnframes())
pcm = bytes(32000) + pcm + bytes(32000)
out = sys.stdout.buffer
for offset in range(0, len(pcm), 1280):
    out.write(pcm[offset:offset + 1280]); out.flush(); time.sleep(.02)
while True:
    out.write(bytes(1280)); out.flush(); time.sleep(.04)
"""
FAKE_PW_DUMP = """#!{python}
import json
print(json.dumps([{{"type": "PipeWire:Interface:Node", "info": {{"props": {{"node.name": n}}}}}}
                  for n in ("me4.test.source", "me4.test.sink")]))
"""


@pytest.mark.skipif(not all(os.getenv(name) for name in WAKE) or not Path("/proc").is_dir(),
                    reason="recorded wake replay assets are optional")
def test_a_handsfree_start_listens_for_the_wake_phrase_with_no_browser_and_stop_releases_the_microphone():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        docs = root / "docs"
        docs.mkdir()
        (docs / "handbook.md").write_text("# Restart\n\nWait 41 seconds before restarting.\n")
        with closing(sqlite3.connect(root / "documents.sqlite")) as db:
            ingest(db, docs)
        bin_dir = root / "bin"
        bin_dir.mkdir()
        clip = str(Path(os.environ["ME4_TEST_WAKE_WAVS"]) / "wake.wav")
        for name, body in (("pw-record", FAKE_PW_RECORD), ("pw-dump", FAKE_PW_DUMP)):
            (bin_dir / name).write_text(body.format(python=sys.executable, clip=clip))
            (bin_dir / name).chmod(0o755)
        cert, key = root / "cert.pem", root / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                        "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert)], check=True,
                       capture_output=True)
        key.chmod(0o600)
        address = root / "notify"
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        listener.bind(str(address))
        listener.settimeout(60)
        env = {k: v for k, v in os.environ.items() if not k.startswith("ME4_")}
        env |= {"NOTIFY_SOCKET": str(address), "PYTHONPATH": str(PROJECT / "src"), "LANGSMITH_TRACING": "false",
                "PATH": f"{bin_dir}:{env.get('PATH', '/usr/bin:/bin')}", "ME4_VOICE_TOKEN": "fixture-token" * 4}
        log = root / "voice.jsonl"
        server = subprocess.Popen(
            [sys.executable, "-m", "me4_voice.voice_server", "--host", "127.0.0.1", "--port", "0",
             "--db", str(root / "documents.sqlite"), "--jobs-db", str(root / "jobs.sqlite"), "--log", str(log),
             "--pi-microphone", "pipewire:me4.test.source", "--pi-speaker", "pipewire:me4.test.sink",
             "--tls-cert", str(cert), "--tls-key", str(key), "--wake-assets", os.environ["ME4_TEST_WAKE_MODELS"],
             "--wake-keywords", os.environ["ME4_TEST_WAKE_KEYWORDS"], "--silero-model", os.environ["ME4_TEST_SILERO"]],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            ready = ""
            while "READY=1" not in ready:
                ready = listener.recv(4096).decode()
            assert "voice: listening for Hey Swift" in ready, ready  # the default mode with hands-free assets
            captures = [pid for pid in children(server.pid)
                        if "pw-record" in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")]
            assert captures, "the start opened the microphone"
            for _ in range(200):
                if log.is_file() and '"wake_detected"' in log.read_text():
                    break
                import time
                time.sleep(.05)
            assert '"wake_detected"' in log.read_text(), "the wake phrase is heard with no browser connected"
            server.send_signal(signal.SIGTERM)
            assert server.wait(timeout=30) == 0
            assert not children(server.pid)
            assert not Path(f"/proc/{captures[0]}").exists() or b"pw-record" not in \
                Path(f"/proc/{captures[0]}/cmdline").read_bytes(), "stop released the microphone"
        finally:
            if server.poll() is None:
                server.kill()
            listener.close()
            output = server.stdout.read()
            server.stdout.close()
        assert "Traceback" not in output, output
