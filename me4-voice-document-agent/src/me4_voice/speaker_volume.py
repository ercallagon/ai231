"""Read and adjust the configured Pi speaker through WirePlumber."""

import json
import re
import subprocess

from .pi_ptt import pipewire_node


def command(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=3, check=True).stdout


def sink_id(device):
    node = pipewire_node(device)
    if not node:
        raise ValueError("Speaker volume requires a configured PipeWire sink.")
    nodes = {item["info"]["props"].get("node.name"): item
             for item in json.loads(command("pw-dump"))
             if item.get("type") == "PipeWire:Interface:Node"}
    if node == "me4.aec.sink":
        # Adjust the physical speaker after the echo reference, without moving Swift's playback stream.
        playback = nodes.get("me4.aec.playback", {})
        node = playback.get("info", {}).get("props", {}).get("target.object")
    entry = nodes.get(node)
    if not entry or entry["info"]["props"].get("media.class") != "Audio/Sink":
        raise ValueError("The configured Pi speaker is unavailable.")
    return str(entry["id"])


def readback(target):
    value = re.fullmatch(r"Volume:\s+(\d+(?:\.\d+)?)(?:\s+(\[MUTED\]))?\s*", command("wpctl", "get-volume", target))
    if not value:
        raise ValueError("Speaker volume readback unavailable.")
    return {"volume": round(float(value[1]) * 100), "muted": bool(value[2])}


def status(device):
    return readback(sink_id(device))


def setting(body):
    if isinstance(body, dict) and set(body) == {"volume"} and type(body["volume"]) is int and 0 <= body["volume"] <= 100:
        return "set-volume", f'{body["volume"]}%'
    if isinstance(body, dict) and set(body) == {"muted"} and type(body["muted"]) is bool:
        return "set-mute", "1" if body["muted"] else "0"
    raise ValueError("Expected volume from 0 to 100 or a mute state.")


def update(device, action, value):
    target = sink_id(device)
    command("wpctl", action, target, value)
    return readback(target)
