#!/usr/bin/env bash
# Render the ME4 echo-cancel config for this Pi's physical PipeWire nodes and install its user service.
# usage: deploy/pi/setup-echo-cancel.sh MICROPHONE_NODE SPEAKER_NODE   (node.name values from `wpctl status -n`)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
[[ $# -eq 2 ]] || { echo "usage: $0 MICROPHONE_NODE SPEAKER_NODE" >&2; exit 2; }
for node in "$1" "$2"; do
    # Same guard as ME3's aec_config: a plain node.name, never configuration syntax or an ME4 virtual node.
    [[ $node =~ ^[A-Za-z0-9_.:-]{1,240}$ && $node != me4.aec.* ]] || { echo "invalid node.name: $node" >&2; exit 2; }
done
[[ $1 != "$2" ]] || { echo "microphone and speaker must be distinct nodes" >&2; exit 2; }
names=$(pw-dump | python3 -c 'import json,sys; print("\n".join(o["info"]["props"].get("node.name","") for o in json.load(sys.stdin) if o.get("type")=="PipeWire:Interface:Node"))')
for node in "$1" "$2"; do
    grep -qxF -- "$node" <<<"$names" || { echo "node not present in PipeWire: $node" >&2; exit 1; }
done
config=~/ai231/me4-voice-document-agent/var/config
install -d -m 0700 "$config" ~/.config/systemd/user
sed "s|@MICROPHONE_NODE@|$1|; s|@SPEAKER_NODE@|$2|" "$here/me4-echo-cancel.conf.in" > "$config/echo-cancel.conf"
chmod 0600 "$config/echo-cancel.conf"
install -m 0644 "$here/me4-echo-cancel.service" ~/.config/systemd/user/
systemctl --user daemon-reload
echo "Rendered $config/echo-cancel.conf. It starts and stops with Swift once ME4_PI_ECHO_CANCEL=1 is"
echo "installed (setup.py install --set ME4_PI_ECHO_CANCEL=1 ...); it is never enabled at boot by itself."
