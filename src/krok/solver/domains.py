from collections import defaultdict
from dataclasses import dataclass
from math import gcd

from krok.model import Assignment, Class, Dataset, Plan, Room, Rule, RulesSnapshot, to_minutes
from krok.perception.measures import Interval, allowed_starts, day_window, merge
from krok.perception.state import EnvironmentState
from krok.validation.context import meeting_end, min_between
from krok.validation.core import _check_rules


@dataclass(frozen=True)
class MeetingSpec:
  index: int
  id: str
  cls: Class
  group_size: int
  study_mode: str
  days: tuple[str, ...]
  starts: tuple[int, ...]
  eligible_buildings: tuple[int, ...]
  eligible_rooms: tuple[Room, ...]
  pinned: Assignment | None
  preferred: Assignment | None = None
  previous: Assignment | None = None


@dataclass
class SolverContext:
  ds: Dataset
  state: EnvironmentState
  rules: dict[str, Rule]
  weeks: tuple[str, ...]
  time_unit: int
  day_start: int
  day_end: int
  buildings: tuple[str, ...]
  building_index: dict[str, int]
  day_index: dict[str, int]
  meetings: list[MeetingSpec]
  class_meetings: dict[str, list[int]]
  eligible_lecturers: dict[str, list[str]]
  lecturer_day_starts: dict[tuple[int, str, str], list[int]]
  rooms_by_id: dict[str, Room]
  rooms_by_bt: dict[tuple[str, str | None], list[Room]]
  room_cuts: dict[str, list[Interval]]

  def enabled(self, rule_id: str) -> bool:
    rule = self.rules.get(rule_id)
    return rule is not None and rule.enabled

  def soft_weight(self, rule_id: str) -> float:
    rule = self.rules.get(rule_id)
    if rule is None or not rule.enabled or not rule.weight or rule.weight <= 0:
      return 0.0
    return rule.weight


def _legal_starts(ds: Dataset, units: int, group_cuts: list[Interval], check_day_hours: bool) -> list[int]:
  grid = ds.config.time_grid
  day_start, day_end = day_window(grid)
  if check_day_hours:
    starts = allowed_starts(grid)
    if starts is None:
      starts = list(range(day_start, day_end, grid.start_step_minutes))
    starts = [s for s in starts if day_start <= s and meeting_end(grid, s, units) <= day_end]
  else:
    starts = [s for s in range(0, 24 * 60, grid.start_step_minutes) if meeting_end(grid, s, units) <= 24 * 60]
  if not group_cuts:
    return starts
  return [s for s in starts
          if not any(cs < meeting_end(grid, s, units) and s < ce for cs, ce in group_cuts)]


def _compute_time_unit(ds: Dataset, meetings: list[MeetingSpec], lec_day_starts: dict[tuple[int, str, str], list[int]]) -> int:
  grid = ds.config.time_grid
  day_start, day_end = day_window(grid)
  values = [grid.start_step_minutes, grid.unit_minutes, grid.breaks.inner_minutes,
            grid.breaks.min_between_classes_minutes, day_start, day_end]
  for override in grid.breaks.overrides:
    values.extend([to_minutes(override.from_), to_minutes(override.to)])
    if override.inner_minutes is not None:
      values.append(override.inner_minutes)
    if override.min_between_classes_minutes is not None:
      values.append(override.min_between_classes_minutes)
  if grid.allowed_start_times is not None:
    values.extend(to_minutes(t) for t in grid.allowed_start_times)
  for r in ds.config.rules:
    if r.id == "pozne-zajecia" and r.enabled and "after" in r.params:
      values.append(to_minutes(r.params["after"]))
  for m in meetings:
    if m.pinned is not None:
      values.append(to_minutes(m.pinned.start))
    if m.preferred is not None:
      values.append(to_minutes(m.preferred.start))
  for starts in lec_day_starts.values():
    if starts:
      values.append(starts[0])
      values.append(starts[-1])
  unit = 0
  for v in values:
    if v:
      unit = gcd(unit, abs(v))
  return max(1, unit)


def compress_to_intervals(values: list[int], time_unit: int, base: int) -> list[tuple[int, int]]:
  if not values:
    return []
  scaled = sorted({(v - base) // time_unit for v in values})
  out: list[tuple[int, int]] = []
  lo = hi = scaled[0]
  for x in scaled[1:]:
    if x == hi + 1:
      hi = x
    else:
      out.append((lo, hi))
      lo = hi = x
  out.append((lo, hi))
  return out


def build_solver_context(ds: Dataset, state: EnvironmentState, kept: dict[str, Assignment], *,
                         hard_pin: bool = True,
                         previous: dict[str, Assignment] | None = None) -> SolverContext:
  _check_rules(Plan(plan_id="check", rules_snapshot=RulesSnapshot.from_config(ds.config)), ds)
  grid = ds.config.time_grid
  rules = {r.id: r for r in ds.config.rules}

  def enabled(rule_id: str) -> bool:
    r = rules.get(rule_id)
    return r is not None and r.enabled

  groups = {g.id: g for g in ds.groups}
  lecturers = {lec.id: lec for lec in ds.lecturers}
  subjects = {s.id: s for s in ds.subjects}
  rooms_by_id = {r.id: r for r in ds.rooms}
  buildings = tuple(b.id for b in ds.buildings)
  building_index = {b: i for i, b in enumerate(buildings)}
  day_index = {d: i for i, d in enumerate(grid.days)}

  related: dict[str, set[str]] = {g: set(chain) for g, chain in state.ancestors.items()}
  for g, chain in state.ancestors.items():
    for anc in chain:
      related[anc].add(g)

  lecturer_raw: dict[str, dict[str, list[Interval]]] = {}
  for lec in ds.lecturers:
    raw: dict[str, list[Interval]] = defaultdict(list)
    for av in lec.availability:
      raw[av.day].append((to_minutes(av.from_), to_minutes(av.to)))
    lecturer_raw[lec.id] = {d: merge(iv) for d, iv in raw.items()}

  use_blocks = enabled("blokady-zasobow")
  check_day_hours = enabled("godziny-dnia")
  room_cuts = {r.id: state.block_cuts.get(("rooms", r.id), []) if use_blocks else [] for r in ds.rooms}

  def covers_full_day(cuts: list[Interval]) -> bool:
    return any(s <= 0 and e >= 24 * 60 for s, e in merge(cuts))

  check_type = enabled("typ-sali")
  check_cap = enabled("pojemnosc-sali")
  all_usable_rooms = [
    r for r in sorted(ds.rooms, key=lambda r: (r.capacity, r.id))
    if not use_blocks or (state.room_availability[r.id] if check_day_hours else not covers_full_day(room_cuts[r.id]))
  ]
  rooms_by_bt: dict[tuple[str, str | None], list[Room]] = defaultdict(list)
  for r in all_usable_rooms:
    key_type = r.type if check_type else None
    rooms_by_bt[(r.building_id, key_type)].append(r)

  eligible_lecturers: dict[str, list[str]] = {}
  for c in ds.classes:
    pinned_lecs = {kept[mid].lecturer_id for mid in c.meeting_ids if mid in kept} if hard_pin else set()
    if len(pinned_lecs) == 1:
      cands = list(pinned_lecs)
    elif enabled("spojnosc-planu") and c.lecturer_id:
      cands = [c.lecturer_id]
    else:
      cands = [lec.id for lec in ds.lecturers]
    if enabled("kompetencja-prowadzacego"):
      subj = subjects[c.subject_id]
      pool = subj.pool(c.form)
      cands = [lid for lid in cands
               if lid in lecturers and subj.competence in lecturers[lid].competences and (pool is None or lid in pool)]
    eligible_lecturers[c.id] = cands

  meetings: list[MeetingSpec] = []
  class_meetings: dict[str, list[int]] = defaultdict(list)
  lecturer_day_starts: dict[tuple[int, str, str], list[int]] = {}
  check_avail = enabled("dostepnosc-prowadzacego")

  for c in ds.classes:
    info = state.classes[c.id]
    gsize = groups[c.group_id].size
    days = tuple(grid.days_by_study_mode[info.study_mode] if check_day_hours else grid.days)
    g_cuts = [cut for g in related[c.group_id] for cut in state.block_cuts.get(("groups", g), [])] if use_blocks else []
    starts = tuple(_legal_starts(ds, c.units_per_meeting, g_cuts, check_day_hours))

    elig_rooms = tuple(r for r in all_usable_rooms
                       if (not check_type or r.type == c.room_type) and (not check_cap or r.capacity >= gsize))
    elig_buildings = tuple(sorted({building_index[r.building_id] for r in elig_rooms}))

    for mid in c.meeting_ids:
      idx = len(meetings)
      preferred = kept.get(mid)
      pinned = preferred if hard_pin else None
      prev = previous.get(mid) if previous else preferred
      spec = MeetingSpec(
        index=idx, id=mid, cls=c, group_size=gsize, study_mode=info.study_mode, days=days, starts=starts,
        eligible_buildings=elig_buildings, eligible_rooms=elig_rooms, pinned=pinned, preferred=preferred, previous=prev,
      )
      meetings.append(spec)
      class_meetings[c.id].append(idx)

      if pinned is not None:
        p_start = to_minutes(pinned.start)
        p_end = meeting_end(grid, p_start, c.units_per_meeting)
        lid = pinned.lecturer_id
        l_cuts = state.block_cuts.get(("lecturers", lid), []) if use_blocks else []
        avs = lecturer_raw[lid].get(pinned.day, []) if check_avail else [(0, 24 * 60)]
        fits_lec = any(a <= p_start and p_end <= b for a, b in avs) and not any(cs < p_end and p_start < ce for cs, ce in l_cuts)
        if pinned.day in days and p_start in starts and fits_lec:
          lecturer_day_starts[(idx, lid, pinned.day)] = [p_start]
        continue

      for lid in eligible_lecturers[c.id]:
        l_cuts = state.block_cuts.get(("lecturers", lid), []) if use_blocks else []
        for d in days:
          avs = lecturer_raw[lid].get(d, []) if check_avail else [(0, 24 * 60)]
          if not avs:
            continue
          ok = []
          for s in starts:
            e = meeting_end(grid, s, c.units_per_meeting)
            if any(a <= s and e <= b for a, b in avs) and not any(cs < e and s < ce for cs, ce in l_cuts):
              ok.append(s)
          if ok:
            lecturer_day_starts[(idx, lid, d)] = ok

  for c in ds.classes:
    eligible_lecturers[c.id] = [
      lid for lid in eligible_lecturers[c.id]
      if all(any((idx, lid, d) in lecturer_day_starts for d in meetings[idx].days) for idx in class_meetings[c.id])
    ]

  has_ab = any(m.cls.parity != "every" for m in meetings)
  weeks: tuple[str, ...] = ("A", "B") if has_ab else ("every",)
  day_start, day_end = day_window(grid) if check_day_hours else (0, 24 * 60)
  time_unit = _compute_time_unit(ds, meetings, lecturer_day_starts)

  return SolverContext(
    ds=ds, state=state, rules=rules, weeks=weeks, time_unit=time_unit, day_start=day_start, day_end=day_end,
    buildings=buildings, building_index=building_index, day_index=day_index, meetings=meetings,
    class_meetings=dict(class_meetings), eligible_lecturers=eligible_lecturers,
    lecturer_day_starts=lecturer_day_starts, rooms_by_id=rooms_by_id, rooms_by_bt=dict(rooms_by_bt),
    room_cuts=room_cuts,
  )


def meeting_min_between(ctx: SolverContext, start: int) -> int:
  if not ctx.enabled("przerwa-miedzy-zajeciami"):
    return 0
  return min_between(ctx.ds.config.time_grid, start)
