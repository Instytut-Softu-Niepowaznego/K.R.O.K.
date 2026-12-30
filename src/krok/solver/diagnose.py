import datetime as dt
from collections import defaultdict
from functools import cache
from time import perf_counter

from ortools.sat.python import cp_model

from krok.knowledge.catalog import RULES
from krok.model import CalendarException, Dataset, InfeasibilityReason, ResourceBlock
from krok.perception.feasibility import FeasibilityReport, Problem, analyze

from .domains import SolverContext, build_solver_context
from .stages import (
  assign_lecturers,
  extract_joint_unsat_classes,
  extract_lecturer_unsat_classes,
  solve_joint_lecturer_time,
)

SHOWN_NAMES = 3
CONFLICT_RULES = (
  "blokady-zasobow",
  "max-jednostek-dziennie",
  "przerwa-miedzy-zajeciami",
  "czas-przejscia",
  "kolizja-grup",
  "kolizja-prowadzacych",
  "kolizja-sal",
  "typ-sali",
  "pojemnosc-sali",
  "limit-godzin-prowadzacego",
  "dostepnosc-prowadzacego",
  "godziny-dnia",
  "kompetencja-prowadzacego",
  "spojnosc-planu",
)


def errors_from_report(report: FeasibilityReport) -> list[Problem]:
  return [p for p in report.problems if p.severity == "error"]


def with_exceptions(ds: Dataset, exceptions: list[CalendarException]) -> Dataset:
  return ds.model_copy(update={"calendar": ds.calendar.model_copy(update={"exceptions": exceptions})})


def reasons_from_obstacles(obstacles: list[Problem], ds: Dataset, from_: dt.date, to: dt.date) -> list[InfeasibilityReason]:
  period = (from_, to)
  blocks = _active_long_blocks(ds, from_, to)
  everything = frozenset(range(len(blocks)))

  @cache
  def remaining(active: frozenset[int]) -> set[tuple[str, ...]]:
    return _obstacles_without(ds, [blocks[i] for i in everything - active], period)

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


def diagnose_infeasibility(ds: Dataset, ctx: SolverContext, from_: dt.date, to: dt.date, time_limit: float, *,
                           stage: str) -> list[InfeasibilityReason]:
  budget = min(3.5, max(0.0, time_limit))
  deadline = perf_counter() + budget
  period = (from_, to)

  if stage == "domains":
    bad_bldg = sorted({m.cls.id for m in ctx.meetings if not m.eligible_buildings})
    core_cids = bad_bldg or sorted({c.id for c in ds.classes if not ctx.eligible_lecturers[c.id]})
  elif budget <= 0.05:
    core_cids = sorted(c.id for c in ds.classes)
  elif stage == "lecturers":
    rem = deadline - perf_counter()
    core_cids = extract_lecturer_unsat_classes(ctx, min(1.5, rem)) if rem > 0.05 else []
  else:
    rem = deadline - perf_counter()
    core_cids = extract_joint_unsat_classes(ctx, min(1.5, rem)) if rem > 0.05 else []

  if not core_cids:
    core_cids = sorted(c.id for c in ds.classes)

  if deadline - perf_counter() <= 0.05:
    return [_unisolated_reason(ds, core_cids)]

  core_set = set(core_cids)
  core_ds = ds.model_copy(update={"classes": [c for c in ds.classes if c.id in core_set]})
  enabled_candidates = [r for r in CONFLICT_RULES if ctx.enabled(r)]
  active = set(enabled_candidates)
  confirmed: list[str] = []
  complete = True

  for rid in enabled_candidates:
    rem = deadline - perf_counter()
    if rem <= 0.05:
      complete = False
      break
    trial = active - {rid}
    probe = _subset_infeasible(core_ds, trial, period, min(0.35, rem))
    if probe is True:
      active = trial
    elif probe is False:
      confirmed.append(rid)
    else:
      complete = False

  if complete:
    mus_rules = [r for r in enabled_candidates if r in active]
    if not mus_rules:
      return [_unisolated_reason(ds, core_cids)]
    blocks = _active_long_blocks(ds, from_, to)
    if "blokady-zasobow" in mus_rules and len(blocks) > 1 and deadline - perf_counter() > 0.05:
      blocks = _minimal_blocks(core_ds, set(mus_rules), blocks, period, deadline - perf_counter())
    return _format_reasons(ds, mus_rules, core_cids, from_, to, blocks)

  if confirmed:
    blocks = _active_long_blocks(ds, from_, to)
    return _format_reasons(ds, confirmed, core_cids, from_, to, blocks, minimal=False)
  return [_unisolated_reason(ds, core_cids)]


def _minimal_blocks(core_ds: Dataset, active_rules: set[str], blocks: list[ResourceBlock],
                    period: tuple[dt.date, dt.date], budget: float) -> list[ResourceBlock]:
  end = perf_counter() + budget
  kept = list(blocks)
  for b in list(blocks):
    rem = end - perf_counter()
    if len(kept) <= 1 or rem <= 0.05:
      break
    trial_blocks = [x for x in kept if x != b]
    exceptions = [e for e in core_ds.calendar.exceptions if not isinstance(e, ResourceBlock) or e in trial_blocks]
    if _subset_infeasible(with_exceptions(core_ds, exceptions), active_rules, period, min(0.25, rem)) is True:
      kept = trial_blocks
  return kept


def _subset_infeasible(ds: Dataset, active_rules: set[str], period: tuple[dt.date, dt.date],
                       budget: float) -> bool | None:
  if budget <= 0.02:
    return None
  rules = [r.model_copy(update={"enabled": r.id in active_rules}) if r.id in CONFLICT_RULES else r
           for r in ds.config.rules]
  sub = ds.model_copy(update={"config": ds.config.model_copy(update={"rules": rules})})
  state, report = analyze(sub, period=period)
  if errors_from_report(report):
    return True
  ctx = build_solver_context(sub, state, {}, hard_pin=False)
  if any(not ctx.eligible_lecturers[c.id] for c in sub.classes) or any(not m.eligible_buildings for m in ctx.meetings):
    return True
  lec_status, _ = assign_lecturers(ctx, min(0.15, budget))
  if lec_status == cp_model.INFEASIBLE:
    return True
  if lec_status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return None
  joint_sched, _ = solve_joint_lecturer_time(ctx, budget, use_exact_overrides=True, optimize=False)
  if joint_sched.status == cp_model.INFEASIBLE:
    return True
  if joint_sched.status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
    return False
  return None


def _unisolated_reason(ds: Dataset, class_ids: list[str]) -> InfeasibilityReason:
  subjects_by_class = {c.id: c.subject_id for c in ds.classes}
  subject_ids = {subjects_by_class[cid] for cid in class_ids if cid in subjects_by_class}
  subjects = ", ".join(s.name for s in ds.subjects if s.id in subject_ids)
  msg = (f"Udowodniono brak planu dla zajęć: {subjects} (liczba zajęć: {len(class_ids)}), "
         "ale zabrakło czasu na wyznaczenie minimalnego zbioru sprzecznych reguł.")
  return InfeasibilityReason(rule_id=None, class_ids=class_ids, message=msg)


def _rule_name(rule_id: str) -> str:
  info = RULES.get(rule_id)
  return info.name if info is not None else rule_id


def _format_reasons(ds: Dataset, mus_rules: list[str], class_ids: list[str],
                    from_: dt.date, to: dt.date, blocks: list[ResourceBlock], *,
                    minimal: bool = True) -> list[InfeasibilityReason]:
  subjects_by_class = {c.id: c.subject_id for c in ds.classes}
  subject_ids = {subjects_by_class[cid] for cid in class_ids if cid in subjects_by_class}
  subjects = ", ".join(s.name for s in ds.subjects if s.id in subject_ids)
  reasons = []
  for rid in mus_rules:
    others = [_rule_name(o) for o in mus_rules if o != rid]
    if rid == "blokady-zasobow" and blocks:
      msg = (f"Od {from_} do {to} nie da się ułożyć zajęć: {subjects} (liczba zajęć: {len(class_ids)}). "
             f"Długa niedostępność: {_blocked_resources(blocks, ds)}.")
    elif minimal and others:
      msg = (f"Reguła „{_rule_name(rid)}” wyklucza się z: {', '.join(others)} "
             f"dla zajęć: {subjects} (liczba zajęć: {len(class_ids)}).")
    elif not minimal:
      msg = (f"Reguła „{_rule_name(rid)}” uczestniczy w konflikcie (niepełny zbiór z powodu limitu czasu) "
             f"dla zajęć: {subjects} (liczba zajęć: {len(class_ids)}).")
    else:
      msg = f"Reguła „{_rule_name(rid)}” uniemożliwia ułożenie zajęć: {subjects} (liczba zajęć: {len(class_ids)})."
    reasons.append(InfeasibilityReason(rule_id=rid, class_ids=class_ids, message=msg))
  return reasons


def _active_long_blocks(ds: Dataset, from_: dt.date, to: dt.date) -> list[ResourceBlock]:
  return [
    e for e in ds.calendar.exceptions
    if isinstance(e, ResourceBlock) and ds.config.is_long_change(e.from_, e.to) and e.from_ <= to and e.to >= from_
  ]


def _obstacles_without(ds: Dataset, blocks: list[ResourceBlock], period: tuple[dt.date, dt.date]) -> set[tuple[str, ...]]:
  exceptions = [e for e in ds.calendar.exceptions if e not in blocks]
  return {(p.code, *p.class_ids) for p in errors_from_report(analyze(with_exceptions(ds, exceptions), period=period)[1])}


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
