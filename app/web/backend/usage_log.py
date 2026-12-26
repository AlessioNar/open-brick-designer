"""The cost history: one `usage_event` row per model call, kept forever. Recording never fails a request (db.best_effort)."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

import db
import settings
from db.models import UsageEvent

KINDS = ("agent", "worker", "understand", "other")


def _build_of(chat_id: Optional[str]) -> Optional[str]:
    """A build's workspace chat is keyed b-<slug> (the chat machinery is reused for builds)."""
    return chat_id[2:] if chat_id and chat_id.startswith("b-") and len(chat_id) > 2 else None


def record(kind: str, usage: Optional[dict], model: Optional[str], *, chat_id: Optional[str] = None,
           message_id: Optional[int] = None, worker_id: Optional[str] = None) -> Optional[int]:
    """Store one call's token counts and cost (usage is a usage.usage_record() dict, optionally with `cost_usd`).

    `cost_usd` missing or None means the model has no known price and is stored as NULL ("unpriced"), the same rule
    as usage.usage_totals. Returns the new row's id, or None when nothing was stored.
    """
    if not usage or kind not in KINDS:
        return None
    cost = usage.get("cost_usd")
    priced = isinstance(cost, (int, float)) and not isinstance(cost, bool)
    event = UsageEvent(kind=kind, chat_id=chat_id, build_id=_build_of(chat_id), message_id=message_id, worker_id=worker_id,
                       model=model, prompt=int(usage.get("prompt") or 0), completion=int(usage.get("completion") or 0),
                       cache_read=int(usage.get("cache_read") or 0), cache_write=int(usage.get("cache_write") or 0),
                       cost_usd=Decimal(str(round(cost, 6))) if priced else None,
                       eur_per_usd=Decimal(str(settings.eur_per_usd())))

    def write(session) -> int:
        session.add(event)
        session.flush()
        return event.id

    return db.best_effort(write, "usage event")
