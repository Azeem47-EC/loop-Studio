"""Adapter to Loop Studio's budgeted, cancellable provider client."""
from __future__ import annotations

from providers import ModelClient


def make_client(config: dict, cancel, on_usage, factory=ModelClient, on_event=None):
    agent_config = {**config, "roles": {name: {**role, "json_mode": "prompt_json"}
                                        for name, role in config["roles"].items()}}
    client = factory(agent_config, cancel, on_usage)
    if on_event is not None and hasattr(client, "on_event"):
        client.on_event = on_event
    return client


def parse_action(response: object) -> tuple[str, dict, str]:
    if not isinstance(response, dict):
        raise ValueError("Return one JSON tool action")
    action = response.get("tool", response.get("action"))
    args = response.get("args", {})
    if not isinstance(action, str) or not isinstance(args, dict):
        raise ValueError("Tool action and args must be a string and object")
    return action, args, str(response.get("message", response.get("thought", "")))[:200]
