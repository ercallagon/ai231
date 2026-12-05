"""Swift's device and everyday actions: light, 4-digit display, timers, alarms, reminders, weather and media.

One owner serialises every device change, as in ME3. Output is simulated unless the Pi backend is selected
explicitly (``ME4_DEVICE_BACKEND=pi``); then gpiozero drives the RGB LED (BCM 17/27/22) and ME3's TM1637
protocol drives the display (BCM 23/24 via lgpio pins). A Pi target that cannot open is reported as
unavailable, never silently simulated. Every action, timer and reminder is a durable SQLite receipt, so the
dashboard and a restarted server report the same state; a timer that came due while the server was down
is reported as missed.

Calls and messages were experimental in ME3 (never verified); they stay approval-gated and report that no
phone is configured. Media control uses the Spotify Web API when credentials are configured.
"""

import asyncio
import base64
from datetime import datetime, timedelta
import json
import math
import os
import re
from pathlib import Path
import sqlite3
from threading import RLock
from time import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import uuid

COLORS = {
    "red": (1.0, 0.0, 0.0), "green": (0.0, 1.0, 0.0), "blue": (0.0, 0.0, 1.0), "orange": (1.0, 0.5, 0.0),
    "purple": (0.5, 0.0, 1.0), "pink": (1.0, 0.41, 0.71), "yellow": (1.0, 1.0, 0.0), "cyan": (0.0, 1.0, 1.0),
    "magenta": (1.0, 0.0, 1.0), "white": (1.0, 1.0, 1.0), "warm white": (1.0, 0.94, 0.82),
    "teal": (0.0, 0.65, 0.62), "amber": (1.0, 0.67, 0.0), "violet": (0.56, 0.0, 1.0), "lime": (0.5, 1.0, 0.0),
    "navy": (0.0, 0.0, 0.5), "coral": (1.0, 0.5, 0.31),
}
SEGMENTS = (0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F)
ACTIONS = {
    "light_on": "Turn on the light", "light_off": "Turn off the light", "light_status": "Read the light status", "set_color": "Change the light colour",
    "set_brightness": "Set brightness", "set_timer": "Set a timer", "set_alarm": "Set an alarm",
    "cancel_schedule": "Cancel a timer or alarm", "list_schedules": "List timers and alarms",
    "create_reminder": "Save a reminder", "list_reminders": "List reminders", "get_weather": "Check the weather",
    "media_play": "Play music", "media_pause": "Pause music", "media_next": "Next track",
    "media_previous": "Previous track", "media_volume": "Set music volume",
    "call_contact": "Call a contact", "message_contact": "Message a contact",
}
CONSEQUENTIAL = {"call_contact", "message_contact"}  # leave the device: approval in Tasks first
SCHEMA = """
CREATE TABLE IF NOT EXISTS device_actions (operation_id TEXT PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL,
  value TEXT, status TEXT NOT NULL, summary TEXT NOT NULL, backend TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS device_schedules (id TEXT PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL,
  due_at REAL NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL, finished_at REAL);
CREATE TABLE IF NOT EXISTS device_reminders (id TEXT PRIMARY KEY, text TEXT NOT NULL, due_at REAL, status TEXT NOT NULL,
  created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS device_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
UNITS = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600}
WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
         "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45,
         "sixty": 60, "ninety": 90, "half an": 0.5}


class ActionError(ValueError):
    pass


# ---------- Values ----------
def duration(text):
    """'5 minutes', 'one hour and 30 minutes', '90 seconds' -> seconds (1 s to 24 h)."""
    total, found = 0.0, False
    for amount, unit in re.findall(r"(\d+(?:\.\d+)?|half an|forty-five|[a-z]+)\s*(hours?|hrs?|minutes?|mins?|seconds?|secs?)\b",
                                    text.casefold()):
        number = float(amount) if amount[0].isdigit() else WORDS.get(amount)
        if number is None:
            continue
        total += number * UNITS[unit.rstrip("s") if unit.rstrip("s") in UNITS else unit]
        found = True
    if not found or not 1 <= total <= 24 * 3600:
        raise ActionError("Give a timer between one second and 24 hours.")
    return round(total)


def clock_time(text, now):
    match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?", text.casefold())
    if not match:
        raise ActionError("Give an alarm time such as 6:30 AM.")
    hour, minute, meridiem = int(match[1]), int(match[2] or 0), (match[3] or "").replace(".", "")
    if meridiem:
        if not 1 <= hour <= 12:
            raise ActionError("Use an hour from 1 to 12 with AM or PM.")
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    if hour > 23 or minute > 59:
        raise ActionError("That isn't a valid time.")
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return target if target > now else target + timedelta(days=1)


def spoken_duration(seconds):
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{n} {unit}{'s' * (n != 1)}" for n, unit in ((hours, "hour"), (minutes, "minute"), (secs, "second")) if n]
    return " and ".join(parts) or "0 seconds"


def left(seconds):
    """Time left as spoken: exact under two minutes, otherwise to the nearest minute."""
    seconds = max(0, seconds)
    return round(seconds) if seconds < 120 else round(seconds / 60) * 60


# ---------- Outputs ----------
class SimulatedOutput:
    target, available = "simulated", True

    def __init__(self):
        self.led_value, self.digits, self.colon, self.writes = (0, 0, 0), "    ", False, 0

    def led(self, rgb):
        self.led_value = tuple(round(c, 3) for c in rgb)
        self.writes += 1

    def display(self, digits, colon=False):
        self.digits, self.colon = digits, colon
        self.writes += 1

    def close(self):
        pass


class UnavailableOutput:
    target, available = "pi", False

    def __init__(self, reason):
        self.reason = reason

    def led(self, rgb):
        raise ActionError(f"The Pi light is unavailable ({self.reason}).")

    def display(self, digits, colon=False):
        raise ActionError(f"The Pi display is unavailable ({self.reason}).")

    def close(self):
        pass


class PiOutput:
    """gpiozero RGBLED plus ME3's bit-banged TM1637 protocol on lgpio pins (the documented ME2/ME3 wiring)."""

    target, available = "pi", True

    def __init__(self):
        from gpiozero import RGBLED
        from gpiozero.pins.lgpio import LGPIOFactory

        self.factory = LGPIOFactory()
        self.rgb = RGBLED(17, 27, 22, active_high=True, initial_value=(0, 0, 0), pin_factory=self.factory)
        self.clk, self.dio = self.factory.pin(23), self.factory.pin(24)
        self.clk.function, self.clk.state = "output", 1
        self.dio.function, self.dio.pull = "input", "up"
        self.display("    ")

    def led(self, rgb):
        self.rgb.value = rgb

    def _clock(self, value):
        self.clk.state = value

    def _data(self, value):
        if value:
            self.dio.function, self.dio.pull = "input", "up"
        else:
            self.dio.function, self.dio.state = "output", 0

    def _packet(self, values):
        self._data(1), self._clock(1), self._data(0), self._clock(0)
        try:
            for value in values:
                for bit in range(8):
                    self._clock(0), self._data((value >> bit) & 1), self._clock(1)
                self._clock(0), self._data(1), self._clock(1)
                acknowledged = not self.dio.state
                self._clock(0)
                if not acknowledged:
                    raise OSError("TM1637 did not acknowledge; check the BCM 23/24 wiring")
        finally:
            self._clock(0), self._data(0), self._clock(1), self._data(1)

    def display(self, digits, colon=False):
        segments = [0 if c == " " else SEGMENTS[int(c)] for c in digits]
        if colon:
            segments[1] |= 0x80
        self._packet([0x40])
        self._packet([0xC0, *segments])
        self._packet([0x8B])

    def close(self):
        for part in (self.rgb, self.clk, self.dio):
            try:
                part.close()
            except Exception:
                pass


def make_output(backend=None):
    backend = backend or os.environ.get("ME4_DEVICE_BACKEND", "simulated")
    if backend != "pi":
        return SimulatedOutput()
    try:
        return PiOutput()
    except Exception as error:  # keep voice and documents alive; never fall back to a simulation
        return UnavailableOutput(type(error).__name__)


# ---------- External services (offline doubles in tests) ----------
def fetch_json(url, *, method="GET", headers=None, body=None, timeout=8):
    request = Request(url, data=body, method=method, headers={"User-Agent": "swift-me4", **(headers or {})})
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024)
            return response.status, json.loads(raw) if raw else None
    except HTTPError as error:
        return error.code, None
    except (URLError, TimeoutError, OSError, ValueError) as error:
        raise ActionError(f"The service could not be reached ({type(error).__name__}).") from None


WHEN_WORDS = re.compile(r"\b(?:right now|now|today|tonight|currently|at the moment|at present|this (?:morning|afternoon|"
                        r"evening|week)|tomorrow)\b", re.I)


def duration_words(text):
    """'3 minute timer' and '3 minutes' name the same timer (overnight 2026-12-04: the cancel found no match)."""
    return re.sub(r"(\d+)\s*(second|sec|minute|min|hour|hr)s?\b", r"\1 \2", text.casefold())


class Weather:
    """Open-Meteo (no key): geocode a place name, then current conditions."""

    CODES = {0: "clear", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "foggy", 48: "foggy",
             51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
             71: "light snow", 73: "snow", 75: "heavy snow", 80: "rain showers", 81: "rain showers",
             82: "violent rain showers", 95: "a thunderstorm", 96: "a thunderstorm with hail", 99: "a thunderstorm with hail"}

    def __init__(self):
        self.base = os.environ.get("ME4_OPEN_METEO", "https://api.open-meteo.com")
        self.geo = os.environ.get("ME4_OPEN_METEO_GEO", "https://geocoding-api.open-meteo.com")
        self.default = os.environ.get("ME4_WEATHER_LOCATION", "")

    def current(self, place):
        # Overnight 2026-12-04: "What's the weather in Singapore right now?" geocoded "Singapore right" and failed.
        # Pi: the router passed "Singapore right" (it had already dropped "now"); a dangling "right" is not a place.
        place = re.sub(r"\s+right$", "", WHEN_WORDS.sub(" ", place or "").strip(" ,.?!"), flags=re.I) or self.default.strip()
        if not place:
            raise ActionError("Say which place, or set ME4_WEATHER_LOCATION.")
        status, found = fetch_json(f"{self.geo}/v1/search?{urlencode({'name': place, 'count': 1})}")
        results = (found or {}).get("results") or []
        if status != 200 or not results:
            raise ActionError(f"I couldn't find {place}.")
        spot = results[0]
        query = urlencode({"latitude": spot["latitude"], "longitude": spot["longitude"],
                           "current": "temperature_2m,weather_code", "timezone": "auto"})
        status, value = fetch_json(f"{self.base}/v1/forecast?{query}")
        current = (value or {}).get("current") or {}
        if status != 200 or "temperature_2m" not in current:
            raise ActionError("The weather service didn't return current conditions.")
        name = ", ".join(p for p in (spot.get("name"), spot.get("country")) if p)
        sky = self.CODES.get(current.get("weather_code"), "unclear conditions")
        return f"In {name} it is {round(current['temperature_2m'])}°C with {sky}, according to Open-Meteo."


class Spotify:
    """Spotify Connect control through the Web API (Premium account; refresh-token credentials)."""

    PATHS = {"media_play": ("PUT", "/me/player/play"), "media_pause": ("PUT", "/me/player/pause"),
             "media_next": ("POST", "/me/player/next"), "media_previous": ("POST", "/me/player/previous")}

    def __init__(self):
        self.client = os.environ.get("ME4_SPOTIFY_CLIENT_ID", "")
        self._secret = os.environ.get("ME4_SPOTIFY_CLIENT_SECRET", "")
        self._refresh = os.environ.get("ME4_SPOTIFY_REFRESH_TOKEN", "")
        self.api = os.environ.get("ME4_SPOTIFY_API", "https://api.spotify.com/v1")
        self.accounts = os.environ.get("ME4_SPOTIFY_ACCOUNTS", "https://accounts.spotify.com")
        self._token, self._expires = None, 0.0

    def __repr__(self):
        return f"Spotify(configured={self.configured})"

    @property
    def configured(self):
        return bool(self.client and self._secret and self._refresh)

    def token(self):
        if self._token and time() < self._expires - 60:
            return self._token
        basic = base64.b64encode(f"{self.client}:{self._secret}".encode()).decode()
        status, value = fetch_json(f"{self.accounts}/api/token", method="POST",
                                   headers={"Authorization": f"Basic {basic}",
                                            "Content-Type": "application/x-www-form-urlencoded"},
                                   body=urlencode({"grant_type": "refresh_token",
                                                   "refresh_token": self._refresh}).encode())
        if status != 200 or not (value or {}).get("access_token"):
            raise ActionError("Spotify sign-in failed; renew the Spotify credentials.")
        self._token, self._expires = value["access_token"], time() + int(value.get("expires_in", 3600))
        self._refresh = value.get("refresh_token") or self._refresh  # Spotify may rotate it (ME3 kept the new one)
        return self._token

    def play(self, query):
        """Search Spotify for what was asked (a playlist when the words say so, else a track) and play the top
        result on the active device. Returns Spotify's own name for what plays (ME3's named-music request)."""
        kind = "playlist" if re.search(r"\bplaylist\b", query, re.I) else "track"
        words = re.sub(r"\b(?:playlist|song|track)\b|\bon spotify\b", " ", query, flags=re.I)
        words = re.sub(r"^\s*(?:the|my|a)\s+", "", " ".join(words.split()), flags=re.I).strip(" ,.")
        if not words:
            raise ActionError("Say what to play.")
        auth = {"Authorization": f"Bearer {self.token()}"}
        status, found = fetch_json(f"{self.api}/search?" + urlencode({"q": words, "type": kind, "limit": 1}),
                                   headers=auth)
        if status != 200:
            raise ActionError(f"Spotify search returned HTTP {status}.")
        items = [i for i in ((found or {}).get(kind + "s") or {}).get("items") or [] if i and i.get("uri")]
        if not items:
            raise ActionError(f"Spotify found no {kind} for {words}.")
        item = items[0]
        body = {"context_uri": item["uri"]} if kind == "playlist" else {"uris": [item["uri"]]}
        status, _ = fetch_json(f"{self.api}/me/player/play", method="PUT", headers=auth | {
            "Content-Type": "application/json"}, body=json.dumps(body).encode())
        self.check(status)
        artists = ", ".join(a["name"] for a in item.get("artists") or [] if a.get("name"))
        return f"Playing {item.get('name') or words}" + (f" by {artists}" if artists else "") + " on Spotify."

    def check(self, status):
        if status == 404:
            raise ActionError("Spotify has no active device. Start Spotify on a speaker or phone first.")
        if status == 403:
            raise ActionError("Spotify refused playback control (Premium is required).")
        if status not in {200, 202, 204}:
            raise ActionError(f"Spotify returned HTTP {status}.")

    def control(self, action, value=None):
        method, path = self.PATHS.get(action, ("PUT", "/me/player/volume"))
        if action == "media_volume":
            path += "?" + urlencode({"volume_percent": value})
        status, _ = fetch_json(self.api + path, method=method, headers={"Authorization": f"Bearer {self.token()}"},
                               body=b"" if method in {"PUT", "POST"} else None)
        self.check(status)


# ---------- The owner ----------
class Devices:
    def __init__(self, path=None, output=None, weather=None, media=None, clock=time):
        if path:  # a new deployment's data directory may not exist yet (as jobs.initialize does)
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path or ":memory:", timeout=5, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = RLock()  # one owner: an operation ID is checked and executed atomically
        self.shown = None
        with self.lock, self.db:
            if path:
                self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)
        self.output = output or make_output()
        self.weather = weather or Weather()
        self.media = media or Spotify()
        self.clock = clock
        self.state = {"on": False, "color": "white", "brightness": 100} | self.load_state()
        if self.state["on"] and self.output.available:
            self.apply_light(self.state)
        self.events = []  # (at, kind, text): fired timers and alarms for the dashboard
        self.missed = self.recover()

    @property
    def backend(self):
        return self.output.target if self.output.available else f"{self.output.target} (unavailable)"

    def load_state(self):
        rows = self.db.execute("SELECT key, value FROM device_state").fetchall()
        return {row["key"]: json.loads(row["value"]) for row in rows}

    def recover(self):
        """Timers and alarms that came due while Swift was stopped are reported, not silently dropped."""
        now = self.clock()
        with self.lock, self.db:
            rows = self.db.execute("SELECT * FROM device_schedules WHERE status='active' AND due_at<?", (now,)).fetchall()
            self.db.execute("UPDATE device_schedules SET status='missed', finished_at=? WHERE status='active' AND due_at<?",
                            (now, now))
        return [dict(row) for row in rows]

    # ----- receipts -----
    def receipt(self, operation_id, action, value, status, summary):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO device_actions VALUES (?,?,?,?,?,?,?)",
                            (operation_id, self.clock(), action, None if value is None else str(value), status,
                             summary, self.backend))
        return {"operation_id": operation_id, "action": action, "status": status, "summary": summary,
                "backend": self.backend}

    def previous(self, operation_id):
        row = self.db.execute("SELECT * FROM device_actions WHERE operation_id=?", (operation_id,)).fetchone()
        return dict(row) if row else None

    # ----- light and display -----
    def apply_light(self, state):
        rgb = COLORS[state["color"]] if state["on"] else (0, 0, 0)
        scale = state["brightness"] / 100
        self.output.led(tuple(c * scale for c in rgb))
        with self.lock, self.db:
            self.db.executemany("INSERT OR REPLACE INTO device_state VALUES (?,?)",
                                [(k, json.dumps(v)) for k, v in state.items()])
        self.state = state

    def light_text(self):
        sim = " (simulated)" if self.output.target == "simulated" else ""
        if not self.state["on"]:
            return f"The light is off{sim}."
        return f"The light is on, {self.state['color']} at {self.state['brightness']}% brightness{sim}."

    def render(self):
        """Show the nearest active timer as MM:SS (or an alarm as HH:MM) on the display."""
        row = self.db.execute("SELECT * FROM device_schedules WHERE status='active' ORDER BY due_at LIMIT 1").fetchone()
        if row is None:
            digits, colon = "    ", False
        elif row["kind"] == "timer":
            left = max(0, math.ceil(row["due_at"] - self.clock()))
            digits, colon = (f"{min(left // 60, 99):02d}{left % 60:02d}" if left < 6000 else f"{left // 3600:02d}{left % 3600 // 60:02d}"), True
        else:
            digits, colon = datetime.fromtimestamp(row["due_at"]).strftime("%H%M"), True
        self.show(digits, colon)

    def show(self, digits, colon):
        if self.shown != (digits, colon):  # each Pi write is a real TM1637 transfer
            self.output.display(digits, colon)
            self.shown = (digits, colon)

    def tick(self):
        """Fire due schedules (display 0000, light flashes on the Pi) and refresh the countdown."""
        now = self.clock()
        with self.lock, self.db:
            due = self.db.execute("SELECT * FROM device_schedules WHERE status='active' AND due_at<=?", (now,)).fetchall()
            self.db.execute("UPDATE device_schedules SET status='done', finished_at=? WHERE status='active' AND due_at<=?",
                            (now, now))
        for row in due:
            self.events.append((now, row["kind"], f"Your {row['label']} {row['kind']} is done."
                                if row["kind"] == "timer" else f"Alarm: {row['label']}."))
            self.events = self.events[-20:]
        try:
            with self.lock:
                if due:
                    self.show("0000", True)
                elif not self.shown or self.shown[0] != "0000" or self.events and now - self.events[-1][0] > 10:
                    self.render()  # a finished timer shows 0000 for ten seconds
        except (ActionError, OSError):
            pass
        return [dict(row) for row in due]

    async def run_clock(self, on_tick=None):
        while True:
            # Cancelling asyncio.to_thread() does not stop its worker thread.  Keep
            # the owner/database alive until an in-flight tick has actually ended.
            tick = asyncio.create_task(asyncio.to_thread(self.tick))
            try:
                due = await asyncio.shield(tick)
            except asyncio.CancelledError:
                await asyncio.gather(tick, return_exceptions=True)
                raise
            if on_tick is not None:
                await on_tick(due)
            await asyncio.sleep(0.5)

    # ----- the action entry point -----
    def run(self, operation_id, action, value=None):
        """Execute one action at most once per operation ID and return its durable receipt."""
        if action not in ACTIONS or action in CONSEQUENTIAL:
            raise ActionError("That action isn't available here.")
        with self.lock:
            if previous := self.previous(operation_id):
                return previous | {"repeated": True}
            try:
                status, summary = "done", self.perform(action, (value or "").strip())
            except ActionError as error:
                status, summary = "failed", str(error)
            except Exception as error:  # a hardware or service fault is a failed receipt, never a crash
                status, summary = "failed", f"The action failed ({type(error).__name__})."
            return self.receipt(operation_id, action, value, status, summary)

    def perform(self, action, value):
        now = self.clock()
        if action == "light_status":
            if not self.output.available:
                raise ActionError("The Pi light is unavailable.")
            return self.light_text()
        if action in {"light_on", "light_off", "set_color", "set_brightness"}:
            state = self.state.copy()
            if action == "set_color":
                color = value.casefold().removesuffix(" light").strip()
                if color not in COLORS:
                    raise ActionError(f"I can't make the light {value or 'that colour'}. Try {', '.join(list(COLORS)[:6])}.")
                state.update(color=color, on=True)
            elif action == "set_brightness":
                match = re.search(r"\d{1,3}", value)
                if not match or not 0 <= int(match[0]) <= 100:
                    raise ActionError("Give a brightness from 0 to 100 percent.")
                state.update(brightness=int(match[0]), on=int(match[0]) > 0)
            else:
                state["on"] = action == "light_on"
            self.apply_light(state)
            return self.light_text()
        if action == "set_timer":
            seconds = duration(value)
            label = spoken_duration(seconds)
            self.schedule("timer", label, now + seconds)
            return f"Timer set for {label}."
        if action == "set_alarm":
            target = clock_time(value, datetime.fromtimestamp(now))
            label = target.strftime("%-I:%M %p")
            self.schedule("alarm", label, target.timestamp())
            day = "tomorrow" if target.date() > datetime.fromtimestamp(now).date() else "today"
            return f"Alarm set for {label} {day}."
        if action == "cancel_schedule":
            return self.cancel_schedule(value)
        if action == "list_schedules":
            rows = self.schedules()
            if not rows:
                return "You have no timers or alarms."
            return "; ".join(f"{r['label']} {r['kind']}" + (f", {spoken_duration(left(r['due_at'] - now))} left"
                             if r["kind"] == "timer" else "") for r in rows) + "."
        if action == "create_reminder":
            text = re.sub(r"^(?:to|that)\s+", "", value).strip().rstrip(".")
            if not 2 <= len(text) <= 200:
                raise ActionError("Tell me what to remind you about.")
            with self.lock, self.db:
                self.db.execute("INSERT INTO device_reminders VALUES (?,?,?,?,?)",
                                (uuid.uuid4().hex[:12], text, None, "open", now))
            return f"I'll remember: {text}."
        if action == "list_reminders":
            rows = self.reminders()
            return ("Your reminders: " + "; ".join(r["text"] for r in rows) + ".") if rows else "You have no reminders."
        if action == "get_weather":
            return self.weather.current(value)
        if action.startswith("media_"):
            if action == "media_volume":
                match = re.search(r"\d{1,3}", value)
                if not match or int(match[0]) > 100:
                    raise ActionError("Give a volume from 0 to 100 percent.")
                value = match[0]
            if not self.media.configured:
                raise ActionError("Music control isn't configured on this Swift (Spotify credentials are missing).")
            wanted = re.sub(r"^(?:some\s+|the\s+)?music$", "", (value or "").strip(), flags=re.I)
            if action == "media_play" and wanted:
                return self.media.play(wanted)
            self.media.control(action, value)
            return {"media_play": "Playing.", "media_pause": "Paused.", "media_next": "Skipped to the next track.",
                    "media_previous": "Back to the previous track."}.get(action, f"Volume set to {value}%.")
        raise ActionError("That action isn't available here.")

    def schedule(self, kind, label, due_at):
        with self.lock, self.db:
            if self.db.execute("SELECT count(*) FROM device_schedules WHERE status='active'").fetchone()[0] >= 10:
                raise ActionError("You already have 10 timers and alarms; cancel one first.")
            self.db.execute("INSERT INTO device_schedules VALUES (?,?,?,?,?,?,NULL)",
                            (uuid.uuid4().hex[:12], kind, label, due_at, "active", self.clock()))
        self.render()

    def cancel_schedule(self, value=""):
        rows = self.schedules()
        wanted = duration_words(value)
        kind = "alarm" if "alarm" in wanted else "timer" if "timer" in wanted else None
        matching = [r for r in rows if (kind is None or r["kind"] == kind)
                    and (not re.search(r"\d", wanted) or duration_words(r["label"]) in wanted or wanted in duration_words(r["label"])
                         or r["id"] == value)]
        if not matching:
            raise ActionError("There's no matching timer or alarm to cancel.")
        if len(matching) > 1 and not value:
            matching = matching[-1:]  # "cancel the timer": the most recently set one
        elif len(matching) > 1:
            raise ActionError(f"Which one? {', '.join(r['label'] + ' ' + r['kind'] for r in matching)}.")
        with self.lock, self.db:
            self.db.execute("UPDATE device_schedules SET status='cancelled', finished_at=? WHERE id=?",
                            (self.clock(), matching[0]["id"]))
        self.render()
        return f"Cancelled the {matching[0]['label']} {matching[0]['kind']}."

    def schedules(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM device_schedules WHERE status='active' ORDER BY created_at").fetchall()]

    def reminders(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM device_reminders WHERE status='open' ORDER BY created_at").fetchall()]

    def snapshot(self):
        with self.lock:
            return self._snapshot()

    def _snapshot(self):
        now = self.clock()
        recent = self.db.execute("SELECT * FROM device_actions ORDER BY at DESC LIMIT 8").fetchall()
        return {"backend": self.backend, "light": dict(self.state), "light_text": self.light_text(),
                "display": getattr(self.output, "digits", None),
                "schedules": [{**r, "left_s": max(0, round(r["due_at"] - now))} for r in self.schedules()],
                "missed": [{"kind": m["kind"], "label": m["label"]} for m in self.missed],
                "reminders": [{"id": r["id"], "text": r["text"]} for r in self.reminders()],
                "fired": [{"at": at, "kind": kind, "text": text} for at, kind, text in self.events[-5:]],
                "media": {"provider": "Spotify", "configured": self.media.configured},
                "phone": {"configured": False, "note": "Calls and messages were experimental in ME3 and are not set up."},
                "weather": {"provider": "Open-Meteo", "default_location": self.weather.default or None},
                "recent": [dict(r) for r in recent]}

    def close(self):
        self.output.close()
        self.db.close()


# ---------- Deterministic fast commands (no model call), as in ME3 ----------
FAST = [
    (r"^(?:please\s+)?(?:turn|switch)\s+(on|off)\s+the\s+(?:light|lamp)s?$|^(?:turn|switch)\s+the\s+(?:light|lamp)s?\s+(on|off)$",
     lambda m: ("light_on" if (m[1] or m[2]).casefold() == "on" else "light_off", None)),
    (r"^(?:is the (?:light|lamp) (?:on|off)|(?:what is|what's|show)(?: the)? (?:light|lamp) status)$",
     lambda m: ("light_status", None)),
    (r"^(?:set|make|change|turn)\s+the\s+(?:light|lamp)s?\s+(?:to\s+)?([a-z ]+)$", lambda m: ("set_color", m[1])),
    (r"^(?:set\s+)?(?:the\s+)?brightness\s+(?:to\s+)?(\d{1,3})\s*(?:%|percent)?$", lambda m: ("set_brightness", m[1])),
    (r"^(?:cancel|stop|delete)\s+(?:the|my)\s+(.*(?:timer|alarm))$", lambda m: ("cancel_schedule", m[1])),
    (r"^(?:set|start)\s+(?:a\s+)?timer\s+for\s+(.+)$|^((?:\d+|a|an|one|two|three|five|ten|fifteen|twenty|thirty)\s+(?:hours?|minutes?|seconds?))\s+timer$",
     lambda m: ("set_timer", m[1] or m[2])),
    (r"^(?:set|wake me up at|set an alarm (?:for|at))\s*(?:an\s+)?(?:alarm\s+(?:for|at)\s+)?(\d{1,2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?)$",
     lambda m: ("set_alarm", m[1])),
    (r"^(?:what|which)\s+(?:timers|alarms)(?:\s+(?:do i have|are set))?$|^list\s+(?:my\s+)?(?:timers|alarms)$",
     lambda m: ("list_schedules", None)),
    (r"^remind me\s+(?:to|that)\s+(.+)$", lambda m: ("create_reminder", m[1])),
    (r"^(?:what are my|list my|show my)\s+reminders$", lambda m: ("list_reminders", None)),
    (r"^(?:what's|what is|how's|how is)\s+the\s+weather(?:\s+(?:in|at)\s+(.+?))?(?:\s+(?:today|now))?$",
     lambda m: ("get_weather", m[1])),
    (r"^(?:pause|stop)\s+(?:the\s+)?music$", lambda m: ("media_pause", None)),
    (r"^(?:play|resume)\s+(?:the\s+)?music$", lambda m: ("media_play", None)),
    (r"^play\s+((?:the\s+)?(?:song|track|playlist)\s+.+|.+\s+on\s+spotify|.+\s+by\s+.+)$", lambda m: ("media_play", m[1])),
    (r"^(?:next|skip)\s+(?:song|track)$|^skip\s+(?:this\s+)?(?:song|track)$", lambda m: ("media_next", None)),
    (r"^previous\s+(?:song|track)$", lambda m: ("media_previous", None)),
    (r"^(?:set\s+)?(?:the\s+)?(?:music\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*(?:%|percent)?$", lambda m: ("media_volume", m[1])),
]


# "Can you switch it to red?", "Switch the LED to red please". "it" counts only with a colour the light can show.
COLOR_REQUEST = re.compile(
    r"^(?:(?:please|okay|ok|now|can you|could you|would you|will you)[\s,]+)*(?:set|make|change|turn|switch)\s+"
    r"(?:it|(?:the\s+|my\s+)?(?:light|lamp|led)(?:'?s)?(?:\s+colou?r)?)\s+(?:(?:to|into)\s+)?(?:the\s+colou?r\s+)?"
    rf"({'|'.join(sorted(COLORS, key=len, reverse=True))})(?:\s+(?:colou?r|light))?(?:,?\s+(?:please|now|for me))*$", re.I)


def fast_command(text):
    clean = re.sub(r"^(?:hey\s+swift[,!.]?\s*)", "", " ".join(text.split()), flags=re.IGNORECASE).rstrip(" .!?")
    if match := COLOR_REQUEST.match(clean):
        return "set_color", match[1]
    clean = re.sub(r"^(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?(?=(?:turn|switch)\s+(?:on|off|the\s+(?:light|lamp)))",
                   "", clean, flags=re.IGNORECASE)
    for pattern, build in FAST:  # values keep the user's own casing (reminder text, place names)
        if match := re.fullmatch(pattern, clean, re.IGNORECASE):
            return build(match)
    return None
