"""The provider key check. Every provider call is mocked."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import environment_config
import main
import provider_errors

SECRET = "sk-ant-SECRET"


@pytest.fixture(autouse=True)
def clean_registry():
    provider_errors._rejected.clear()
    yield
    provider_errors._rejected.clear()


def answer(code):
    async def get(self, url, headers=None):
        if code is None:
            raise httpx.ConnectError("boom " + SECRET)
        return httpx.Response(code, json={"data": []}, request=httpx.Request("GET", url))
    return get


def test_provider_test_reports_rejected_unreachable_and_ok(monkeypatch):
    monkeypatch.setattr(environment_config, "snapshot", lambda: {"ANTHROPIC_API_KEY": SECRET})
    client = TestClient(main.app)
    monkeypatch.setattr(httpx.AsyncClient, "get", answer(401))
    r = client.post("/api/llm-providers/anthropic/test").json()
    assert r["status"] == "rejected" and "Key rejected by Anthropic" in r["error"] and SECRET not in json.dumps(r)
    assert client.get("/api/llm-providers/keys").json()["rejected"] == ["anthropic"]
    monkeypatch.setattr(httpx.AsyncClient, "get", answer(None))
    r = client.post("/api/llm-providers/anthropic/test").json()
    assert r["status"] == "unreachable" and "saved but not checked" in r["error"] and SECRET not in json.dumps(r)
    assert client.get("/api/llm-providers/keys").json()["rejected"] == ["anthropic"]   # unreachable does not clear it
    monkeypatch.setattr(httpx.AsyncClient, "get", answer(500))
    assert client.post("/api/llm-providers/anthropic/test").json()["status"] == "error"
    monkeypatch.setattr(httpx.AsyncClient, "get", answer(200))
    assert client.post("/api/llm-providers/anthropic/test").json()["status"] == "ok"
    assert client.get("/api/llm-providers/keys").json()["rejected"] == []


def test_rejected_flag_clears_when_the_key_changes(monkeypatch):
    env = {"OPENAI_API_KEY": "old"}
    monkeypatch.setattr(environment_config, "snapshot", lambda: env)
    provider_errors.record("openai", "old", True)
    assert provider_errors.rejected_providers() == ["openai"]
    env["OPENAI_API_KEY"] = "new"
    assert provider_errors.rejected_providers() == []
