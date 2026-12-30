import datetime as dt
from collections import defaultdict
from functools import cache

from krok.model import CalendarException, Dataset, InfeasibilityReason, ResourceBlock
from krok.perception.feasibility import FeasibilityReport, Problem, analyze

SHOWN_NAMES = 3


def errors_from_report(report: FeasibilityReport) -> list[Problem]:
  return [p for p in report.problems if p.severity == "error"]


def with_exceptions(ds: Dataset, exceptions: list[CalendarException]) -> Dataset:
  return ds.model_copy(update={"calendar": ds.calendar.model_copy(update={"exceptions": exceptions})})


def reasons_from_obstacles(obstacles: list[Problem], ds: Dataset, from_: dt.date, to: dt.date) -> list[InfeasibilityReason]:
  period = (from_, to)
  blocks = [
    e for e in ds.calendar.exceptions
    if isinstance(e, ResourceBlock) and ds.config.is_long_change(e.from_, e.to) and e.from_ <= to and e.to >= from_
  ]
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
