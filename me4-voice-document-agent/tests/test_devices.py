"""Device and everyday actions: simulated output, durable receipts, agent tool selection, and offline service doubles."""

from contextlib import closing
import asyncio
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from me4_voice import agent, devices
from me4_voice.index import EVIDENCE_SCHEMA

START = datetime(2026, 11, 24, 9, 0).timestamp()


class Clock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now


class Services:
    """Offline Open-Meteo and Spotify doubles on one loopback server."""

    def __init__(self):
        self.log, self.active_device, self.token_requests = [], True, 0
        services = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, value=None):
                body = b"" if value is None else json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_any(self, method):
                parts = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(parts.query).items()}
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode() if length else ""
                services.log.append((method, parts.path, query, self.headers.get("Authorization"), body))
                if parts.path == "/v1/search":
                    found = {"manila": {"name": "Manila", "country": "Philippines", "latitude": 14.6, "longitude": 121.0}}
                    hit = found.get(query["name"].casefold())
                    return self.answer(200, {"results": [hit]} if hit else {})
                if parts.path == "/v1/forecast":
                    return self.answer(200, {"current": {"temperature_2m": 31.4, "weather_code": 80}})
                if parts.path == "/api/token":
                    services.token_requests += 1
                    ok = parse_qs(body).get("refresh_token") == ["refresh-secret-value"]
                    return self.answer(200 if ok else 400, {"access_token": "spotify-access-secret", "expires_in": 3600}
                                       if ok else {"error": "invalid_grant"})
                if parts.path == "/search":
                    kind = query["type"]
                    items = {"track": [{"name": "Clair de Lune", "uri": "spotify:track:1",
                                        "artists": [{"name": "Claude Debussy"}]}],
                             "playlist": [{"name": "Deep Focus", "uri": "spotify:playlist:2"}]}[kind]
                    return self.answer(200, {kind + "s": {"items": items if "nothing" not in query["q"] else []}})
                if parts.path.startswith("/me/player"):
                    if self.headers.get("Authorization") != "Bearer spotify-access-secret":
                        return self.answer(401)
                    return self.answer(204 if services.active_device else 404)
                return self.answer(404)

            def do_GET(self):
                self.handle_any("GET")

            def do_POST(self):
                self.handle_any("POST")

            def do_PUT(self):
                self.handle_any("PUT")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def env(self):
        return {"ME4_OPEN_METEO": self.url, "ME4_OPEN_METEO_GEO": self.url, "ME4_SPOTIFY_API": self.url,
                "ME4_SPOTIFY_ACCOUNTS": self.url, "ME4_SPOTIFY_CLIENT_ID": "client",
                "ME4_SPOTIFY_CLIENT_SECRET": "client-secret-value", "ME4_SPOTIFY_REFRESH_TOKEN": "refresh-secret-value"}

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.path = str(Path(self.tmp) / "devices.sqlite")
        self.services = Services()
        self.addCleanup(self.services.close)
        self.enterContext(patch.dict("os.environ", self.services.env()))
        self.clock = Clock()
        self.devices = self.open()

    def open(self, output=None):
        owner = devices.Devices(self.path, output=output or devices.SimulatedOutput(), clock=self.clock)
        self.addCleanup(owner.db.close)
        return owner

    def say(self, text, operation_id=None):
        command = devices.fast_command(text)
        self.assertIsNotNone(command, text)
        return self.devices.run(operation_id or text, *command)

    def test_fast_commands_parse_everyday_requests_and_leave_questions_alone(self):
        cases = {
            "Hey Swift, turn on the light.": ("light_on", None), "switch the lamp off": ("light_off", None),
            "Set the light to Warm White": ("set_color", "Warm White"), "brightness 40%": ("set_brightness", "40"),
            "set a timer for 5 minutes": ("set_timer", "5 minutes"), "ten minutes timer": ("set_timer", "ten minutes"),
            "cancel the 5 minutes timer": ("cancel_schedule", "5 minutes timer"),
            "set an alarm for 6:30 AM": ("set_alarm", "6:30 AM"), "What timers do I have?": ("list_schedules", None),
            "remind me to call the plumber": ("create_reminder", "call the plumber"),
            "what are my reminders": ("list_reminders", None), "what's the weather in Manila": ("get_weather", "Manila"),
            "pause the music": ("media_pause", None), "next song": ("media_next", None),
            "volume 30 percent": ("media_volume", "30"),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(devices.fast_command(text), expected)
        for question in ("What does the runbook say about the restart timer?", "Who invented the light bulb?",
                         "Turn on the light in the report summary and explain it", "Call my mother",
                         "Build a timer website"):
            with self.subTest(question=question):
                self.assertIsNone(devices.fast_command(question))

    def test_light_state_drives_the_output_and_survives_a_restart(self):
        self.assertEqual(self.say("turn on the light")["summary"], "The light is on, white at 100% brightness (simulated).")
        self.say("set the light to teal")
        self.assertEqual(self.say("brightness 40")["summary"], "The light is on, teal at 40% brightness (simulated).")
        self.assertEqual(self.devices.output.led_value, (0.0, 0.26, 0.248))
        bad = self.say("set the light to plaid")
        self.assertEqual(bad["status"], "failed")
        self.assertIn("can't make the light plaid", bad["summary"])
        self.devices.db.close()
        restarted = self.open()
        self.assertEqual(restarted.state, {"on": True, "color": "teal", "brightness": 40})
        self.assertEqual([r["status"] for r in restarted.snapshot()["recent"]].count("failed"), 1)

    def test_operation_ids_make_retries_safe(self):
        first = self.say("turn on the light", "turn-1")
        writes = self.devices.output.writes
        again = self.devices.run("turn-1", "light_on")
        self.assertEqual((again["summary"], again["repeated"]), (first["summary"], True))
        self.assertEqual(self.devices.output.writes, writes)
        self.devices.run("timer-1", "set_timer", "1 minute")
        self.devices.run("timer-1", "set_timer", "1 minute")
        self.assertEqual(len(self.devices.schedules()), 1)

    def test_timers_count_down_on_the_display_fire_and_cancel(self):
        self.assertEqual(self.say("set a timer for 90 seconds")["summary"], "Timer set for 1 minute and 30 seconds.")
        self.assertEqual(self.say("set a timer for one hour and 30 minutes")["summary"],
                         "Timer set for 1 hour and 30 minutes.")
        self.assertEqual((self.devices.output.digits, self.devices.output.colon), ("0130", True))
        self.clock.now += 30
        self.devices.tick()
        self.assertEqual(self.devices.output.digits, "0100")
        self.assertEqual(self.say("what timers do I have")["summary"],
                         "1 minute and 30 seconds timer, 1 minute left; 1 hour and 30 minutes timer, "
                         "1 hour and 30 minutes left.")
        self.clock.now += 61
        fired = self.devices.tick()
        self.assertEqual([r["label"] for r in fired], ["1 minute and 30 seconds"])
        self.assertEqual(self.devices.output.digits, "0000")
        self.assertEqual(self.devices.snapshot()["fired"][0]["text"], "Your 1 minute and 30 seconds timer is done.")
        self.clock.now += 11
        self.devices.tick()
        self.assertEqual(self.devices.output.digits, "8818")  # after ten seconds of 0000, the next timer
        self.assertEqual(self.say("cancel the timer")["summary"], "Cancelled the 1 hour and 30 minutes timer.")
        self.assertEqual(self.devices.output.digits, "    ")
        self.assertEqual(self.say("cancel the timer", "cancel-again")["status"], "failed")
        for wrong in ("set a timer for 0 seconds", "set a timer for 30 hours"):
            self.assertEqual(self.say(wrong)["summary"], "Give a timer between one second and 24 hours.")

    def test_alarms_and_a_timer_that_came_due_while_stopped_is_reported_missed(self):
        self.assertEqual(self.say("set an alarm for 8:15 am")["summary"], "Alarm set for 8:15 AM tomorrow.")
        self.assertEqual(self.say("set an alarm for 9:30 pm")["summary"], "Alarm set for 9:30 PM today.")
        self.say("set a timer for 2 minutes")
        self.assertEqual(self.devices.output.digits, "0200")
        self.assertEqual(self.say("cancel the 9:30 PM alarm")["summary"], "Cancelled the 9:30 PM alarm.")
        self.devices.db.close()
        self.clock.now += 600
        restarted = self.open()
        snapshot = restarted.snapshot()
        self.assertEqual(snapshot["missed"], [{"kind": "timer", "label": "2 minutes"}])
        self.assertEqual([s["label"] for s in snapshot["schedules"]], ["8:15 AM"])

    def test_reminders_are_durable_and_bounded(self):
        self.assertEqual(self.say("remind me to call the plumber")["summary"], "I'll remember: call the plumber.")
        self.say("remind me that the bins go out on Tuesday")
        self.devices.db.close()
        self.devices = self.open()
        self.assertEqual(self.say("what are my reminders")["summary"],
                         "Your reminders: call the plumber; the bins go out on Tuesday.")
        self.assertEqual(self.devices.run("r-empty", "create_reminder", "x")["status"], "failed")

    def test_ten_active_schedules_at_most(self):
        for number in range(10):
            self.devices.run(f"t{number}", "set_timer", f"{number + 1} minutes")
        self.assertIn("already have 10", self.devices.run("t10", "set_timer", "1 minute")["summary"])

    def test_a_missing_pi_is_unavailable_never_simulated(self):
        self.enterContext(patch.dict("os.environ", {"ME4_DEVICE_BACKEND": "pi"}))
        with patch.object(devices, "PiOutput", side_effect=OSError("no GPIO")):
            output = devices.make_output()
        self.assertIsInstance(output, devices.UnavailableOutput)
        owner = self.open(output)
        receipt = owner.run("pi-1", "light_on")
        self.assertEqual((receipt["status"], receipt["backend"]), ("failed", "pi (unavailable)"))
        self.assertIn("unavailable (OSError)", receipt["summary"])
        self.assertNotIn("simulated", receipt["summary"])

    def test_hardware_faults_become_failed_receipts(self):
        class Broken(devices.SimulatedOutput):
            target = "pi"

            def led(self, rgb):
                raise OSError("TM1637 did not acknowledge")

        owner = self.open(Broken())
        self.assertEqual(owner.run("b-1", "light_on")["summary"], "The action failed (OSError).")

    def test_weather_uses_open_meteo_geocoding_and_reports_unknown_places(self):
        self.assertEqual(self.say("what's the weather in Manila")["summary"],
                         "In Manila, Philippines it is 31°C with rain showers, according to Open-Meteo.")
        forecast = next(entry for entry in self.services.log if entry[1] == "/v1/forecast")
        self.assertEqual((forecast[2]["latitude"], forecast[2]["current"]), ("14.6", "temperature_2m,weather_code"))
        self.assertEqual(self.say("what's the weather in Atlantis")["summary"], "I couldn't find Atlantis.")
        # Overnight 2026-12-04: time words are not part of the place, whether the router kept or trimmed them.
        for place in ("Manila right now", "Manila right", "Manila today"):
            self.assertTrue(self.devices.run(f"w-{place}", "get_weather", place)["summary"].startswith("In Manila,"))
        self.assertTrue(self.devices.run("t-1", "set_timer", "3 minutes")["summary"].startswith("Timer set"))
        self.assertEqual(self.devices.run("t-2", "cancel_schedule", "3 minute timer")["summary"],
                         "Cancelled the 3 minutes timer.")

    def test_spotify_controls_refresh_once_and_never_expose_tokens(self):
        self.assertEqual(self.say("pause the music")["summary"], "Paused.")
        self.assertEqual(self.say("volume 30 percent")["summary"], "Volume set to 30%.")
        self.assertEqual(self.say("next song")["summary"], "Skipped to the next track.")
        self.assertEqual(self.services.token_requests, 1)
        calls = [(m, p, q) for m, p, q, *_ in self.services.log if p.startswith("/me/")]
        self.assertEqual(calls, [("PUT", "/me/player/pause", {}), ("PUT", "/me/player/volume", {"volume_percent": "30"}),
                                 ("POST", "/me/player/next", {})])
        self.services.active_device = False
        self.assertIn("no active device", self.say("play the music")["summary"])
        dump = json.dumps(self.devices.snapshot()) + repr(self.devices.media)
        for secret in ("spotify-access-secret", "refresh-secret-value", "client-secret-value"):
            self.assertNotIn(secret, dump)
        with patch.dict("os.environ", {"ME4_SPOTIFY_REFRESH_TOKEN": ""}):
            unconfigured = devices.Devices(output=devices.SimulatedOutput(), clock=self.clock)
        self.assertIn("isn't configured", unconfigured.run("m-1", "media_play")["summary"])

    def test_a_named_song_or_playlist_is_searched_and_played_with_spotify_s_own_name(self):
        self.assertEqual(self.say("play Clair de Lune by Debussy")["summary"],
                         "Playing Clair de Lune by Claude Debussy on Spotify.")
        self.assertEqual(self.devices.run("m-2", "media_play", "the Deep Focus playlist")["summary"],
                         "Playing Deep Focus on Spotify.")
        plays = [(q, json.loads(b)) for m, p, q, _, b in self.services.log if p == "/me/player/play"]
        self.assertEqual(plays, [({}, {"uris": ["spotify:track:1"]}), ({}, {"context_uri": "spotify:playlist:2"})])
        searches = [q for m, p, q, *_ in self.services.log if p == "/search"]
        self.assertEqual([(q["q"], q["type"]) for q in searches], [("Clair de Lune by Debussy", "track"),
                                                                   ("Deep Focus", "playlist")])
        self.assertIn("found no track", self.devices.run("m-3", "media_play", "nothing at all")["summary"])
        self.assertIsNone(devices.fast_command("play a game of chess"), "only clearly musical phrases are local")

    def test_calls_and_messages_are_never_executed(self):
        with self.assertRaises(devices.ActionError):
            self.devices.run("c-1", "call_contact", "Mum")
        self.assertEqual(self.devices.snapshot()["recent"], [])


def router_reply(**fields):
    value = {"route": "action", "answer": "", "document_query": "", "web_clause": 0, "task_goal": "",
             "task_publish": False, "task_edit": False, "action": "", "action_value": ""} | fields
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}], "usage": {}}, 3.0


class AgentActionTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.db = Path(tmp) / "documents.sqlite"
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(EVIDENCE_SCHEMA)
        self.devices = devices.Devices(output=devices.SimulatedOutput(), clock=Clock())
        self.enterContext(patch.object(agent, "web_available", return_value=False))

    def test_fast_commands_make_no_model_call(self):
        with patch.object(agent.openrouter, "request_completion", side_effect=AssertionError("model called")):
            result = agent.turn(str(self.db), "Hey Swift, turn on the light", devices=self.devices, operation_id="op-1")
        self.assertEqual((result["route"], result["answer"]), ("action", "The light is on, white at 100% brightness (simulated)."))
        self.assertEqual(result["action"]["operation_id"], "op-1")

    def test_the_model_selects_a_tool_for_paraphrases(self):
        with patch.object(agent.openrouter, "request_completion",
                          return_value=router_reply(action="set_brightness", action_value="30")) as router:
            result = agent.turn(str(self.db), "it's too bright, could you dim it to about thirty percent",
                                devices=self.devices, operation_id="op-2")
        self.assertEqual(result["answer"], "The light is on, white at 30% brightness (simulated).")
        schema = router.call_args.args[3]
        self.assertIn("set_brightness", schema["properties"]["action"]["enum"])
        with patch.object(agent.openrouter, "request_completion",
                          return_value=router_reply(action="set_timer", action_value="the length of a boiled egg")):
            failed = agent.turn(str(self.db), "time my egg", devices=self.devices, operation_id="op-3")
        self.assertEqual((failed["status"], failed["reason"]), ("abstained", "action_failed"))
        self.assertEqual(self.devices.previous("op-3")["status"], "failed")

    def test_calls_and_messages_keep_their_boundary(self):
        with patch.object(agent.openrouter, "request_completion",
                          return_value=router_reply(action="call_contact", action_value="Mum")):
            result = agent.turn(str(self.db), "Ring my mum please", devices=self.devices, operation_id="op-4")
        self.assertEqual((result["status"], result["reason"]), ("abstained", "phone_unavailable"))
        self.assertIsNone(self.devices.previous("op-4"))

    def test_inconsistent_router_replies_clarify(self):
        for reply in (router_reply(route="direct", answer="Sure.", action="light_on"),
                      router_reply(action=""), router_reply(action="launch_rocket")):
            with self.subTest(reply=reply[0]["choices"][0]["message"]["content"]), \
                    patch.object(agent.openrouter, "request_completion", return_value=reply):
                result = agent.turn(str(self.db), "do the thing", devices=self.devices)
            self.assertEqual(result["route"], "clarify")
        self.assertEqual(self.devices.snapshot()["recent"], [])

    def test_without_a_device_owner_actions_are_reported_unavailable(self):
        with patch.object(agent.openrouter, "request_completion", return_value=router_reply(action="light_on")):
            result = agent.turn(str(self.db), "turn on the light")
        self.assertEqual(result["reason"], "actions_unavailable")


try:
    from aiohttp.test_utils import TestClient, TestServer
    from me4_voice import voice_server
except ImportError:
    voice_server = None


@unittest.skipIf(voice_server is None, "voice requirements not installed")
class DeviceApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        db = Path(tmp) / "documents.sqlite"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(EVIDENCE_SCHEMA)
        self.enterContext(patch.object(voice_server.openrouter, "api_key", side_effect=ValueError("missing")))
        self.enterContext(patch.object(voice_server.web_research, "api_key", side_effect=ValueError("missing")))
        self.devices = devices.Devices(str(Path(tmp) / "devices.sqlite"), output=devices.SimulatedOutput())
        self.client = TestClient(TestServer(voice_server.build_app(db, devices=self.devices)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_dashboard_controls_voice_turns_and_status_share_one_owner(self):
        action = {"action": "set_timer", "value": "3 minutes", "operation_id": "dash-0001"}
        first = await self.client.post("/api/devices/action", json=action)
        again = await self.client.post("/api/devices/action", json=action)
        self.assertEqual(((await first.json())["summary"], (await again.json())["repeated"]), ("Timer set for 3 minutes.", True))
        with patch.object(agent.openrouter, "request_completion", side_effect=AssertionError("model called")):
            turn = await (await self.client.post("/api/turn", json={"question": "turn on the light"})).json()
        self.assertEqual(turn["route"], "action")
        snapshot = await (await self.client.get("/api/devices")).json()
        self.assertEqual((snapshot["backend"], snapshot["light"]["on"], len(snapshot["schedules"])), ("simulated", True, 1))
        self.assertEqual([r["action"] for r in snapshot["recent"]], ["light_on", "set_timer"])
        status = await (await self.client.get("/api/status")).json()
        self.assertEqual(status["devices"], {"backend": "simulated", "media": False, "active_schedules": 1})

    async def test_dashboard_refuses_contacts_and_malformed_actions(self):
        refused = await self.client.post("/api/devices/action",
                                         json={"action": "call_contact", "value": "Mum", "operation_id": "dash-0002"})
        self.assertEqual(refused.status, 409)
        for body in ({"action": "light_on"}, {"action": "explode", "operation_id": "dash-0003"},
                     {"action": "set_timer", "value": 5, "operation_id": "dash-0004"}):
            self.assertEqual((await self.client.post("/api/devices/action", json=body)).status, 400)
        failed = await self.client.post("/api/devices/action",
                                        json={"action": "set_timer", "value": "forever", "operation_id": "dash-0005"})
        self.assertEqual(failed.status, 422)


class DeviceClockLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_waits_for_inflight_tick_thread(self):
        owner = devices.Devices(output=devices.SimulatedOutput())
        started, release = asyncio.Event(), asyncio.Event()

        async def blocked_tick(_func):
            started.set()
            await release.wait()
            return []

        try:
            with patch.object(asyncio, "to_thread", side_effect=blocked_tick):
                task = asyncio.create_task(owner.run_clock())
                await asyncio.wait_for(started.wait(), 1)
                task.cancel()
                await asyncio.sleep(0.02)
                self.assertFalse(task.done(), "shutdown must wait for the worker using the device owner")
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 1)
        finally:
            release.set()
            owner.close()
