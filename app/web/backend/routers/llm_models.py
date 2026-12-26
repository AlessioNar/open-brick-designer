"""The model for quick changes, the model catalogue and the providers' keys."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

import environment_config
import llm_config
import model_catalog
import provider_errors
from provider_errors import KEY_CHECKS

router = APIRouter()


@router.get("/api/model-catalog")
def model_catalog_list():
    return {"models": [model_catalog.profile(m["model"]) for m in model_catalog.CATALOG]}


@router.get("/api/llm-models")
def llm_models_list():
    current = llm_config.current()
    return {"models": [llm_config.public(e) for e in llm_config.list_entries()], "current_id": current["id"] if current else None}


class NewModel(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=120)
    api_key: str = Field(max_length=200)


@router.post("/api/llm-models")
def llm_models_create(body: NewModel):
    try:
        return llm_config.public(llm_config.create(body.model.strip(), body.name, body.api_key))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class Choice(BaseModel):
    id: str


@router.put("/api/llm-models/current")
def llm_models_choose(body: Choice):
    try:
        llm_config.choose(body.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"current_id": body.id}


@router.get("/api/llm-providers/keys")
def llm_provider_keys():
    """Which providers have a key set (saved here or inherited); never the key itself."""
    env = environment_config.snapshot()
    return {"keys": {p: bool(env.get(name)) for p, (name, _url, _h) in KEY_CHECKS.items()},
            "rejected": provider_errors.rejected_providers()}


@router.post("/api/llm-providers/{provider}/test")
async def llm_provider_test(provider: str):
    if provider not in KEY_CHECKS:
        raise HTTPException(400, "No free key check exists for this provider")
    name = KEY_CHECKS[provider][0]
    key = environment_config.snapshot().get(name)
    if not key:
        return {"ok": False, "status": "missing", "error": f"No key saved. Paste your {name} first."}
    return await provider_errors.check_key(provider, key)
