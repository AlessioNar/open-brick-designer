"""The model that reads quick changes, saved in LiteLLM's `model_list` shape:

    {"id": "...", "model_name": "Claude Haiku 5.5",
     "litellm_params": {"model": "anthropic/claude-haiku-5-5", "api_key": "os.environ/ANTHROPIC_API_KEY"}}

Stored in CONFIG_DIR/models.json (0600), never under /data, which scripts can read.
"""
from __future__ import annotations

import json
import os
import threading
import uuid
from typing import Optional

import settings
import model_catalog
import environment_config

SECRET_MARKERS = ("key", "secret", "token", "password", "credential")
MASK_PREFIX = "••••"
_lock = threading.Lock()


def _path():
    return settings.CONFIG_DIR / "models.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text())
    except FileNotFoundError:
        data = {}
    data.setdefault("models", [])
    data.setdefault("default_id", None)
    data.setdefault("understanding_id", None)
    return data


def _map_env_refs(value, resolve):
    """Copy of a params structure with every "os.environ/NAME" replaced by resolve(NAME)."""
    if isinstance(value, dict):
        return {k: _map_env_refs(v, resolve) for k, v in value.items()}
    if isinstance(value, list):
        return [_map_env_refs(v, resolve) for v in value]
    if isinstance(value, str) and value.startswith("os.environ/"):
        return resolve(value.split("/", 1)[1])
    return value


def _save(data: dict) -> None:
    settings.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(settings.CONFIG_DIR, 0o700)
    tmp = _path().with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, _path())


def is_secret(name: str) -> bool:
    return any(marker in name.lower() for marker in SECRET_MARKERS)


def mask_secrets(value, secret=False):
    if isinstance(value, dict):
        return {k: mask_secrets(v, secret or is_secret(k) or k.lower() in ("authorization", "extra_headers")) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_secrets(v, secret) for v in value]
    if not secret or not isinstance(value, str) or not value or value.startswith("os.environ/"):
        return value
    return MASK_PREFIX


def get(entry_id: str) -> Optional[dict]:
    return next((m for m in _load()["models"] if m["id"] == entry_id), None)


def public(entry: dict) -> dict:
    """An entry as the UI may see it: secrets masked."""
    return {"id": entry["id"], "model_name": entry["model_name"], "litellm_params": mask_secrets(entry["litellm_params"])}


def list_entries() -> list[dict]:
    """The saved models that can make a forced tool call."""
    return [e for e in _load()["models"] if model_catalog.profile(e["litellm_params"].get("model", ""))["tools"] is True]


def create(model: str, name: str, api_key: str) -> dict:
    """Save a model. `api_key` is a reference to a saved variable (os.environ/NAME), never the key itself."""
    if not api_key.startswith("os.environ/"):
        raise ValueError("Save the key in Settings and refer to it as os.environ/NAME")
    if model_catalog.profile(model)["tools"] is not True:
        raise ValueError("Choose a model with verified tool calling")
    with _lock:
        data = _load()
        entry = {"id": uuid.uuid4().hex[:12], "model_name": name.strip() or model, "litellm_params": {"model": model, "api_key": api_key}}
        data["models"].append(entry)
        _save(data)
        return entry


def current() -> Optional[dict]:
    """The model that reads quick changes: the one chosen in Settings, else Haiku 5.5, else the default of earlier versions, else the first."""
    data, entries = _load(), list_entries()
    haiku = next((e["id"] for e in entries if e["litellm_params"]["model"] == "anthropic/claude-haiku-5-5"), None)
    return next((e for wanted in (data["understanding_id"], haiku, data["default_id"]) for e in entries if e["id"] == wanted), entries[0] if entries else None)


def choose(entry_id: Optional[str]) -> None:
    with _lock:
        data = _load()
        if not any(m["id"] == entry_id for m in data["models"]):
            raise ValueError("Unknown model")
        data["understanding_id"] = entry_id
        _save(data)


def resolve_params(entry: dict) -> dict:
    """The parameters for litellm.acompletion, with every "os.environ/NAME" replaced. ValueError when one is not set."""
    environment = environment_config.snapshot()

    def resolve(name):
        if not environment.get(name, "").strip():
            raise ValueError(f"Environment variable {name} is not set or is empty")
        return environment[name]

    params = _map_env_refs(entry["litellm_params"], resolve)
    if params["model"].startswith("openai/gpt-") and not params.get("api_base"):
        params["model"] = params["model"].replace("openai/", "openai/responses/", 1)      # GPT-6 function calling requires Responses
    return params
