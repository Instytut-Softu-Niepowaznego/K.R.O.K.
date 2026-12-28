import datetime as dt
import random
from collections import Counter, defaultdict
from collections.abc import Collection
from functools import cache
from time import perf_counter
from uuid import uuid4

from krok.model import Assignment, CalendarException, Dataset, InfeasibilityReason, Plan, ResourceBlock, SolveResult
from krok.perception.feasibility import FeasibilityReport, Problem, analyze
from krok.pool import GeneratorBug, PlacementError, build_plan
from krok.validation import validate

SEED = 42
ATTEMPTS = 20
SHOWN_NAMES = 3
WEIGHTS = {"early": 0.2, "late": 1.0, "gap": 1.0, "long": 1.0, "moves": 1.0}


def solve_plan(ds: Dataset, from_: dt.date, to: dt.date, time_limit_seconds: float, *, current_plan: Plan | None = None,
               movable_assignment_ids: Collection[str] = ()) -> SolveResult:
  started = perf_counter()
  _check_arguments(ds, from_, to, time_limit_seconds, current_plan, movable_assignment_ids)
  ds = _with_long_blocks_as_full_semester(ds, from_, to)
  state, report = analyze(ds)
  obstacles = _errors(report)
  if obstacles:
    return SolveResult(status="infeasible", solve_seconds=perf_counter() - started,
                       reasons=_reasons(obstacles, ds, from_, to))

  kept = _kept(ds, current_plan, movable_assignment_ids) if current_plan else []
  plan_id = f"plan-{from_}-{uuid4().hex[:8]}"
  for attempt in range(ATTEMPTS):
    if perf_counter() - started >= time_limit_seconds:
      break
    try:
      plan = build_plan(ds, state, WEIGHTS, random.Random(f"{SEED}:{attempt}"), plan_id, kept=kept)
    except PlacementError:
      continue
    violations = validate(plan, ds).violations
    if not violations:
      return SolveResult(status="feasible", plan=plan, solve_seconds=perf_counter() - started)
    if not kept:
      raise GeneratorBug(violations[0].message)
  return SolveResult(status="unknown", solve_seconds=perf_counter() - started)


def _check_arguments(ds: Dataset, from_: dt.date, to: dt.date, time_limit_seconds: float, current_plan: Plan | None,
                     movable: Collection[str]) -> None:
  if from_ > to:
    raise ValueError(f"okres planu: from {from_} po to {to}")
  if not time_limit_seconds >= 0:
    raise ValueError(f"limit czasu musi być liczbą nieujemną, a jest {time_limit_seconds}")
  if movable and current_plan is None:
    raise ValueError("movable_assignment_ids podaje się tylko razem z current_plan")
  planned = {a.id for a in current_plan.assignments} if current_plan else set()
  unknown = sorted(set(movable) - planned - _meeting_ids(ds))
  if unknown:
    raise ValueError(f"nieznane przydziały: {', '.join(unknown)}")


def _meeting_ids(ds: Dataset) -> set[str]:
  return {i for c in ds.classes for i in c.meeting_ids}


def _kept(ds: Dataset, current_plan: Plan, movable: Collection[str]) -> list[Assignment]:
  classes = {i: c for c in ds.classes for i in c.meeting_ids if i not in movable}
  rooms = {r.id: r for r in ds.rooms}
  lecturers = {lec.id for lec in ds.lecturers}
  room_type_matters = any(r.id == "typ-sali" and r.enabled for r in ds.config.rules)
  occurrences = Counter(a.id for a in current_plan.assignments)

  def is_current(a: Assignment) -> bool:
    c = classes.get(a.id)
    return (c is not None and occurrences[a.id] == 1 and a.room_id in rooms and a.lecturer_id in lecturers
            and c.lecturer_id in (None, a.lecturer_id)
            and (not room_type_matters or rooms[a.room_id].type == c.room_type)
            and (a.class_id, a.group_id, a.units, a.parity) == (c.id, c.group_id, c.units_per_meeting, c.parity))

  return [a for a in current_plan.assignments if is_current(a)]


def _with_long_blocks_as_full_semester(ds: Dataset, from_: dt.date, to: dt.date) -> Dataset:
  calendar = ds.calendar
  whole_semester = {"from_": calendar.semester_start, "to": calendar.semester_end}
  exceptions = []
  for e in calendar.exceptions:
    if not isinstance(e, ResourceBlock):
      exceptions.append(e)
    elif ds.config.is_long_change(e.from_, e.to) and e.from_ <= to and e.to >= from_:
      exceptions.append(e.model_copy(update=whole_semester))
  return _with_exceptions(ds, exceptions)


def _with_exceptions(ds: Dataset, exceptions: list[CalendarException]) -> Dataset:
  return ds.model_copy(update={"calendar": ds.calendar.model_copy(update={"exceptions": exceptions})})


def _errors(report: FeasibilityReport) -> list[Problem]:
  return [p for p in report.problems if p.severity == "error"]


def _reasons(obstacles: list[Problem], ds: Dataset, from_: dt.date, to: dt.date) -> list[InfeasibilityReason]:
  blocks = [e for e in ds.calendar.exceptions if isinstance(e, ResourceBlock)]
  everything = frozenset(range(len(blocks)))

  @cache
  def remaining(active: frozenset[int]) -> set[tuple[str, ...]]:
    return _obstacles_without(ds, [blocks[i] for i in everything - active])

  def causes_of(key: tuple[str, ...]) -> tuple[int, ...]:
    active = everything
    for i in everything:
      if key in remaining(active - {i}):
        active -= {i}
    return tuple(sorted(active))

  reasons = []
  classes_by_causes: dict[tuple[int, ...], set[str]] = defaultdict(set)
  for p in obstacles:
    key = (p.code, *p.class_ids)
    causes = causes_of(key)
    if not causes:
      reasons.append(InfeasibilityReason(rule_id=p.rule_id, class_ids=p.class_ids, message=p.message))
    else:
      classes_by_causes[causes].update(p.class_ids)
  subjects_by_class = {c.id: c.subject_id for c in ds.classes}
  for causes, class_ids in classes_by_causes.items():
    subject_ids = {subjects_by_class[i] for i in class_ids}
    subjects = ", ".join(s.name for s in ds.subjects if s.id in subject_ids)
    message = (f"Od {from_} do {to} nie da się ułożyć zajęć: {subjects} (liczba zajęć: {len(class_ids)}). "
               f"Długa niedostępność: {_blocked_resources([blocks[i] for i in causes], ds)}.")
    reasons.append(InfeasibilityReason(rule_id="blokady-zasobow", class_ids=sorted(class_ids), message=message))
  return reasons


def _obstacles_without(ds: Dataset, blocks: list[ResourceBlock]) -> set[tuple[str, ...]]:
  exceptions = [e for e in ds.calendar.exceptions if e not in blocks]
  return {(p.code, *p.class_ids) for p in _errors(analyze(_with_exceptions(ds, exceptions))[1])}


def _blocked_resources(blocks: list[ResourceBlock], ds: Dataset) -> str:
  names = {lec.id: lec.name for lec in ds.lecturers}
  labels = []
  for scope in (b.scope for b in blocks):
    labels += [f"prowadzący {names.get(i, i)}" for i in scope.lecturer_ids or []]
    labels += [f"sala {i}" for i in scope.room_ids or []]
    labels += [f"grupa {i}" for i in scope.group_ids or []]
    if scope.lecturer_ids is None and scope.room_ids is None and scope.group_ids is None:
      labels += [f"wydział {i}" for i in scope.faculty_ids or []] or ["wszystkie sale, grupy i osoby prowadzące"]
  labels = list(dict.fromkeys(labels))
  hidden = len(labels) - SHOWN_NAMES
  return ", ".join(labels[:SHOWN_NAMES]) + (f" i {hidden} innych" if hidden > 0 else "")
