"""Optional MCP services (for example Home Assistant's official MCP server) for the conversation agent.

Swift's own tools stay local and deterministic: documents, tables, arithmetic, its light, timers, reminders, weather,
Spotify and tasks. A service listed in a private JSON file adds what Swift does not do itself, through the standard
Model Context Protocol (streamable HTTP or stdio), without new code per service:

    {"services": [{"name": "home", "label": "Home Assistant",
                   "url": "http://homeassistant.local:8123/api/mcp", "credential": "ME4_HOME_ASSISTANT_TOKEN",
                   "allow": ["HassTurnOn", "HassTurnOff", "HassLightSet", "GetLiveContext"],
                   "actions": ["HassTurnOn", "HassTurnOff", "HassLightSet"],
                   "words": ["light", "lamp", "switch", "fan", "heating", "thermostat", "blinds", "lock", "room"],
                   "about": "lights, switches, climate and other devices in the home"}]}

- The file names a credential's environment variable, never its value (systemd loads it from a mode-600 file).
- Only allowlisted tools are offered ("*" allows all the server lists). A tool in "actions" changes something:
  Swift reports it from the call's own outcome, and it never runs after the user interrupts.
- A request is offered a service's tools only when its words match the service's words (no words: always), so
  schemas stay small.
- A service that is missing, slow or failing never stops Swift from starting; status names the error type only.
- Arguments pass Swift's private-detail guard, as web and GitHub queries do: document text never leaves the Pi
  through a service.
"""

import asyncio
import json
import os
from pathlib import Path
import re

CALL_TIMEOUT_S, CONNECT_TIMEOUT_S, MAX_TEXT = 20, 15, 4000
NAME = re.compile(r"^[a-z][a-z0-9_]{0,19}$")
DEFAULT_CONFIG = Path.home() / "ai231" / "me4-voice-document-agent" / "var" / "config" / "mcp-services.json"


class ConfigError(ValueError):
    pass


def load(path=None, environ=None):
    """The configured services, validated; an absent file means none."""
    environ = os.environ if environ is None else environ
    path = Path(environ.get("ME4_MCP_SERVICES") or path or DEFAULT_CONFIG)
    if not path.is_file():
        return []
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ConfigError(f"{path.name} is not valid JSON ({type(error).__name__})") from None
    services = []
    for entry in (value or {}).get("services") or []:
        name = str(entry.get("name", ""))
        if not NAME.fullmatch(name) or any(s["name"] == name for s in services):
            raise ConfigError(f"service name {name!r} must be unique lowercase letters, digits or _")
        url, command = entry.get("url"), entry.get("command")
        if bool(url) == bool(command):
            raise ConfigError(f"{name}: give either url (streamable HTTP) or command (stdio)")
        if url and not re.match(r"^https?://", str(url)):
            raise ConfigError(f"{name}: url must be http(s)")
        if command and not (isinstance(command, list) and command and all(isinstance(c, str) for c in command)):
            raise ConfigError(f"{name}: command is a list of strings")
        credential = entry.get("credential")
        if credential is not None and not re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", str(credential)):
            raise ConfigError(f"{name}: credential is the name of an environment variable")
        allow = [str(a) for a in entry.get("allow") or []]
        if not allow:
            raise ConfigError(f"{name}: list the tools to allow (or [\"*\"])")
        services.append({"name": name, "label": str(entry.get("label") or name)[:40], "url": url, "command": command,
                         "credential": credential, "allow": allow, "actions": {str(a) for a in entry.get("actions") or []},
                         "words": [str(w).lower() for w in entry.get("words") or []],
                         "about": str(entry.get("about") or "")[:200]})
    return services


class Service:
    def __init__(self, config, environ=None):
        self.config, self.environ = config, os.environ if environ is None else environ
        self.tools, self.session, self.error = {}, None, None
        self.attempted = asyncio.Event()  # set once the first connection has listed its tools or failed

    @property
    def name(self):
        return self.config["name"]

    def transport(self):
        token = self.environ.get(self.config["credential"], "") if self.config["credential"] else ""
        if self.config["credential"] and not token:
            raise ConfigError(f"{self.config['credential']} is not set")
        if self.config["url"]:
            from fastmcp.client.transports import StreamableHttpTransport

            return StreamableHttpTransport(self.config["url"], headers={"Authorization": f"Bearer {token}"} if token
                                           else None)
        from fastmcp.client.transports import StdioTransport

        env = {"PATH": self.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.environ.get("HOME", "/tmp")}
        if token:
            env[self.config["credential"]] = token
        return StdioTransport(command=self.config["command"][0], args=self.config["command"][1:], env=env)

    def allowed(self, name):
        return "*" in self.config["allow"] or name in self.config["allow"]

    def relevant(self, question):
        words = self.config["words"]
        return not words or not question or any(re.search(rf"\b{re.escape(w)}", question, re.I) for w in words)


class Services:
    """Every configured service, each held open on the dashboard's event loop for its lifetime."""

    def __init__(self, configs, environ=None):
        self.services = {c["name"]: Service(c, environ) for c in configs}
        self.loop, self.config_error = None, None

    @classmethod
    def from_environment(cls):
        try:
            configs = load()
        except ConfigError as error:
            services = cls([])
            services.config_error = str(error)
            return services
        return cls(configs)

    def __bool__(self):
        return bool(self.services)

    async def lifecycle(self, app):
        """aiohttp cleanup context: connect in the background, never delaying startup; close at shutdown."""
        from fastmcp import Client

        self.loop, stop = asyncio.get_running_loop(), asyncio.Event()

        async def hold(service):
            try:
                async with Client(service.transport(), mode="legacy", timeout=CALL_TIMEOUT_S) as client:
                    found = await asyncio.wait_for(client.list_tools(), CONNECT_TIMEOUT_S)
                    service.tools = {t.name: t for t in found if service.allowed(t.name)
                                     and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", t.name)}
                    service.session, service.error = client, None
                    service.attempted.set()
                    await stop.wait()
            except Exception as error:  # a missing optional service never stops Swift; no detail leaves here
                service.error = f"{type(error).__name__}"
            finally:
                service.tools, service.session = {}, None
                service.attempted.set()

        held = [asyncio.create_task(hold(s)) for s in self.services.values()]
        yield
        stop.set()
        await asyncio.gather(*held, return_exceptions=True)

    def names(self):
        return {f"{s.name}__{t}": (s, t) for s in self.services.values() for t in s.tools}

    def schemas(self, question=None):
        return [{"type": "function", "function": {
            "name": f"{s.name}__{name}", "parameters": tool.inputSchema or {"type": "object", "properties": {}},
            "description": f"{s.config['label']}: {(tool.description or name)[:600]}"}}
            for s in self.services.values() if s.relevant(question) for name, tool in s.tools.items()]

    def is_action(self, qualified):
        found = self.names().get(qualified)
        return bool(found) and found[1] in found[0].config["actions"]

    def label(self, qualified):
        found = self.names().get(qualified)
        return found[0].config["label"] if found else qualified

    def call(self, qualified, args):
        """One tool call from an agent worker thread: (ok, text), bounded."""
        service, tool = self.names()[qualified]
        future = asyncio.run_coroutine_threadsafe(
            service.session.call_tool(tool, args, raise_on_error=False), self.loop)
        try:
            result = future.result(CALL_TIMEOUT_S + 5)
        except TimeoutError:
            future.cancel()
            raise
        parts = [getattr(block, "text", "") or "" for block in result.content or []]
        if not any(parts) and result.structured_content is not None:
            parts = [json.dumps(result.structured_content, ensure_ascii=False)]
        text = "\n".join(p for p in parts if p)
        return not result.is_error, text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + " …(truncated)"

    def context(self):
        """What the router may know: each connected service's label and purpose (never tools or secrets)."""
        return [{"service": s.config["label"], "about": s.config["about"]} for s in self.services.values() if s.tools]

    def status(self):
        return {"configured": len(self.services), "error": self.config_error,
                "services": [{"name": s.name, "label": s.config["label"], "connected": bool(s.tools),
                              "tools": sorted(s.tools), "error": s.error,
                              "transport": "http" if s.config["url"] else "stdio"} for s in self.services.values()]}
