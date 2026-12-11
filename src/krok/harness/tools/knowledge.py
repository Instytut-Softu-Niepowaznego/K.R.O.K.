"""Narzędzia doradcy (#13): ostatnie zdarzenia z dziennika w bazie i reguły z konfiguracji."""

import json
from collections import Counter
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from krok.db import read_dataset
from krok.db.schema import event_log

from .base import Tool
from .environment import database, find

TEXT_CHARS = 160  # treść i opis błędu zdarzenia, żeby lista zmieściła się w kontekście małego modelu


# --- get_recent_events ---

class EventsInput(BaseModel):
  limit: int = Field(5, ge=1, le=20, description="ile ostatnich zdarzeń zwrócić")
  status: Literal["applied", "rejected", "duplicate"] | None = Field(None, description="tylko zdarzenia o tym statusie")
  type: str | None = Field(None, description="tylko zdarzenia tego typu, np. roomUnavailable")


def _short(text: str | None) -> str | None:
  return text if text is None or len(text) <= TEXT_CHARS else text[:TEXT_CHARS] + "…"


def _payload(raw: str) -> str | None:
  """Skrócona treść zdarzenia z surowej linii strumienia, bez pustych pól."""
  try:
    payload = json.loads(raw).get("payload")
  except (ValueError, AttributeError):
    return None
  if isinstance(payload, dict):
    payload = {k: v for k, v in payload.items() if v is not None}
  return _short(json.dumps(payload, ensure_ascii=False))


def _events(args: EventsInput) -> dict:
  with database() as engine, engine.connect() as conn:
    rows = list(conn.execute(select(event_log).order_by(event_log.c.seq)).mappings())
  picked = [r for r in rows if args.status in (None, r["status"]) and args.type in (None, r["type"])]
  return {
    "total": len(rows),
    "byStatus": dict(Counter(r["status"] for r in rows)),
    "byType": dict(Counter(r["type"] for r in rows if r["status"] == "applied")),
    "matching": len(picked),
    # Od najnowszego w kolejności dopisania do dziennika: odrzucone linie nie muszą mieć poprawnego timestamp.
    "events": [{"id": r["eventId"], "timestamp": r["timestamp"], "type": r["type"], "status": r["status"],
                "problem": r["kind"], "message": _short(r["message"]), "payload": _payload(r["raw"])}
               for r in reversed(picked[-args.limit:])],
  }


get_recent_events = Tool(
  "get_recent_events",
  "Ostatnie zdarzenia z otoczenia zapisane w bazie (niedostępne sale, nieobecności, nowe grupy i przedmioty, wyjątki "
  "kalendarza), od najnowszego, z informacją, czy zostały zastosowane czy odrzucone i dlaczego.", EventsInput, _events)


# --- get_rules ---

class RulesInput(BaseModel):
  rule_id: str | None = Field(None, description="jedna reguła z parametrami, np. czas-przejscia; bez niego lista wszystkich")


def _rule(rule) -> dict:
  return rule.model_dump(mode="json", by_alias=True, exclude_none=True)


def _rules(args: RulesInput) -> dict:
  with database() as engine:
    config = read_dataset(engine).config
  if args.rule_id:
    return _rule(find({r.id: r for r in config.rules}, args.rule_id, "reguły"))
  grid = config.time_grid
  return {
    "hard": [r.id + ("" if r.enabled else " (wyłączona)") for r in config.rules if r.kind == "hard"],
    "soft": [{"id": r.id, "weight": r.weight, "enabled": r.enabled} for r in config.rules if r.kind == "soft"],
    "breaks": grid.breaks.model_dump(mode="json", by_alias=True, exclude_none=True),
    "walkingSpeedKmh": config.walking_speed_kmh, "routeFactor": config.route_factor,
    "note": "Reguły twarde musi spełnić każdy plan. Miękkie są karane w funkcji celu: waga × wartość. "
            "Szczegóły i parametry jednej reguły: rule_id.",
  }


get_rules = Tool(
  "get_rules",
  "Zasady układania z konfiguracji w bazie: reguły twarde i miękkie z wagami, przerwy, prędkość marszu. "
  "Z rule_id: jedna reguła z parametrami i wartością docelową.", RulesInput, _rules)
