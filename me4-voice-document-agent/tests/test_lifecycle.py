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
