"""The switch for keeping the full text of requests in the request log. Needs the database; without it: 503."""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import request_log

router = APIRouter()
UNAVAILABLE = "The database is not available"


class RequestLogSettings(BaseModel):
    keep_request_text: bool


@router.get("/api/request-log/settings")
async def request_log_settings():
    keep = await asyncio.to_thread(request_log.get_keep_text)
    if keep is None:
        raise HTTPException(503, UNAVAILABLE)
    return {"keep_request_text": keep, "retention_days": request_log.RETENTION_DAYS}


@router.put("/api/request-log/settings")
async def request_log_settings_save(body: RequestLogSettings):
    """keep_request_text: store the full sentence of each request (off by default; only a short hash is kept)."""
    if not await asyncio.to_thread(request_log.set_keep_text, body.keep_request_text):
        raise HTTPException(503, UNAVAILABLE)
    return {"keep_request_text": body.keep_request_text, "retention_days": request_log.RETENTION_DAYS}
