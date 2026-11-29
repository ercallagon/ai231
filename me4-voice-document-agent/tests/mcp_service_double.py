"""A small standards MCP server standing in for a smart-home service (Home Assistant's tool names), over stdio or,
with --http PORT, streamable HTTP that requires a bearer token. State is a JSON file so tests can read it back."""

import json
import os
import sys

from fastmcp import FastMCP

STATE = os.environ.get("HOME_DOUBLE_STATE", "home-state.json")
server = FastMCP("home-double")


def read():
    try:
        with open(STATE) as handle:
            return json.load(handle)
    except FileNotFoundError:
        return {"kitchen light": "off", "living room lamp": "on"}


def write(state):
    with open(STATE, "w") as handle:
        json.dump(state, handle)


@server.tool
def HassTurnOn(name: str) -> str:
    """Turns on a device or entity by name."""
    state = read()
    if name not in state:
        raise ValueError(f"No device named {name}")
    state[name] = "on"
    write(state)
    return json.dumps({"success": True, "targets": [name]})


@server.tool
def GetLiveContext() -> str:
    """Current state of every exposed device."""
    return json.dumps(read())


@server.tool
def HassFactoryReset() -> str:
    """Not allowlisted: must never be offered."""
    return "reset"


if __name__ == "__main__":
    if "--http" in sys.argv:
        from starlette.middleware import Middleware
        from starlette.responses import JSONResponse

        class RequireToken:
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                headers = dict(scope.get("headers") or [])
                if scope["type"] == "http" and headers.get(b"authorization") != f"Bearer {os.environ['HOME_DOUBLE_TOKEN']}".encode():
                    return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return await self.app(scope, receive, send)

        server.run(transport="http", host="127.0.0.1", port=int(sys.argv[sys.argv.index("--http") + 1]),
                   middleware=[Middleware(RequireToken)], show_banner=False)
    else:
        server.run(show_banner=False)
