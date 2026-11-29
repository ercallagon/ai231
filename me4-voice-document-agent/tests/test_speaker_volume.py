import json
from unittest import TestCase
from unittest.mock import patch

from me4_voice import speaker_volume


def node(id, name, media_class, **props):
    return {"id": id, "type": "PipeWire:Interface:Node",
            "info": {"props": {"node.name": name, "media.class": media_class, **props}}}


GRAPH = json.dumps([node(41, "usb", "Audio/Sink"), node(42, "other", "Audio/Sink"),
                    node(43, "me4.aec.sink", "Audio/Sink"),
                    node(44, "me4.aec.playback", "Stream/Output/Audio", **{"target.object": "usb"})])


class SpeakerVolumeTests(TestCase):
    def test_controls_and_reads_the_physical_sink_behind_aec(self):
        for body, expected in [({"volume": 75}, ("set-volume", "75%")),
                               ({"muted": False}, ("set-mute", "0"))]:
            with self.subTest(body=body), patch.object(speaker_volume, "command",
                                                        side_effect=[GRAPH, "", "Volume: 0.75 [MUTED]\n"]) as cmd:
                action, value = speaker_volume.setting(body)
                self.assertEqual(speaker_volume.update("pipewire:me4.aec.sink", action, value),
                                 {"volume": 75, "muted": True})
                self.assertEqual([call.args for call in cmd.call_args_list],
                                 [("pw-dump",), ("wpctl", expected[0], "41", expected[1]),
                                  ("wpctl", "get-volume", "41")])

    def test_readback_and_invalid_settings(self):
        with patch.object(speaker_volume, "command", side_effect=[GRAPH, "Volume: 0.41"]):
            self.assertEqual(speaker_volume.status("pipewire:usb"), {"volume": 41, "muted": False})
        for body in ({"volume": 101}, {"volume": True}, {"muted": 1}, {"muted": True, "volume": 1}):
            with self.assertRaises(ValueError):
                speaker_volume.setting(body)
        with self.assertRaises(ValueError):
            speaker_volume.status("hw:0")
