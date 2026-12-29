"""Kontekst walidacji: spotkania planu z policzonymi godzinami oraz plany studentów, prowadzących i sal.

Zasady (siatka czasu, przerwy, reguły, prędkość przejścia) zawsze pochodzą z `plan.rulesSnapshot`,
a nie z bieżącej konfiguracji, więc stary plan ocenia się zasadami, z którymi powstał.
"""

import datetime as dt
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field

from krok.model import Assignment, Class, Dataset, Group, Lecturer, Plan, Room, Rule, Subject, TimeGrid, to_minutes
from krok.perception.measures import Interval, merge
from krok.perception.state import EnvironmentState, build_state


class ConfigError(ValueError):
  """Błąd zasad w `rulesSnapshot`: nieznane `id` reguły, brak wymaganego parametru, nieznana statystyka w `target`."""


def _override(grid: TimeGrid, start: int):
  """Wyjątek przerw obowiązujący o godzinie startu spotkania (uproszczenie Sprintu 2)."""
  return next((o for o in grid.breaks.overrides if to_minutes(o.from_) <= start < to_minutes(o.to)), None)


def inner_break(grid: TimeGrid, start: int) -> int:
  o = _override(grid, start)
  return o.inner_minutes if o is not None and o.inner_minutes is not None else grid.breaks.inner_minutes


def min_between(grid: TimeGrid, start: int) -> int:
  """Minimalna przerwa przed spotkaniem zaczynającym się o `start`."""
  o = _override(grid, start)
  if o is not None and o.min_between_classes_minutes is not None:
    return o.min_between_classes_minutes
  return grid.breaks.min_between_classes_minutes


def meeting_end(grid: TimeGrid, start: int, units: int) -> int:
  """Koniec spotkania w minutach od północy: jednostki + przerwy w środku (model domeny, „Czas zajęć”)."""
  return start + units * grid.unit_minutes + (units - 1) * inner_break(grid, start)


@dataclass
class Meeting:
  """Przydział z policzonym czasem i rozwiązanymi odwołaniami (`None`, gdy odwołanie wisi)."""

  index: int  # pozycja w planie: rozróżnia przydziały o powtórzonym `id`
  a: Assignment
  start: int
  end: int
  cls: Class | None
  group: Group | None
  lecturer: Lecturer | None
  room: Room | None

  @property
  def building(self) -> str | None:
    return self.room.building_id if self.room else None

  def in_week(self, week: str) -> bool:
    return self.a.parity in ("every", week)


def within(intervals: list[Interval], m: Meeting) -> bool:
  return any(s <= m.start and m.end <= e for s, e in intervals)


Days = dict[str, list[Meeting]]  # dzień → spotkania posortowane po starcie


@dataclass
class Context:
  plan: Plan
  ds: Dataset  # dane wejściowe z zasadami z rulesSnapshot
  state: EnvironmentState
  baseline: Plan | None
  meetings: list[Meeting]
  weeks: tuple[str, ...]  # ("A", "B") gdy plan ma zajęcia A/B, inaczej ("every",)
  classes: dict[str, Class]
  groups: dict[str, Group]
  lecturers: dict[str, Lecturer]
  rooms: dict[str, Room]
  subjects: dict[str, Subject]
  group_mode: dict[str, str]
  related: dict[str, set[str]]  # grupa → ona sama, przodkowie i potomkowie
  by_class: dict[str, list[Meeting]] = field(default_factory=dict)
  lecturer_raw: dict[str, dict[str, list[Interval]]] = field(default_factory=dict)  # dostępność przed blokadami
  students: dict[str, dict[str, Days]] = field(default_factory=dict)  # tydzień → grupa-liść → dni
  lecturer_days: dict[str, dict[str, Days]] = field(default_factory=dict)  # tydzień → prowadzący → dni
  room_days: dict[str, dict[str, Days]] = field(default_factory=dict)  # tydzień → sala → dni
  affected_assignment_ids: frozenset[str] = field(default_factory=frozenset)

  @property
  def grid(self) -> TimeGrid:
    return self.ds.config.time_grid

  def enabled(self, rule_id: str) -> bool:
    return any(r.id == rule_id and r.enabled for r in self.ds.config.rules)

  def group_of(self, m: Meeting) -> Group | None:
    """Grupa spotkania; przy wiszącym `groupId` grupa zajęć (błąd zgłasza `spojnosc-planu`)."""
    return m.group or (self.groups.get(m.cls.group_id) if m.cls else None)

  def mode_days(self, group_id: str) -> list[str]:
    return self.state.mode_days(self.group_mode[group_id])


def param(rule: Rule, name: str):
  if name not in rule.params:
    raise ConfigError(f"reguła {rule.id}: brak parametru {name}")
  return rule.params[name]


def _days(meetings) -> Days:
  out: Days = defaultdict(list)
  for m in meetings:
    out[m.a.day].append(m)
  for ms in out.values():
    ms.sort(key=lambda m: (m.start, m.end, m.index))
  return out


def build_context(plan: Plan, ds: Dataset, baseline: Plan | None = None, *,
                  affected_assignment_ids: Collection[str] = (),
                  period: tuple[dt.date, dt.date] | None = None) -> Context:
  snap = plan.rules_snapshot
  config = ds.config.model_copy(update={"time_grid": snap.time_grid, "rules": snap.rules,
                                        "walking_speed_kmh": snap.walking_speed_kmh, "route_factor": snap.route_factor})
  ds = ds.model_copy(update={"config": config})
  state = build_state(ds, period=period)
  grid = config.time_grid

  classes = {c.id: c for c in ds.classes}
  groups = {g.id: g for g in ds.groups}
  lecturers = {lec.id: lec for lec in ds.lecturers}
  rooms = {r.id: r for r in ds.rooms}
  program_mode = {p.id: p.study_mode for p in ds.programs}

  related: dict[str, set[str]] = {g: set(chain) for g, chain in state.ancestors.items()}
  for g, chain in state.ancestors.items():
    for anc in chain:
      related[anc].add(g)

  meetings = []
  for i, a in enumerate(plan.assignments):
    start = to_minutes(a.start)
    meetings.append(Meeting(i, a, start, meeting_end(grid, start, a.units), classes.get(a.class_id),
                            groups.get(a.group_id), lecturers.get(a.lecturer_id), rooms.get(a.room_id)))
  weeks = ("A", "B") if any(a.parity != "every" for a in plan.assignments) else ("every",)

  ctx = Context(plan, ds, state, baseline, meetings, weeks, classes, groups, lecturers, rooms,
                {s.id: s for s in ds.subjects}, {g.id: program_mode[g.program_id] for g in ds.groups}, related,
                affected_assignment_ids=frozenset(affected_assignment_ids))
  for m in meetings:
    ctx.by_class.setdefault(m.a.class_id, []).append(m)
  for lec in ds.lecturers:
    raw: dict[str, list[Interval]] = defaultdict(list)
    for av in lec.availability:
      raw[av.day].append((to_minutes(av.from_), to_minutes(av.to)))
    ctx.lecturer_raw[lec.id] = {d: merge(iv) for d, iv in raw.items()}

  by_group: dict[str, list[Meeting]] = defaultdict(list)
  for m in meetings:
    if m.group:
      by_group[m.group.id].append(m)
  for week in weeks:
    in_week = [m for m in meetings if m.in_week(week)]
    ctx.students[week] = {
      leaf.id: _days(m for g in state.ancestors[leaf.id] for m in by_group[g] if m.in_week(week))
      for leaf in state.leaf_groups
    }
    by_lec: dict[str, list[Meeting]] = defaultdict(list)
    by_room: dict[str, list[Meeting]] = defaultdict(list)
    for m in in_week:
      by_lec[m.a.lecturer_id].append(m)
      by_room[m.a.room_id].append(m)
    ctx.lecturer_days[week] = {k: _days(v) for k, v in by_lec.items()}
    ctx.room_days[week] = {k: _days(v) for k, v in by_room.items()}
  return ctx
