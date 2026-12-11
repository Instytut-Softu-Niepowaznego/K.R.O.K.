"""Narzędzia doradcy (#13): ostatnie zdarzenia z dziennika w bazie i reguły z konfiguracji z opisami z bazy wiedzy (#35)."""

import json
from collections import Counter
from typing import Literal

from pydantic import Field
from sqlalchemy import select

from krok.db.schema import event_log, read_document
from krok.knowledge import FACTS, domain_facts, rules_knowledge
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
  rule_id: str | None = Field(None, description="jedna reguła (np. czas-przejscia) albo fakt (np. siatka-czasu); "
                                                 "bez niego lista reguł i faktów")


def _rules(args: RulesInput) -> dict:
  with database() as engine, engine.connect() as conn:
    config = Config.model_validate(read_document(conn, "config"))
  facts = domain_facts(config)
  if args.rule_id:
    rid = find({r.id: r.id for r in config.rules} | {f: f for f in FACTS}, args.rule_id, "reguły ani faktu")
    out = rules_knowledge(config, rid) if any(r.id == rid for r in config.rules) else {"id": rid}
    if out.get("kind") == "hard":  # bez tego mały model pisze „waga: brak w danych”
      out["weight"] = ("brak: reguła twarda, każdy plan musi ją spełnić" if out["enabled"]
                       else "brak: reguła twarda, teraz wyłączona, więc plan może ją łamać")
    if rid == "siatka-czasu":  # fakt podaje przerwy domyślne, a wyjątki (np. krótsza przerwa po 16:00) są tylko tu
      out["breaks"] = config.time_grid.breaks.model_dump(mode="json", by_alias=True, exclude_none=True)
    if rid in facts:  # np. czas-przejscia to reguła i fakt ze wzorem
      out["fact"] = facts[rid]
    return out
  # Lista bez powtórzeń `kind` przy każdej regule, żeby zmieściła się w kontekście małego modelu.
  listed = rules_knowledge(config)
  return {
    "hard": [{"id": r["id"], "name": r.get("name")} for r in listed["hard"] if r["enabled"]],
    "disabledHard": [{"id": r["id"], "name": r.get("name")} for r in listed["hard"] if not r["enabled"]],
    "soft": [{k: v for k, v in r.items() if k != "kind"} for r in listed["soft"]],
    "objective": facts["funkcja-celu"],
    "facts": {f: FACTS[f].name for f in FACTS if f != "funkcja-celu"},
    "note": "Znaczenie, postać JEŚLI–TO z aktualnymi wartościami i parametry reguły albo treść faktu: rule_id.",
  }


get_rules = Tool(
  "get_rules",
  "Zasady układania z konfiguracji w bazie i ich znaczenie. Bez argumentów: reguły twarde, miękkie z wagami i lista "
  "faktów (siatka czasu i przerwy, tygodnie A/B, hierarchia grup, wyjątki kalendarza, czas przejścia). Z rule_id: "
  "opis reguły, postać JEŚLI–TO z aktualnymi wartościami, waga, parametry i wartość docelowa albo treść faktu.",
  RulesInput, _rules)
