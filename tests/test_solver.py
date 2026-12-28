import datetime as dt

from krok.generator import generate, load_preset
from krok.model import ResourceBlock, Scope, SolveResult
from krok.solver import solve_plan
from krok.validation import validate

FROM, TO = dt.date(2026, 11, 2), dt.date(2026, 11, 29)


def dataset(preset: str = "mini"):
  return generate(load_preset(preset)).dataset


def with_block(ds, days: int, start: dt.date = FROM, **scope):
  block = ResourceBlock(id=f"blokada-{days}", type="resourceBlock", from_=start, to=start + dt.timedelta(days=days - 1),
                        scope=Scope(**scope))
  calendar = ds.calendar.model_copy(update={"exceptions": [*ds.calendar.exceptions, block]})
  return ds.model_copy(update={"calendar": calendar})


def by_id(plan):
  return {a.id: a for a in plan.assignments}


def test_builds_plan_and_moves_only_assignments_hit_by_long_block():
  ds = dataset()
  result = solve_plan(ds, FROM, TO, 60)
  assert result.status in ("optimal", "feasible") and result.reasons == []
  assert len(result.plan.assignments) == 24 and validate(result.plan, ds).valid
  assert SolveResult.model_validate_json(result.model_dump_json()) == result

  room = result.plan.assignments[0].room_id
  hit = {a.id for a in result.plan.assignments if a.room_id == room}
  for ignored in (with_block(ds, 13, room_ids=[room]), with_block(ds, 14, TO + dt.timedelta(days=1), room_ids=[room])):
    assert solve_plan(ignored, FROM, TO, 60).plan.assignments == result.plan.assignments

  repaired = solve_plan(with_block(ds, 14, room_ids=[room]), FROM, TO, 60, current_plan=result.plan,
                        movable_assignment_ids=hit)
  before, after = by_id(result.plan), by_id(repaired.plan)
  assert repaired.status in ("optimal", "feasible") and validate(repaired.plan, ds).valid
  assert repaired.plan.plan_id != result.plan.plan_id
  assert {i for i in before if before[i] != after[i]} == hit
  assert room not in {a.room_id for a in after.values()}

  out_of_time = solve_plan(ds, FROM, TO, 0)
  assert (out_of_time.status, out_of_time.plan, out_of_time.reasons) == ("unknown", None, [])


def test_long_illness_without_substitute_gives_reason_for_planner():
  ds = dataset()
  plan = solve_plan(ds, FROM, TO, 60).plan
  only_lecturer = next(lec for lec in ds.lecturers if lec.competences == ["systemy-operacyjne"])
  hit = {a.id for a in plan.assignments if a.lecturer_id == only_lecturer.id}
  other_room = next(r.id for r in ds.rooms if r.type == "lab-it")
  sick = with_block(ds, 14, lecturer_ids=[only_lecturer.id])
  sick = with_block(sick, 15, FROM + dt.timedelta(days=14), lecturer_ids=[only_lecturer.id])
  sick = with_block(sick, 30, room_ids=[other_room])
  failed = solve_plan(sick, FROM, TO, 60, current_plan=plan, movable_assignment_ids=hit)
  assert (failed.status, failed.plan) == ("infeasible", None)
  [reason] = failed.reasons
  assert reason.rule_id == "blokady-zasobow"
  assert set(reason.class_ids) == {a.class_id for a in plan.assignments if a.id in hit}
  assert only_lecturer.name in reason.message and other_room not in reason.message

  short = with_block(ds, 2, lecturer_ids=[only_lecturer.id])
  assert solve_plan(short, FROM, TO, 60).status in ("optimal", "feasible")
  forced = short.model_copy(update={"config": ds.config.model_copy(update={"long_change_min_days": 1})})
  assert solve_plan(forced, FROM, FROM + dt.timedelta(days=1), 60).status == "infeasible"


def test_long_illness_is_covered_by_substitutes_when_data_has_them():
  ds = dataset("mini-zastepstwa")
  plan = solve_plan(ds, FROM, TO, 60).plan
  before = by_id(plan)
  without_substitute = set()
  for sick in ds.lecturers:
    hit = {a.id for a in plan.assignments if a.lecturer_id == sick.id}
    result = solve_plan(with_block(ds, 28, lecturer_ids=[sick.id]), FROM, TO, 60, current_plan=plan,
                        movable_assignment_ids=hit)
    if result.status == "infeasible":
      without_substitute.update(sick.competences)
      continue
    after = by_id(result.plan)
    assert validate(result.plan, ds).valid
    assert {i for i in before if before[i] != after[i]} == hit
    assert sick.id not in {a.lecturer_id for a in after.values()}
  assert without_substitute == {"jezyk-angielski"}


def test_assignments_that_no_longer_match_data_are_planned_again():
  ds = dataset("mini-zastepstwa")
  plan = solve_plan(ds, FROM, TO, 60).plan
  classes = {c.id: c for c in ds.classes}
  competence = {c.id: s.competence for c in ds.classes for s in ds.subjects if s.id == c.subject_id}
  moved, substitute = next((a, lec.id) for a in plan.assignments for lec in ds.lecturers
                           if competence[a.class_id] in lec.competences and lec.id != a.lecturer_id)
  retyped = next(a for a in plan.assignments if classes[a.class_id].room_type == "classroom" and a != moved)
  updates = {moved.class_id: {"lecturer_id": substitute}, retyped.class_id: {"room_type": "lecture-hall"}}
  changed = ds.model_copy(update={"classes": [c.model_copy(update=updates.get(c.id, {})) for c in ds.classes]})
  repeated = next(a for a in plan.assignments if a.class_id not in updates)
  current = plan.model_copy(update={"assignments": [*plan.assignments, repeated]})

  result = solve_plan(changed, FROM, TO, 60, current_plan=current)
  assert result.status in ("optimal", "feasible") and validate(result.plan, changed).valid
  before, after = by_id(plan), by_id(result.plan)
  different = {before[i].class_id for i in before if before[i] != after[i]}
  assert set(updates) <= different <= {*updates, repeated.class_id}


def test_solves_kierunek_within_time_limit_and_obeys_config_rules():
  ds = dataset("kierunek")
  result = solve_plan(ds, FROM, TO, 120)
  assert result.status in ("optimal", "feasible")
  assert result.solve_seconds <= 120
  assert len(result.plan.assignments) == 416
  assert validate(result.plan, ds).valid

  mini = dataset("mini")
  allowed = ["08:00", "10:00", "12:00", "14:00", "16:00"]
  grid = mini.config.time_grid.model_copy(update={"allowed_start_times": allowed})
  restricted = mini.model_copy(update={"config": mini.config.model_copy(update={"time_grid": grid})})
  custom = solve_plan(restricted, FROM, TO, 30)
  assert custom.status in ("optimal", "feasible") and validate(custom.plan, restricted).valid
  assert {a.start for a in custom.plan.assignments} <= set(allowed)

  relaxed_rules = [r.model_copy(update={"enabled": False}) if r.id == "pojemnosc-sali" else r for r in mini.config.rules]
  oversized_groups = [g.model_copy(update={"size": 10000}) for g in mini.groups]
  relaxed = mini.model_copy(update={
    "groups": oversized_groups,
    "config": mini.config.model_copy(update={"rules": relaxed_rules}),
  })
  relaxed_res = solve_plan(relaxed, FROM, TO, 30)
  assert relaxed_res.status in ("optimal", "feasible") and validate(relaxed_res.plan, relaxed).valid
