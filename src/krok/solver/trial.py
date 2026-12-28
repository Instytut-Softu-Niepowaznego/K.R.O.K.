import datetime as dt
import random
from collections import defaultdict
from collections.abc import Collection
from time import perf_counter
from uuid import uuid4

from krok.model import Assignment, Dataset, InfeasibilityReason, Plan, ResourceBlock, SolveResult
from krok.perception.feasibility import FeasibilityReport, Problem, analyze
from krok.perception.state import EnvironmentState
from krok.pool import GeneratorBug, PlacementError, build_plan
from krok.validation import validate

SEED = 42
ATTEMPTS = 20
SHOWN_NAMES = 3
WEIGHTS = {"early": 0.2, "late": 1.0, "gap": 1.0, "long": 1.0, "moves": 1.0}


def solve_plan(ds: Dataset, from_: dt.date, to: dt.date, time_limit_seconds: float, *, current_plan: Plan | None = None,
               movable_assignment_ids: Collection[str] = ()) -> SolveResult:
  started = perf_counter()
  _check_arguments(ds, from_, to, current_plan, movable_assignment_ids)
  ds = _with_long_blocks_as_full_semester(ds, from_, to)
  state, report = analyze(ds)
  obstacles = _errors(report)
  if obstacles:
    return SolveResult(status="infeasible", solve_seconds=perf_counter() - started,
                       reasons=_reasons(obstacles, state, from_, to))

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


def _check_arguments(ds: Dataset, from_: dt.date, to: dt.date, current_plan: Plan | None, movable: Collection[str]) -> None:
  if from_ > to:
    raise ValueError(f"okres planu: from {from_} po to {to}")
  if movable and current_plan is None:
    raise ValueError("movable_assignment_ids podaje się tylko razem z current_plan")
  planned = {a.id for a in current_plan.assignments} if current_plan else set()
  unknown = sorted(set(movable) - planned - _meeting_ids(ds))
  if unknown:
    raise ValueError(f"nieznane przydziały: {', '.join(unknown)}")


def _meeting_ids(ds: Dataset) -> set[str]:
  return {i for c in ds.classes for i in c.meeting_ids}


def _kept(ds: Dataset, current_plan: Plan, movable: Collection[str]) -> list[Assignment]:
  fixed_ids = _meeting_ids(ds) - set(movable)
  rooms = {r.id for r in ds.rooms}
  lecturers = {lec.id for lec in ds.lecturers}
  return [a for a in current_plan.assignments if a.id in fixed_ids and a.room_id in rooms and a.lecturer_id in lecturers]


def _with_long_blocks_as_full_semester(ds: Dataset, from_: dt.date, to: dt.date) -> Dataset:
  calendar = ds.calendar
  whole_semester = {"from_": calendar.semester_start, "to": calendar.semester_end}
  exceptions = []
  for e in calendar.exceptions:
    if not isinstance(e, ResourceBlock):
      exceptions.append(e)
    elif ds.config.is_long_change(e.from_, e.to) and e.from_ <= to and e.to >= from_:
      exceptions.append(e.model_copy(update=whole_semester))
  return ds.model_copy(update={"calendar": calendar.model_copy(update={"exceptions": exceptions})})


def _without_blocks(ds: Dataset) -> Dataset:
  exceptions = [e for e in ds.calendar.exceptions if not isinstance(e, ResourceBlock)]
  return ds.model_copy(update={"calendar": ds.calendar.model_copy(update={"exceptions": exceptions})})


def _errors(report: FeasibilityReport) -> list[Problem]:
  return [p for p in report.problems if p.severity == "error"]


def _reasons(obstacles: list[Problem], state: EnvironmentState, from_: dt.date, to: dt.date) -> list[InfeasibilityReason]:
  permanent = {(p.code, *p.class_ids) for p in _errors(analyze(_without_blocks(state.dataset))[1])}
  reasons = []
  classes_by_blocks: dict[str, set[str]] = defaultdict(set)
  for p in obstacles:
    if (p.code, *p.class_ids) in permanent:
      reasons.append(InfeasibilityReason(rule_id=p.rule_id, class_ids=p.class_ids, message=p.message))
    else:
      classes_by_blocks[_blocked_resources(p.class_ids, state)].update(p.class_ids)
  for blocked, class_ids in classes_by_blocks.items():
    subject_ids = {state.classes[i].cls.subject_id for i in class_ids}
    subjects = ", ".join(s.name for s in state.dataset.subjects if s.id in subject_ids)
    message = (f"Od {from_} do {to} nie da się ułożyć zajęć: {subjects} (liczba zajęć: {len(class_ids)}). "
               f"Długa niedostępność: {blocked}.")
    reasons.append(InfeasibilityReason(rule_id="blokady-zasobow", class_ids=sorted(class_ids), message=message))
  return reasons


def _blocked_resources(class_ids: list[str], state: EnvironmentState) -> str:
  ds = state.dataset
  classes = [state.classes[i] for i in class_ids]
  eligible = {lecturer_id for c in classes for lecturer_id in c.eligible}
  room_types = {c.cls.room_type for c in classes}
  group_ids = {c.cls.group_id for c in classes}
  related = {g for chain in state.ancestors.values() if group_ids & set(chain) for g in chain}
  blocked = {
    "prowadzący": [lec.name for lec in ds.lecturers if lec.id in eligible and ("lecturers", lec.id) in state.block_cuts],
    "sale": [r.id for r in ds.rooms if r.type in room_types and ("rooms", r.id) in state.block_cuts],
    "grupy": [g.id for g in ds.groups if g.id in related and ("groups", g.id) in state.block_cuts],
  }
  return "; ".join(f"{kind} {_shortened(names)}" for kind, names in blocked.items() if names)


def _shortened(names: list[str]) -> str:
  hidden = len(names) - SHOWN_NAMES
  return ", ".join(names[:SHOWN_NAMES]) + (f" i {hidden} innych" if hidden > 0 else "")
