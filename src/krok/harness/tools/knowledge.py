"""Narzędzia doradcy (#13): ostatnie zdarzenia z dziennika w bazie i reguły z konfiguracji."""

import json
from collections import Counter
from typing import Literal

from pydantic import Field
from sqlalchemy import select

from krok.db.schema import event_log, read_document
from krok.model import Config

from .base import Tool
from .environment import Args, database, find, short

EVENT_CHARS = 100  # na zdarzenie: komunikat i treść, żeby `limit` zdarzeń zmieścił się w kontekście małego modelu


# --- get_recent_events ---

class EventsInput(Args):
  limit: int = Field(5, ge=1, le=6, description="ile ostatnich zdarzeń zwrócić")
  status: Literal["applied", "rejected", "duplicate"] | None = Field(None, description="tylko zdarzenia o tym statusie")
  type: str | None = Field(None, description="tylko zdarzenia tego typu, np. roomUnavailable")


def _payload(raw: str):
  """Treść zdarzenia z surowej linii strumienia, bez pustych pól. Za długa (np. cała nowa grupa) jest ucinana do tekstu."""
  try:
    payload = json.loads(raw).get("payload")
  except (ValueError, AttributeError):
    return None
  if payload is None:
    return None
  if isinstance(payload, dict):
    payload = {k: v for k, v in payload.items() if v is not None}
  text = json.dumps(payload, ensure_ascii=False)
  return payload if len(text) <= EVENT_CHARS else short(text, EVENT_CHARS)


def _events(args: EventsInput) -> dict:
  with database() as engine, engine.connect() as conn:
    rows = list(conn.execute(select(event_log).order_by(event_log.c.seq)).mappings())
  picked = [r for r in rows if args.status in (None, r["status"]) and args.type in (None, r["type"])]
  return {
    "total": len(rows),
    "byStatus": dict(Counter(r["status"] for r in rows)),
    "appliedByType": dict(Counter(r["type"] for r in rows if r["status"] == "applied")),
    "matching": len(picked),
    # Od najnowszego w kolejności dopisania do dziennika: odrzucone linie nie muszą mieć poprawnego timestamp.
    "events": [{k: v for k, v in {"id": r["eventId"], "timestamp": r["timestamp"], "type": r["type"], "status": r["status"],
                                  "problem": r["kind"], "message": short(r["message"], EVENT_CHARS), "payload": _payload(r["raw"])}.items()
                if v is not None} for r in reversed(picked[-args.limit:])],
  }


get_recent_events = Tool(
  "get_recent_events",
  "Ostatnie zdarzenia z otoczenia zapisane w bazie (niedostępne sale, nieobecności, nowe grupy i przedmioty, wyjątki "
  "kalendarza), od najnowszego, z informacją, czy zostały zastosowane czy odrzucone i dlaczego.", EventsInput, _events)


# --- get_rules ---

class RulesInput(Args):
  rule_id: str | None = Field(None, description="jedna reguła z parametrami, np. czas-przejscia; bez niego lista wszystkich")


def _rule(rule) -> dict:
  return rule.model_dump(mode="json", by_alias=True, exclude_none=True)


def _rules(args: RulesInput) -> dict:
  with database() as engine, engine.connect() as conn:
    config = Config.model_validate(read_document(conn, "config"))
  if args.rule_id:
    return _rule(find({r.id: r for r in config.rules}, args.rule_id, "reguły"))
  grid = config.time_grid
  return {
    "hard": [r.id for r in config.rules if r.kind == "hard" and r.enabled],
    "disabledHard": [r.id for r in config.rules if r.kind == "hard" and not r.enabled],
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
