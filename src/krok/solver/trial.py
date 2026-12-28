import datetime as dt
import random
from collections.abc import Collection
from time import perf_counter
from uuid import uuid4

from krok.model import Dataset, InfeasibilityReason, Plan, ResourceBlock, SolveResult
from krok.perception.feasibility import Problem, analyze
from krok.perception.state import EnvironmentState
from krok.pool import GeneratorBug, PlacementError, build_plan
from krok.validation import validate

SEED = 42
ATTEMPTS = 20
WEIGHTS = {"early": 0.2, "late": 1.0, "gap": 1.0, "long": 1.0, "moves": 1.0}


def solve_plan(ds: Dataset, from_: dt.date, to: dt.date, time_limit_seconds: float, *, current_plan: Plan | None = None,
               movable_assignment_ids: Collection[str] = ()) -> SolveResult:
  started = perf_counter()
  _check_arguments(ds, from_, to, current_plan, movable_assignment_ids)
  ds = _with_long_blocks_only(ds, from_, to)
  state, report = analyze(ds)
  obstacles = [p for p in report.problems if p.severity == "error"]
  if obstacles:
    return SolveResult(status="infeasible", solve_seconds=perf_counter() - started,
                       reasons=[_reason(p, ds, state, from_, to) for p in obstacles])

  meeting_ids = _meeting_ids(ds)
  planned = current_plan.assignments if current_plan else []
  kept = [a for a in planned if a.id in meeting_ids and a.id not in movable_assignment_ids]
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
  return {f"{c.id}#{n}" for c in ds.classes for n in range(1, c.meetings_per_week + 1)}


def _with_long_blocks_only(ds: Dataset, from_: dt.date, to: dt.date) -> Dataset:
  calendar = ds.calendar
  whole_semester = {"from_": calendar.semester_start, "to": calendar.semester_end}
  exceptions = []
  for e in calendar.exceptions:
    if not isinstance(e, ResourceBlock):
      exceptions.append(e)
    elif ds.config.is_long_change(e.from_, e.to) and e.from_ <= to and e.to >= from_:
      exceptions.append(e.model_copy(update=whole_semester))
  return ds.model_copy(update={"calendar": calendar.model_copy(update={"exceptions": exceptions})})


def _reason(problem: Problem, ds: Dataset, state: EnvironmentState, from_: dt.date, to: dt.date) -> InfeasibilityReason:
  absent = [lec.name for lec in ds.lecturers
            if lec.id in problem.ids and lec.id in state.full_semester_blocks["lecturers"]]
  if problem.code != "brak-dostepnego-prowadzacego" or not absent:
    return InfeasibilityReason(rule_id=problem.rule_id, class_ids=problem.class_ids, message=problem.message)
  subject_ids = {c.subject_id for c in ds.classes if c.id in problem.class_ids}
  subjects = ", ".join(s.name for s in ds.subjects if s.id in subject_ids)
  message = (f"Od {from_} do {to} nie ma kto poprowadzić zajęć ({subjects}, liczba zajęć: {len(problem.class_ids)}). "
             f"Długa nieobecność: {', '.join(absent)}.")
  return InfeasibilityReason(rule_id="blokady-zasobow", class_ids=problem.class_ids, message=message)
