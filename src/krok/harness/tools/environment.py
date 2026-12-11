"""Narzędzia doradcy (#13): stan otoczenia, wykonalność i jakość danych z bazy, w krótkiej postaci dla małego modelu."""

import json
from collections import Counter, defaultdict
from contextlib import contextmanager
from difflib import get_close_matches

from pydantic import BaseModel, ConfigDict, Field

from krok.db import connect, read_dataset
from krok.model import to_hhmm
from krok.perception import analyze
from krok.perception.quality import build_quality_report

from .base import Tool

TEXT_CHARS = 160  # długie komunikaty i treści zdarzeń są ucinane, żeby wynik zmieścił się w kontekście małego modelu
MAX_BLOCKS = 5
PROBLEM_CHARS = 1500  # łączny limit listy problemów, bo nawet krótkie komunikaty przy limit=20 zapychają kontekst


class Args(BaseModel):
  """Argumenty narzędzia. Nieznane pole to błąd, bo inaczej literówka modelu (np. `room`) cicho daje inną odpowiedź."""

  model_config = ConfigDict(extra="forbid")


def short(text: str | None, chars: int = TEXT_CHARS) -> str | None:
  return text if text is None or len(text) <= chars else text[:chars] + "…"


@contextmanager
def database():
  """Silnik bazy z `KROK_DB` (albo domyślnej), zamykany po użyciu."""
  engine = connect()
  try:
    yield engine
  finally:
    engine.dispose()


def perceive():
  """Dane z bazy, stan otoczenia i raport wykonalności (#10), liczone przy każdym wywołaniu, więc zawsze po zdarzeniach."""
  with database() as engine:
    ds = read_dataset(engine)
  state, report = analyze(ds)
  return ds, state, report


def find(items: dict, key: str, what: str):
  """Element po id albo czytelny błąd z podpowiedzią, bo mały model często myli się w id."""
  if key in items:
    return items[key]
  folded = {k.casefold(): k for k in items}
  if key.casefold() in folded:
    return items[folded[key.casefold()]]
  hint = get_close_matches(key, list(items), n=3, cutoff=0.4)
  raise ValueError(f"Nie ma {what} {key!r}." + (f" Wywołaj narzędzie ponownie z poprawnym id, np. {hint[0]!r}"
                                               + (f" (inne podobne: {', '.join(hint[1:])})" if hint[1:] else "") if hint else ""))


def hours(days: dict) -> dict[str, list[str]]:
  """Przedziały dostępności jako {"Pn": ["08:00-12:00"]}."""
  return {d: [f"{to_hhmm(s)}-{to_hhmm(e)}" for s, e in iv] for d, iv in days.items() if iv}


def blocks(state, kind: str, rid: str) -> dict:
  """Blokady zasobu z kalendarza (remont, nieobecność), także krótsze niż semestr, od najwcześniejszej."""
  found = sorted(state.resource_blocks.get((kind, rid), []), key=lambda b: (b.from_, b.to))
  return {"total": len(found), "items": [
    {"from": str(b.from_), "to": str(b.to), "hours": f"{b.from_time}-{b.to_time}" if b.from_time else "cały dzień",
     "reason": short(b.label) or None} for b in found[:MAX_BLOCKS]]}


# --- get_environment_state ---

class EnvironmentInput(Args):
  from_building: str | None = Field(None, description="z to_building: czas przejścia między budynkami, np. P1")
  to_building: str | None = None
  lecturer_id: str | None = Field(None, description="dostępność i kompetencje prowadzącego")
  room_id: str | None = Field(None, description="typ, pojemność i dostępność sali, np. P1-101")


def _no_time(days: dict) -> bool:
  """Brak jakiegokolwiek okna w tygodniu, np. po blokadach na cały semestr (także kilku sklejonych)."""
  return not any(days.values())


def _summary(ds, state, report) -> dict:
  grid = ds.config.time_grid
  travel = [(t, a, b) for a, row in state.travel.items() for b, t in row.items() if a < b]
  longest = max(travel, default=None)
  return {
    "counts": report.counts,
    "buildings": [b.id for b in ds.buildings],
    "timeGrid": {"daysByStudyMode": grid.days_by_study_mode, "dayStart": grid.day_start, "dayEnd": grid.day_end,
                 "unitMinutes": grid.unit_minutes},
    "roomsByType": {t: {"rooms": len(rooms), "maxCapacity": rooms[0].capacity} for t, rooms in sorted(state.rooms_by_type.items())},
    "longestTravel": {"from": longest[1], "to": longest[2], "minutes": round(longest[0], 1)} if longest else None,
    "unavailableWholeSemester": {"rooms": sum(_no_time(state.room_availability.get(r.id, {})) for r in ds.rooms),
                                 "lecturers": sum(_no_time(state.lecturer_availability.get(x.id, {})) for x in ds.lecturers)},
    "feasibility": {"verdict": report.verdict, "errors": report.errors, "warnings": report.warnings},
  }


def _environment(args: EnvironmentInput) -> dict:
  ds, state, report = perceive()
  if not (args.from_building or args.to_building or args.lecturer_id or args.room_id):
    return _summary(ds, state, report)
  out = {}
  if args.from_building or args.to_building:
    if not (args.from_building and args.to_building):
      raise ValueError("Czas przejścia wymaga from_building i to_building")
    row = find(state.travel, args.from_building, "budynku")
    out["travelMinutes"] = round(find(row, args.to_building, "budynku"), 1)
  if args.lecturer_id:
    lec = find({x.id: x for x in ds.lecturers}, args.lecturer_id, "prowadzącego")
    out["lecturer"] = {
      "id": lec.id, "name": lec.name, "competences": lec.competences, "homeBuilding": lec.home_building_id, "maxUnitsWeekly": lec.max_units_weekly,
      "weeklyAvailability": hours(state.lecturer_availability.get(lec.id, {})),
      "unavailableWholeSemester": _no_time(state.lecturer_availability.get(lec.id, {})),
      "blocks": blocks(state, "lecturers", lec.id),
      "eligibleClasses": sum(lec.id in i.eligible for i in state.classes.values()),
    }
  if args.room_id:
    room = find({r.id: r for r in ds.rooms}, args.room_id, "sali")
    out["room"] = {
      "id": room.id, "building": room.building_id, "type": room.type, "capacity": room.capacity,
      "weeklyAvailability": hours(state.room_availability.get(room.id, {})),
      "unavailableWholeSemester": _no_time(state.room_availability.get(room.id, {})),
      "blocks": blocks(state, "rooms", room.id),
    }
  return out


get_environment_state = Tool(
  "get_environment_state",
  "Stan otoczenia z bazy. Bez argumentów: podsumowanie (liczby zasobów, budynki, siatka czasu, sale wg typu, blokady, werdykt "
  "wykonalności). Z from_building i to_building: czas przejścia w minutach. Z lecturer_id albo room_id: opis zasobu, "
  "tygodniowa dostępność (po blokadach na cały semestr) i blokady z datami (remont, nieobecność).",
  EnvironmentInput, _environment)


# --- feasibility_report ---

class FeasibilityInput(Args):
  code: str | None = Field(None, description="tylko problemy o tym kodzie, np. brak-sali")
  contains: str | None = Field(None, description="tylko problemy, których opis lub id zawiera ten tekst, np. INF albo P2-101")
  limit: int = Field(10, ge=1, le=20, description="ile problemów zwrócić")


def _subtree(ds, contains: str | None) -> set[str]:
  """Id grupy podanej w filtrze, jej podgrup i ich zajęć (pusty zbiór, gdy filtr nie jest id grupy).
  Problem grupy laboratoryjnej nie musi wymieniać kierunku ani rocznika."""
  root = next((g.id for g in ds.groups if contains and g.id.casefold() == contains.casefold()), None)
  if root is None:
    return set()
  children = defaultdict(list)
  for g in ds.groups:
    if g.parent_id:
      children[g.parent_id].append(g.id)
  groups, todo = set(), [root]
  while todo:
    gid = todo.pop()
    if gid not in groups:  # zabezpieczenie przed cyklem w danych
      groups.add(gid)
      todo += children[gid]
  return groups | {c.id for c in ds.classes if c.group_id in groups}


def _feasibility(args: FeasibilityInput) -> dict:
  ds, _, report = perceive()
  needle = (args.contains or "").casefold()
  subtree = _subtree(ds, args.contains)

  def hits(p) -> list[str]:
    """Id problemu trafione filtrem: tekst w id albo dokładnie id z poddrzewa grupy."""
    return [i for i in [*p.class_ids, *p.ids] if needle in i.casefold() or i in subtree]

  problems = [p for p in report.problems if args.code in (None, p.code)
              and (needle in p.message.casefold() or hits(p))]
  shown, used = [], 0
  for p in problems[:args.limit]:
    item = {"code": p.code, "severity": p.severity, "rule": p.rule_id, "message": short(p.message)}
    if needle and needle not in p.message.casefold():  # filtr trafił w id spoza opisu: pokaż które
      item["matchedIds"] = [short(i, 60) for i in hits(p)[:3]]
    used += len(json.dumps(item, ensure_ascii=False))
    if used > PROBLEM_CHARS:
      break
    shown.append(item)
  # Typ sali bez żadnej dostępnej sali albo kompetencja bez limitu przy niezerowym zapotrzebowaniu to najgorszy przypadek.
  rooms = sorted((b for b in report.balance.rooms if b.demand_minutes),
                 key=lambda b: -(b.utilization if b.utilization is not None else float("inf")))[:3]
  competences = sorted((b for b in report.balance.competences if b.demand_units),
                       key=lambda b: -(b.demand_units / b.limit_units if b.limit_units else float("inf")))[:3]
  return {
    "verdict": report.verdict, "errors": report.errors, "warnings": report.warnings,
    "byCode": dict(Counter(p.code for p in report.problems)),
    "problems": shown,
    "matching": len(problems),
    "busiestRooms": [{"type": b.room_type, "studyMode": b.study_mode, "rooms": b.rooms,
                      "utilization": round(b.utilization, 2) if b.utilization is not None else None} for b in rooms],
    "busiestCompetences": [{"competence": b.competence, "demandUnits": b.demand_units, "limitUnits": b.limit_units,
                            "lecturers": b.lecturers} for b in competences],
    "tightestGroup": report.balance.groups[0].model_dump(mode="json") if report.balance.groups else None,
  }


feasibility_report = Tool(
  "feasibility_report",
  "Raport wykonalności: czy plan da się ułożyć, problemy (błąd = każdy plan złamie regułę), najbardziej obciążone sale, "
  "kompetencje i grupa.", FeasibilityInput, _feasibility)


# --- data_quality_report ---

class QualityInput(Args):
  pass


def _categories(section: dict) -> dict:
  """Niepuste kategorie problemów z liczbami i jednym przykładem."""
  out = {}
  for c in section["categories"].values():
    if c["total"]:
      example = next(iter(c["examples"].values()), [None])[0]
      out[c["label"]] = {"total": c["total"], "byKind": c["byKind"], "example": example and short(example["message"])}
  return out


def _quality(_: QualityInput) -> dict:
  with database() as engine:
    report = build_quality_report(engine)
  s, f = report["sensitivity"], report["feasibility"]
  return {
    "records": report["records"],
    "import": {"issues": report["imported"]["issues"], "byAction": report["imported"]["byAction"],
               "categories": _categories(report["imported"])},
    "events": {"lines": report["events"]["lines"], "byStatus": report["events"]["byStatus"],
               "categories": _categories(report["events"])},
    "feasibilityCauses": {"verdict": f["verdict"], "errors": f["errors"], **f["causes"]},
    "risks": {
      "travelErrorMinutes": s["coordinates"]["travelErrorMinutes"],
      "classesWithoutRoomIfGroupsGrow": {"growth": s["groupGrowth"]["growth"], "classes": s["groupGrowth"]["atRisk"]},
      "competencesNearAvailabilityLimit": s["availability"]["atRisk"],
      "flaggedValuesKept": s["heuristics"]["flagged"],
      "roomsWithBadCapacity": {k: len(v) for k, v in s["roomCapacity"].items()},
      "eventsEffectiveLater": s["eventsBeforeEffectiveDate"]["takeEffectLater"],
    },
  }


data_quality_report = Tool(
  "data_quality_report",
  "Raport jakości danych: problemy z importu i odrzucone zdarzenia (braki, błędy, duplikaty), przyczyny niewykonalności "
  "i ryzyka wynikające z ograniczeń percepcji.", QualityInput, _quality)
