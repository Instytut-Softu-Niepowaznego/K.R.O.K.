import datetime as dt
from collections import Counter
from collections.abc import Collection
from time import perf_counter
from uuid import uuid4

from ortools.sat.python import cp_model

from krok.model import Assignment, Dataset, Plan, RulesSnapshot, SolveResult, to_hhmm
from krok.perception.feasibility import analyze
from krok.validation import validate
from krok.validation.core import _check_rules

from .diagnose import diagnose_infeasibility, errors_from_report, reasons_from_obstacles
from .domains import SolverContext, build_solver_context
from .stages import (
  SMALL_MEETINGS,
  ScheduleSolution,
  assign_buildings,
  assign_lecturers,
  assign_rooms,
  find_infeasible_lecturers,
  solve_joint_lecturer_time,
  solve_times,
)

MAX_LEC_RETRIES = 4
MAX_REPAIR_ITERS = 4
STAGE2_OPT_MAX_SECONDS = 15.0
STAGE3_MAX_SECONDS = 8.0
ALL_SOFT_RULES = (
  "okienka-studentow",
  "najdluzsze-okienko",
  "przejscia-miedzy-budynkami",
  "budynek-macierzysty",
  "rownomierny-rozklad",
  "pozne-zajecia",
)


def solve_plan(ds: Dataset, from_: dt.date, to: dt.date, time_limit_seconds: float, *, current_plan: Plan | None = None,
               movable_assignment_ids: Collection[str] = ()) -> SolveResult:
  started = perf_counter()
  _check_arguments(ds, from_, to, time_limit_seconds, current_plan, movable_assignment_ids)
  period = (from_, to)
  state, report = analyze(ds, period=period)
  obstacles = errors_from_report(report)
  if obstacles:
    reasons = reasons_from_obstacles(obstacles, ds, from_, to)
    return SolveResult(status="infeasible", solve_seconds=perf_counter() - started, reasons=reasons)

  if time_limit_seconds == 0:
    return SolveResult(status="unknown", solve_seconds=perf_counter() - started)

  kept = _kept(ds, current_plan, movable_assignment_ids) if current_plan else {}
  prev_by_id = {a.id: a for a in current_plan.assignments} if current_plan else {}

  def remaining() -> float:
    return time_limit_seconds - (perf_counter() - started)

  if not ds.classes:
    plan = Plan(plan_id=_new_plan_id(from_), rules_snapshot=RulesSnapshot.from_config(ds.config), assignments=[])
    _check_rules(plan, ds)
    return SolveResult(status="optimal", plan=plan, solve_seconds=perf_counter() - started, optimality_gap=0.0)

  stab_w = next((r.weight or 0.0 for r in ds.config.rules if r.id == "stabilnosc-planu" and r.enabled), 0.0)
  if kept and stab_w > 0:
    ctx_pinned = build_solver_context(ds, state, kept, hard_pin=True, previous=prev_by_id)
    free_n = sum(1 for m in ctx_pinned.meetings if m.pinned is None)
    pin_limit = min(remaining() * 0.45, 5.0 if free_n <= SMALL_MEETINGS else 20.0)
    pin_deadline = perf_counter() + pin_limit
    pinned_res = _solve_context(
      ctx_pinned, ds, from_, to, current_plan, movable_assignment_ids,
      lambda: min(remaining(), pin_deadline - perf_counter()), started, soft_replan=False, can_prove_infeasible=False,
    )
    if pinned_res.status in ("optimal", "feasible"):
      return pinned_res

  ctx = build_solver_context(ds, state, kept, hard_pin=False, previous=prev_by_id)
  return _solve_context(
    ctx, ds, from_, to, current_plan, movable_assignment_ids,
    remaining, started, soft_replan=bool(kept and stab_w > 0), can_prove_infeasible=True,
  )


def _solve_context(ctx: SolverContext, ds: Dataset, from_: dt.date, to: dt.date, current_plan: Plan | None,
                   movable_assignment_ids: Collection[str], remaining, started: float, *,
                   soft_replan: bool, can_prove_infeasible: bool) -> SolveResult:
  if any(not ctx.eligible_lecturers[c.id] for c in ds.classes) or any(not m.eligible_buildings for m in ctx.meetings):
    if not can_prove_infeasible:
      return SolveResult(status="unknown", solve_seconds=perf_counter() - started)
    reasons = diagnose_infeasibility(ds, ctx, from_, to, remaining(), stage="domains")
    return SolveResult(status="infeasible", solve_seconds=perf_counter() - started, reasons=reasons)

  is_small = sum(1 for m in ctx.meetings if m.pinned is None) <= SMALL_MEETINGS
  chosen_lec, feas_sched, use_exact_overrides, fail_stage = _find_feasible_lecturers_and_times(
    ctx, remaining, is_small, stability_only=soft_replan,
  )
  if feas_sched is None:
    return SolveResult(status="unknown", solve_seconds=perf_counter() - started)
  if feas_sched.status == cp_model.INFEASIBLE:
    if not can_prove_infeasible:
      return SolveResult(status="unknown", solve_seconds=perf_counter() - started)
    reasons = diagnose_infeasibility(ds, ctx, from_, to, remaining(), stage=fail_stage)
    return SolveResult(status="infeasible", solve_seconds=perf_counter() - started, reasons=reasons)
  if feas_sched.status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return SolveResult(status="unknown", solve_seconds=perf_counter() - started)

  travel_cuts: list[tuple[int, int, int]] = []
  hint: ScheduleSolution | None = feas_sched
  has_time_soft = (
    ctx.soft_weight("okienka-studentow") > 0
    or ctx.soft_weight("najdluzsze-okienko") > 0
    or ctx.soft_weight("rownomierny-rozklad") > 0
    or ctx.soft_weight("pozne-zajecia") > 0
    or (soft_replan and ctx.soft_weight("stabilnosc-planu") > 0)
  )
  tried_feas_fallback = False

  for _ in range(MAX_REPAIR_ITERS):
    rem = remaining()
    if rem <= 0.05:
      break

    if soft_replan and not is_small and not travel_cuts and feas_sched.status == cp_model.OPTIMAL:
      sched = feas_sched
    elif has_time_soft and rem > 1.0:
      opt_budget = min(rem * 0.75, 10.0 if is_small else STAGE2_OPT_MAX_SECONDS)
      sched = solve_times(ctx, chosen_lec, opt_budget, travel_cuts, use_exact_overrides=use_exact_overrides,
                          optimize=True, hint=hint, stability_only=soft_replan and not is_small)
      if sched.status not in (cp_model.OPTIMAL, cp_model.FEASIBLE) and hint is not None and not travel_cuts:
        sched = hint
    elif travel_cuts:
      sched = solve_times(ctx, chosen_lec, min(rem * 0.75, 10.0), travel_cuts,
                          use_exact_overrides=use_exact_overrides, optimize=False, hint=hint,
                          stability_only=soft_replan)
    else:
      sched = feas_sched

    if sched.status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
      return SolveResult(status="unknown", solve_seconds=perf_counter() - started)

    rem = remaining()
    if rem <= 0.05:
      break
    b_status, chosen_buildings, trans_obj, tight_pairs = assign_buildings(
      ctx, chosen_lec, sched, min(rem, STAGE3_MAX_SECONDS),
    )
    if b_status == cp_model.INFEASIBLE:
      new_cuts = [p for p in tight_pairs if p not in travel_cuts]
      if new_cuts:
        travel_cuts.extend(new_cuts)
        hint = None
        continue
    room_of = None
    if b_status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
      room_of = assign_rooms(ctx, chosen_lec, sched, chosen_buildings, remaining)
    if room_of is None and sched is not feas_sched and not tried_feas_fallback and remaining() > 0.05:
      tried_feas_fallback = True
      b2, cb2, _, _ = assign_buildings(ctx, chosen_lec, feas_sched, min(remaining(), STAGE3_MAX_SECONDS))
      if b2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        room_of = assign_rooms(ctx, chosen_lec, feas_sched, cb2, remaining)
        if room_of is not None:
          sched = feas_sched
    if room_of is None:
      return SolveResult(status="unknown", solve_seconds=perf_counter() - started)

    plan = _build_plan(ctx, from_, chosen_lec, sched, room_of)
    check = validate(plan, ds, baseline=current_plan, affected_assignment_ids=movable_assignment_ids, period=(from_, to))
    if not check.valid:
      raise RuntimeError(f"solver produced invalid plan: {check.violations[0].message}")

    checked_soft = (*ALL_SOFT_RULES, "stabilnosc-planu") if current_plan is not None else ALL_SOFT_RULES
    zero_soft = all(
      m.value == 0 for m in check.metrics
      if m.rule_id in checked_soft and ctx.soft_weight(m.rule_id) > 0
    )
    if zero_soft:
      return SolveResult(status="optimal", plan=plan, solve_seconds=perf_counter() - started, optimality_gap=0.0)
    return SolveResult(status="feasible", plan=plan, solve_seconds=perf_counter() - started)

  return SolveResult(status="unknown", solve_seconds=perf_counter() - started)


def _find_feasible_lecturers_and_times(ctx: SolverContext, remaining, is_small: bool, *, stability_only: bool = False):
  forbidden_loads: list[tuple[str, list[str]]] = []
  use_exact_overrides = False
  is_large = len(ctx.meetings) > 450
  lec_cap = 15.0 if is_large else 5.0
  feas_cap = 30.0 if is_large else (8.0 if stability_only else 5.0)

  for _ in range(MAX_LEC_RETRIES):
    rem = remaining()
    if rem <= 0.05:
      return {}, None, use_exact_overrides, "none"
    lec_status, chosen_lec = assign_lecturers(ctx, min(rem, lec_cap), forbidden_loads=forbidden_loads)
    if lec_status == cp_model.INFEASIBLE:
      if not forbidden_loads:
        return {}, ScheduleSolution({}, {}, {}, cp_model.INFEASIBLE, 0.0, 0.0), False, "lecturers"
      break
    if lec_status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
      return {}, None, use_exact_overrides, "none"

    rem = remaining()
    if rem <= 0.05:
      return {}, None, use_exact_overrides, "none"
    feas_budget = min(rem * 0.4, feas_cap)
    sched = solve_times(ctx, chosen_lec, feas_budget, use_exact_overrides=False, optimize=False,
                        stability_only=stability_only)
    if sched.status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
      return chosen_lec, sched, False, "none"
    if sched.status == cp_model.INFEASIBLE:
      rem = remaining()
      if rem <= 0.05:
        return {}, None, use_exact_overrides, "none"
      sched_ovr = solve_times(ctx, chosen_lec, min(rem * 0.4, feas_cap),
                              use_exact_overrides=True, optimize=False, stability_only=stability_only)
      if sched_ovr.status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return chosen_lec, sched_ovr, True, "none"
      bad = find_infeasible_lecturers(ctx, chosen_lec, remaining)
      if bad:
        forbidden_loads.extend(bad)
        continue
      break

  rem = remaining()
  if rem <= 0.05:
    return {}, None, True, "none"
  joint_sched, joint_lec = solve_joint_lecturer_time(
    ctx, min(rem * 0.7, 60.0 if is_large else 25.0), use_exact_overrides=True, optimize=False,
    stability_only=stability_only,
  )
  return joint_lec, joint_sched, True, "joint"


def _new_plan_id(from_: dt.date) -> str:
  return f"plan-{from_}-{uuid4().hex[:8]}"


def _build_plan(ctx: SolverContext, from_: dt.date, chosen_lec: dict[str, str], sched: ScheduleSolution,
                room_of: dict[int, str]) -> Plan:
  assignments = [
    Assignment(
      id=m.id, class_id=m.cls.id, group_id=m.cls.group_id, lecturer_id=chosen_lec[m.cls.id],
      room_id=room_of[m.index], day=sched.day_of[m.index], start=to_hhmm(sched.start_of[m.index]),
      units=m.cls.units_per_meeting, parity=m.cls.parity,
    )
    for m in ctx.meetings
  ]
  return Plan(plan_id=_new_plan_id(from_), rules_snapshot=RulesSnapshot.from_config(ctx.ds.config), assignments=assignments)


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


def _kept(ds: Dataset, current_plan: Plan, movable: Collection[str]) -> dict[str, Assignment]:
  classes = {i: c for c in ds.classes for i in c.meeting_ids if i not in movable}
  groups = {g.id: g for g in ds.groups}
  rooms = {r.id: r for r in ds.rooms}
  lecturers = {lec.id for lec in ds.lecturers}
  room_type_matters = any(r.id == "typ-sali" and r.enabled for r in ds.config.rules)
  room_cap_matters = any(r.id == "pojemnosc-sali" and r.enabled for r in ds.config.rules)
  occurrences = Counter(a.id for a in current_plan.assignments)

  def is_current(a: Assignment) -> bool:
    c = classes.get(a.id)
    return (c is not None and occurrences[a.id] == 1 and a.room_id in rooms and a.lecturer_id in lecturers
            and c.lecturer_id in (None, a.lecturer_id)
            and (not room_type_matters or rooms[a.room_id].type == c.room_type)
            and (not room_cap_matters or rooms[a.room_id].capacity >= groups[c.group_id].size)
            and (a.class_id, a.group_id, a.units, a.parity) == (c.id, c.group_id, c.units_per_meeting, c.parity))

  return {a.id: a for a in current_plan.assignments if is_current(a)}
