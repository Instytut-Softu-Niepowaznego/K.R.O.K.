"""Zachłanne układanie planu bez solvera (#37): każde spotkanie trafia w najtańsze wolne miejsce według wag cech.

Wagi decydują, jaki plan powstaje (zwarty rano, z okienkami, wieczorem, z przejściami między budynkami), a losowy
szum rozbija remisy. Warunki reguł twardych sprawdzamy ostrzej niż walidator, więc plan jest poprawny z konstrukcji:
- odstęp (przerwa + przejście) między każdą parą spotkań dnia, a nie tylko między kolejnymi,
- spotkania A/B traktujemy jak cotygodniowe (kolidują ze wszystkim, liczą się do limitów w każdym tygodniu).
Pula (`pool.py`) i tak sprawdza każdy plan walidatorem z #36.
"""

import math
import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from krok.model import Assignment, Dataset, Plan, RulesSnapshot, to_hhmm, to_minutes
from krok.perception.measures import Interval, allowed_starts, day_window
from krok.perception.state import EnvironmentState
from krok.validation import meeting_end, min_between

# Cechy miejsca, które wagi strategii nagradzają (waga < 0) albo karzą (waga > 0). Jednostki są dobrane tak,
# żeby wagi rzędu 1 miały podobny wpływ: godziny, jednostki zajęć, liczba zmian budynku.
FEATURES = ("early", "late", "gap", "long", "load", "away", "moves")


class PlacementError(RuntimeError):
  """Spotkania zajęć nie da się umieścić w tym, co zostało z planu (pula próbuje wtedy od nowa)."""

  def __init__(self, class_id: str):
    super().__init__(f"nie da się umieścić zajęć {class_id}")
    self.class_id = class_id


@dataclass(frozen=True)
class Slot:
  start: int
  end: int
  building: str


def _inside(intervals: list[Interval], start: int, end: int) -> bool:
  return any(s <= start and end <= e for s, e in intervals)


class _Busy:
  """Zajęte miejsca planu: prowadzący, sale i grupy-liście (plany studentów) po dniach."""

  def __init__(self, ds: Dataset, state: EnvironmentState):
    self.grid = ds.config.time_grid
    self.travel = state.travel
    self.slots: dict[tuple[str, str], dict[str, list[Slot]]] = defaultdict(lambda: defaultdict(list))
    self.units: dict[tuple[str, str], int] = defaultdict(int)  # (grupa-liść, dzień) → jednostki

  def fits(self, key: tuple[str, str], day: str, start: int, end: int, building: str) -> bool:
    """Brak kolizji i odstęp min. przerwa + przejście względem każdego spotkania tego dnia."""
    for s in self.slots[key][day]:
      if start >= s.end:
        need = min_between(self.grid, start) + (self.travel[s.building][building] if s.building != building else 0)
        if start - s.end < need:
          return False
      elif s.start >= end:
        need = min_between(self.grid, s.start) + (self.travel[building][s.building] if s.building != building else 0)
        if s.start - end < need:
          return False
      else:
        return False
    return True

  def neighbours(self, key: tuple[str, str], day: str, start: int, end: int) -> tuple[Slot | None, Slot | None]:
    before = max((s for s in self.slots[key][day] if s.end <= start), key=lambda s: s.end, default=None)
    after = min((s for s in self.slots[key][day] if s.start >= end), key=lambda s: s.start, default=None)
    return before, after

  def add(self, keys: list[tuple[str, str]], day: str, slot: Slot, units: int) -> None:
    for key in keys:
      self.slots[key][day].append(slot)
      if key[0] == "G":
        self.units[(key[1], day)] += units


def build_plan(ds: Dataset, state: EnvironmentState, weights: dict[str, float], rng: random.Random, plan_id: str,
               noise: float = 0.5, kept: Sequence[Assignment] = ()) -> Plan:
  """Plan wszystkich zajęć. PlacementError, gdy któregoś spotkania nie da się umieścić.

  Godziny startu to `allowedStartTimes` albo co `startStepMinutes` od początku dnia, jak w regule `godziny-dnia`.

  Najpierw zajęcia z najmniejszym wyborem prowadzących. Wszystkie spotkania zajęć prowadzi ta sama osoba.
  """
  config = ds.config
  grid = config.time_grid
  day_start, day_end = day_window(grid)
  starts = allowed_starts(grid)  # pusta lista to „żaden start”, jak w walidatorze, a nie brak ograniczenia
  if starts is None:
    starts = list(range(day_start, day_end, grid.start_step_minutes))
  rules = {r.id: r for r in config.rules if r.enabled}  # wyłączona reguła nie ogranicza planu, jak w walidatorze
  max_units = rules["max-jednostek-dziennie"].params["maxUnits"] if "max-jednostek-dziennie" in rules else math.inf
  late = rules.get("pozne-zajecia")
  # Cechy liczą to samo co reguły, które sterują: `late` tylko w trybach z `studyModes`, `gap` bez okienek w tolerancji.
  late_after = to_minutes(late.params["after"]) if late and "after" in late.params else day_end
  late_modes = set(late.params.get("studyModes", [])) if late else set()
  gaps_rule = rules.get("okienka-studentow")
  tolerance = gaps_rule.params.get("toleranceMinutes", 0) if gaps_rule else 0
  longest = rules.get("najdluzsze-okienko")
  long_gap = longest.params["maxGapMinutes"] if longest and "maxGapMinutes" in longest.params else math.inf

  groups = {g.id: g for g in ds.groups}
  lecturers = {lec.id: lec for lec in ds.lecturers}
  leaves = {g.id: [leaf.id for leaf in state.leaf_groups if g.id in state.ancestors[leaf.id]] for g in ds.groups}
  related = {g.id: {*state.ancestors[g.id], *(leaf_anc for leaf in leaves[g.id] for leaf_anc in state.ancestors[leaf])}
             for g in ds.groups}  # przodkowie i potomkowie: blokada każdej z tych grup dotyczy studentów zajęć
  rooms_by_building: dict[tuple[str, str], list] = defaultdict(list)  # (typ, budynek) → sale, od najmniejszej
  for room_type, rooms in state.rooms_by_type.items():
    for r in sorted(rooms, key=lambda r: (r.capacity, r.id)):
      rooms_by_building[(room_type, r.building_id)].append(r)
  left = {lec.id: lec.max_units_weekly for lec in ds.lecturers}
  busy = _Busy(ds, state)
  subjects = {s.id: s for s in ds.subjects}
  buildings_by_room = {r.id: r.building_id for r in ds.rooms}

  def occupy(a: Assignment) -> None:
    start = to_minutes(a.start)
    left[a.lecturer_id] -= a.units
    keys = [("L", a.lecturer_id), ("R", a.room_id), *(("G", leaf) for leaf in leaves[a.group_id])]
    busy.add(keys, a.day, Slot(start, meeting_end(grid, start, a.units), buildings_by_room[a.room_id]), a.units)

  def competent(c, lid: str) -> bool:
    """Kompetencja i pula jak w regule `kompetencja-prowadzacego`. Percepcja przyjmuje przydział na sztywno bez tego
    sprawdzenia, więc bez filtra generator mógłby zbudować plan, który walidator odrzuca."""
    if "kompetencja-prowadzacego" not in rules:
      return True
    subject = subjects[c.subject_id]
    pool = subject.pool(c.form)
    return subject.competence in lecturers[lid].competences and (pool is None or lid in pool)

  def blocked(group_id: str, start: int, end: int) -> bool:
    return any(s < end and start < e for g in related[group_id] for s, e in state.block_cuts.get(("groups", g), []))

  def score(day: str, start: int, end: int, building: str, lid: str, group_keys: list, late_counts: bool) -> float:
    gaps, longs, loads, moves = [], [], [], 0
    for key in [*group_keys, ("L", lid)]:
      before, after = busy.neighbours(key, day, start, end)
      moves += sum(1 for s in (before, after) if s and s.building != building)
      if key[0] == "G":
        dist = [x for x in ((start - before.end) if before else None, (after.start - end) if after else None) if x is not None]
        gaps.append(min(dist) / 60 if dist and min(dist) > tolerance else 0.0)
        longs.append(float(any(x >= long_gap for x in dist)))
        loads.append(busy.units[(key[1], day)])
    home = lecturers[lid].home_building_id
    features = {"early": (start - day_start) / 60, "late": max(0, end - max(start, late_after)) / 60 if late_counts else 0.0,
                "gap": sum(gaps) / len(gaps), "long": sum(longs) / len(longs), "load": sum(loads) / len(loads),
                "away": float(home is not None and building != home), "moves": float(moves)}
    return sum(weights.get(f, 0.0) * v for f, v in features.items()) + noise * rng.random()

  def best(c, choices: list[str], meetings_left: int):
    group_keys = [("G", leaf) for leaf in leaves[c.group_id]]
    size = groups[c.group_id].size
    units = c.units_per_meeting
    mode = state.classes[c.id].study_mode
    late_counts = mode in late_modes
    buildings = sorted({b for (t, b) in rooms_by_building if t == c.room_type})
    found = None
    for lid in choices:
      if left[lid] < units * meetings_left or not competent(c, lid):  # wszystkie spotkania zajęć prowadzi ta sama osoba
        continue
      for day in state.mode_days(mode):
        if any(busy.units[(leaf, day)] + units > max_units for _, leaf in group_keys):
          continue
        available = state.lecturer_availability[lid].get(day, [])
        for start in starts:
          end = meeting_end(grid, start, units)
          if end > day_end:  # bez break: wyjątek przerw od późniejszej godziny może skrócić spotkanie
            continue
          if not _inside(available, start, end) or blocked(c.group_id, start, end):
            continue
          for b in buildings:
            if not all(busy.fits(k, day, start, end, b) for k in [*group_keys, ("L", lid)]):
              continue
            room = next((r for r in rooms_by_building[(c.room_type, b)] if r.capacity >= size
                         and busy.fits(("R", r.id), day, start, end, b)
                         and _inside(state.room_availability[r.id].get(day, []), start, end)), None)
            if room is None:
              continue
            s = score(day, start, end, b, lid, group_keys, late_counts)
            if found is None or s < found[0]:
              found = (s, day, start, end, lid, room)
    return found

  for a in kept:
    occupy(a)
  kept_ids = {a.id for a in kept}
  kept_lecturers = {a.class_id: a.lecturer_id for a in kept}
  out = list(kept)
  order = sorted(ds.classes, key=lambda c: (len(state.classes[c.id].available), rng.random()))
  for c in order:
    choices = [kept_lecturers[c.id]] if c.id in kept_lecturers else list(state.classes[c.id].available)
    missing = [n for n in range(1, c.meetings_per_week + 1) if f"{c.id}#{n}" not in kept_ids]
    for placed, n in enumerate(missing):
      found = best(c, choices, len(missing) - placed)
      if found is None:
        raise PlacementError(c.id)
      _, day, start, _, lid, room = found
      choices = [lid]
      assignment = Assignment(id=f"{c.id}#{n}", class_id=c.id, group_id=c.group_id, lecturer_id=lid, room_id=room.id,
                              day=day, start=to_hhmm(start), units=c.units_per_meeting, parity=c.parity)
      occupy(assignment)
      out.append(assignment)
  return Plan(plan_id=plan_id, rules_snapshot=RulesSnapshot.from_config(config), assignments=out)
