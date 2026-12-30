import datetime as dt

from krok.generator import generate, load_preset
from krok.model import Assignment, Availability, BreakOverride, Plan, ResourceBlock, RulesSnapshot, Scope, SolveResult
from krok.perception import analyze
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
  k_report = validate(result.plan, ds)
  assert k_report.valid
  assert {"okienka-studentow", "najdluzsze-okienko", "przejscia-miedzy-budynkami",
          "budynek-macierzysty", "rownomierny-rozklad", "pozne-zajecia"} <= {m.rule_id for m in k_report.metrics}

  timed_out = solve_plan(ds, FROM, TO, 0.05)
  assert (timed_out.status, timed_out.plan, timed_out.reasons) == ("unknown", None, [])

  pinned_lids = {c.lecturer_id for c in ds.classes if c.lecturer_id}
  easy_lid = next(a.lecturer_id for a in result.plan.assignments if a.lecturer_id not in pinned_lids)
  easy_hit = {a.id for a in result.plan.assignments if a.lecturer_id == easy_lid}
  orig_lec = next(lec for lec in ds.lecturers if lec.id == easy_lid)
  sub = orig_lec.model_copy(update={"id": "P-SUB-TEST", "name": "Zastępca Testowy"})
  sick_guaranteed = with_block(ds, 28, FROM, lecturer_ids=[easy_lid]).model_copy(update={
    "lecturers": [*ds.lecturers, sub],
    "subjects": [
      s.model_copy(update={"lecturer_pools": {
        f: ([*pool, sub.id] if easy_lid in pool else pool) for f, pool in s.lecturer_pools.items()
      }}) if s.lecturer_pools is not None else s
      for s in ds.subjects
    ],
  })
  rep_zero = solve_plan(sick_guaranteed, FROM, TO, 60, current_plan=result.plan, movable_assignment_ids=easy_hit)
  assert rep_zero.status in ("optimal", "feasible") and rep_zero.solve_seconds <= 60
  report_zero = validate(rep_zero.plan, sick_guaranteed, baseline=result.plan, affected_assignment_ids=easy_hit,
                         period=(FROM, TO))
  assert report_zero.valid and easy_lid not in {a.lecturer_id for a in rep_zero.plan.assignments}
  stab_zero = next(m for m in report_zero.metrics if m.rule_id == "stabilnosc-planu")
  assert stab_zero.stats["changedUnaffected"] == 0 and stab_zero.met

  assigned_lids = {a.lecturer_id for a in result.plan.assignments}
  soft_lid = next(
    x for x in ("P-0038", *(lec.id for lec in ds.lecturers))
    if x in assigned_lids and analyze(with_block(ds, 28, FROM, lecturer_ids=[x]), period=(FROM, TO))[1].errors == 0
  )
  soft_hit = {a.id for a in result.plan.assignments if a.lecturer_id == soft_lid}
  sick_soft = with_block(ds, 28, FROM, lecturer_ids=[soft_lid])
  rep_soft = solve_plan(sick_soft, FROM, TO, 60, current_plan=result.plan, movable_assignment_ids=soft_hit)
  assert rep_soft.status in ("optimal", "feasible") and rep_soft.solve_seconds <= 60
  report_soft = validate(rep_soft.plan, sick_soft, baseline=result.plan, affected_assignment_ids=soft_hit, period=(FROM, TO))
  assert report_soft.valid and soft_lid not in {a.lecturer_id for a in rep_soft.plan.assignments}
  stab_soft = next(m for m in report_soft.metrics if m.rule_id == "stabilnosc-planu")
  assert stab_soft.stats["changedUnaffected"] <= 15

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


def test_handles_break_overrides_tight_windows_disabled_room_collisions_and_grown_groups():
  base = dataset("mini")

  ds_ovr = base.model_copy(deep=True)
  c1, c2 = ds_ovr.classes[0], ds_ovr.classes[1]
  c1.units_per_week = c1.units_per_meeting = 1
  c2.units_per_week = c2.units_per_meeting = 1
  c1.lecturer_id = c2.lecturer_id = ds_ovr.lecturers[0].id
  for s in ds_ovr.subjects:
    s.lecturer_pools = None
  ds_ovr.lecturers[0].competences = sorted({s.competence for s in ds_ovr.subjects})
  ds_ovr.lecturers[0].availability = [Availability(day="Pn", from_="08:00", to="09:50")]
  ds_ovr.classes = [c1, c2]
  ds_ovr.config.time_grid.breaks.min_between_classes_minutes = 10
  ds_ovr.config.time_grid.breaks.overrides = [BreakOverride(from_="08:40", to="09:00", min_between_classes_minutes=0)]
  res_ovr = solve_plan(ds_ovr, FROM, TO, 10)
  assert res_ovr.status in ("optimal", "feasible") and validate(res_ovr.plan, ds_ovr).valid

  ds_exact = base.model_copy(deep=True)
  c_two = ds_exact.classes[0]
  c_two.units_per_week = c_two.units_per_meeting = 2
  c_two.lecturer_id = ds_exact.lecturers[0].id
  for s in ds_exact.subjects:
    s.lecturer_pools = None
  ds_exact.lecturers[0].competences = sorted({s.competence for s in ds_exact.subjects})
  ds_exact.lecturers[0].availability = [Availability(day="Pn", from_="08:00", to="09:40")]
  ds_exact.classes = [c_two]
  res_exact = solve_plan(ds_exact, FROM, TO, 10)
  assert res_exact.status in ("optimal", "feasible") and validate(res_exact.plan, ds_exact).valid

  ds_brk = base.model_copy(deep=True)
  labs = [c for c in ds_brk.classes if c.room_type == "lab-it"]
  ca, cb = labs[0], next(c for c in labs[1:] if c.group_id != labs[0].group_id)
  ca.units_per_week = ca.units_per_meeting = 1
  cb.units_per_week = cb.units_per_meeting = 1
  ca.lecturer_id, cb.lecturer_id = ds_brk.lecturers[0].id, ds_brk.lecturers[1].id
  for s in ds_brk.subjects:
    s.lecturer_pools = None
  for lec in ds_brk.lecturers[:2]:
    lec.competences = sorted({s.competence for s in ds_brk.subjects})
  ds_brk.lecturers[0].availability = [Availability(day="Pn", from_="08:00", to="08:45")]
  ds_brk.lecturers[1].availability = [Availability(day="Pn", from_="08:50", to="09:35")]
  ds_brk.classes = [ca, cb]
  ds_brk.config.time_grid.breaks.min_between_classes_minutes = 10
  for r in ds_brk.config.rules:
    if r.id == "kolizja-sal":
      r.enabled = False
  res_brk = solve_plan(ds_brk, FROM, TO, 10)
  assert res_brk.status in ("optimal", "feasible") and validate(res_brk.plan, ds_brk).valid

  ds_brg = base.model_copy(deep=True)
  lab_by_group = {c.group_id: c for c in ds_brg.classes if c.room_type == "lab-it"}
  c1, c2, c3 = list(lab_by_group.values())[:3]
  c1.units_per_week = c1.units_per_meeting = 2
  c2.units_per_week = c2.units_per_meeting = 1
  c3.units_per_week = c3.units_per_meeting = 1
  for idx, (cls, win) in enumerate(((c1, ("08:00", "09:40")), (c2, ("08:45", "09:30")), (c3, ("09:35", "10:20")))):
    cls.lecturer_id = ds_brg.lecturers[idx].id
    ds_brg.lecturers[idx].competences = sorted({s.competence for s in ds_brg.subjects})
    ds_brg.lecturers[idx].availability = [Availability(day="Pn", from_=win[0], to=win[1])]
  for s in ds_brg.subjects:
    s.lecturer_pools = None
  ds_brg.classes = [c1, c2, c3]
  ds_brg.rooms = [r for r in ds_brg.rooms if r.type == "lab-it"][:2]
  ds_brg.config.time_grid.start_step_minutes = 5
  ds_brg.config.time_grid.breaks.min_between_classes_minutes = 10
  for r in ds_brg.config.rules:
    if r.id == "kolizja-sal":
      r.enabled = False
  r0 = ds_brg.rooms[0].id
  pinned_brg = Plan(
    plan_id="pinned-bridge",
    rules_snapshot=RulesSnapshot.from_config(ds_brg.config),
    assignments=[
      Assignment(id=f"{c1.id}#1", class_id=c1.id, group_id=c1.group_id, lecturer_id=c1.lecturer_id,
                 room_id=r0, day="Pn", start="08:00", units=2, parity=c1.parity),
      Assignment(id=f"{c2.id}#1", class_id=c2.id, group_id=c2.group_id, lecturer_id=c2.lecturer_id,
                 room_id=r0, day="Pn", start="08:45", units=1, parity=c2.parity),
      Assignment(id=f"{c3.id}#1", class_id=c3.id, group_id=c3.group_id, lecturer_id=c3.lecturer_id,
                 room_id=r0, day="Pn", start="09:35", units=1, parity=c3.parity),
    ],
  )
  assert validate(pinned_brg, ds_brg).valid
  res_brg = solve_plan(ds_brg, FROM, TO, 10, current_plan=pinned_brg)
  assert res_brg.status in ("optimal", "feasible") and validate(res_brg.plan, ds_brg).valid
  res_brg_cp = solve_plan(ds_brg, FROM, TO, 10, current_plan=pinned_brg, movable_assignment_ids=[f"{c1.id}#1"])
  assert res_brg_cp.status in ("optimal", "feasible") and validate(res_brg_cp.plan, ds_brg).valid
  assert by_id(res_brg_cp.plan)[f"{c1.id}#1"].room_id == r0

  ds_grow = base.model_copy(deep=True)
  old_plan = solve_plan(ds_grow, FROM, TO, 30).plan
  rooms_by_id = {r.id: r for r in ds_grow.rooms}
  target_a = next(
    a for a in old_plan.assignments
    if any(r.type == rooms_by_id[a.room_id].type and r.capacity > rooms_by_id[a.room_id].capacity for r in ds_grow.rooms)
  )
  for g in ds_grow.groups:
    if g.id == target_a.group_id:
      g.size = rooms_by_id[target_a.room_id].capacity + 1
  res_grow = solve_plan(ds_grow, FROM, TO, 30, current_plan=old_plan)
  assert res_grow.status in ("optimal", "feasible") and validate(res_grow.plan, ds_grow).valid


def test_replan_shifts_unaffected_class_when_required_and_keeps_others():
  ds = dataset("mini").model_copy(deep=True)
  by_group = {c.group_id: c for c in ds.classes if c.room_type == "lab-it"}
  c1, c2, c3 = list(by_group.values())[:3]
  c1.units_per_week = c1.units_per_meeting = 2
  c2.units_per_week = c2.units_per_meeting = 1
  c3.units_per_week = c3.units_per_meeting = 2
  c1.lecturer_id = c2.lecturer_id = None
  l1, l2, l3 = ds.lecturers[:3]
  for s in ds.subjects:
    s.lecturer_pools = None
  all_comps = sorted({s.competence for s in ds.subjects})
  l1.competences = [next(s.competence for s in ds.subjects if s.id == c1.subject_id)]
  l2.competences = all_comps
  l3.competences = [next(s.competence for s in ds.subjects if s.id == c3.subject_id)]
  l1.availability = [Availability(day="Pn", from_="08:00", to="09:40")]
  l2.availability = [Availability(day="Pn", from_="08:00", to="09:40"), Availability(day="Wt", from_="08:00", to="08:45")]
  l3.availability = [Availability(day="Śr", from_="08:00", to="09:40")]
  c3.lecturer_id = l3.id
  ds.lecturers = [l1, l2, l3]
  ds.classes = [c1, c2, c3]
  ds.calendar.exceptions = []
  rooms = [r.id for r in ds.rooms if r.type == "lab-it"][:3]
  old_plan = Plan(
    plan_id="before-illness",
    rules_snapshot=RulesSnapshot.from_config(ds.config),
    assignments=[
      Assignment(id=f"{c1.id}#1", class_id=c1.id, group_id=c1.group_id, lecturer_id=l1.id,
                 room_id=rooms[0], day="Pn", start="08:00", units=2, parity=c1.parity),
      Assignment(id=f"{c2.id}#1", class_id=c2.id, group_id=c2.group_id, lecturer_id=l2.id,
                 room_id=rooms[1], day="Pn", start="08:00", units=1, parity=c2.parity),
      Assignment(id=f"{c3.id}#1", class_id=c3.id, group_id=c3.group_id, lecturer_id=l3.id,
                 room_id=rooms[2], day="Śr", start="08:00", units=2, parity=c3.parity),
    ],
  )
  assert validate(old_plan, ds, period=(FROM, TO)).valid

  sick = with_block(ds, 28, FROM, lecturer_ids=[l1.id])
  hit = {f"{c1.id}#1"}
  repaired = solve_plan(sick, FROM, TO, 30, current_plan=old_plan, movable_assignment_ids=hit)
  assert repaired.status in ("optimal", "feasible")
  report = validate(repaired.plan, sick, baseline=old_plan, affected_assignment_ids=hit, period=(FROM, TO))
  assert report.valid
  after = by_id(repaired.plan)
  assert after[f"{c1.id}#1"].lecturer_id == l2.id and after[f"{c1.id}#1"].day == "Pn"
  assert after[f"{c2.id}#1"].day == "Wt"
  assert after[f"{c3.id}#1"] == by_id(old_plan)[f"{c3.id}#1"]
  stab = next(m for m in report.metrics if m.rule_id == "stabilnosc-planu")
  assert stab.stats == {"total": 2.0, "changedUnaffected": 1.0} and not stab.met

  no_stab = sick.model_copy(deep=True)
  for r in no_stab.config.rules:
    if r.id == "stabilnosc-planu":
      r.enabled = False
  res_no_stab = solve_plan(no_stab, FROM, TO, 30, current_plan=old_plan, movable_assignment_ids=hit)
  assert res_no_stab.status in ("optimal", "feasible") and validate(res_no_stab.plan, no_stab, period=(FROM, TO)).valid


def test_remaining_soft_rules_and_contradictory_rules_diagnosis():
  ds = dataset("mini")
  base_res = solve_plan(ds, FROM, TO, 30)
  assert base_res.status in ("optimal", "feasible")
  base_rep = validate(base_res.plan, ds)
  assert base_rep.valid
  by_rule = {m.rule_id: m for m in base_rep.metrics}
  assert by_rule["najdluzsze-okienko"].value == 0 and by_rule["najdluzsze-okienko"].met
  assert by_rule["rownomierny-rozklad"].met

  home_ds = ds.model_copy(deep=True)
  for lec in home_ds.lecturers:
    lec.home_building_id = "P3"
  home_res = solve_plan(home_ds, FROM, TO, 30)
  assert home_res.status in ("optimal", "feasible")
  home_rep = validate(home_res.plan, home_ds)
  assert home_rep.valid
  home_metric = next(m for m in home_rep.metrics if m.rule_id == "budynek-macierzysty")
  assert home_metric.value == 0 and home_metric.met

  ds_daily = ds.model_copy(deep=True)
  c1, c2 = ds_daily.classes[0], ds_daily.classes[1]
  c1.units_per_week = c1.units_per_meeting = 2
  c2.units_per_week = c2.units_per_meeting = 2
  c2.group_id = c1.group_id
  c1.lecturer_id = c2.lecturer_id = ds_daily.lecturers[0].id
  for s in ds_daily.subjects:
    s.lecturer_pools = None
  ds_daily.lecturers[0].competences = sorted({s.competence for s in ds_daily.subjects})
  ds_daily.lecturers[0].availability = [Availability(day="Pn", from_="08:00", to="16:00")]
  ds_daily.classes = [c1, c2]
  for r in ds_daily.config.rules:
    if r.id == "max-jednostek-dziennie":
      r.params["maxUnits"] = 2
  assert analyze(ds_daily, period=(FROM, TO))[1].errors == 0
  r_daily = solve_plan(ds_daily, FROM, TO, 10)
  assert (r_daily.status, r_daily.plan) == ("infeasible", None)
  assert {"max-jednostek-dziennie", "dostepnosc-prowadzacego"} <= {r.rule_id for r in r_daily.reasons}
  assert all(set(r.class_ids) == {c1.id, c2.id} for r in r_daily.reasons)

  ds_slot = ds.model_copy(deep=True)
  c1, c2 = ds_slot.classes[0], ds_slot.classes[1]
  c1.units_per_week = c1.units_per_meeting = 1
  c2.units_per_week = c2.units_per_meeting = 1
  c2.group_id = c1.group_id
  c1.lecturer_id, c2.lecturer_id = ds_slot.lecturers[0].id, ds_slot.lecturers[1].id
  for s in ds_slot.subjects:
    s.lecturer_pools = None
  for lec in ds_slot.lecturers[:2]:
    lec.competences = sorted({s.competence for s in ds_slot.subjects})
    lec.availability = [Availability(day="Pn", from_="08:00", to="16:00")]
  ds_slot.classes = [c1, c2]
  ds_slot.config.time_grid.allowed_start_times = ["08:00"]
  ds_slot.config.time_grid.days_by_study_mode["full-time"] = ["Pn"]
  assert analyze(ds_slot, period=(FROM, TO))[1].errors == 0
  r_slot = solve_plan(ds_slot, FROM, TO, 10)
  assert (r_slot.status, r_slot.plan) == ("infeasible", None)
  assert {r.rule_id for r in r_slot.reasons} == {"godziny-dnia", "kolizja-grup"}
  assert all(set(r.class_ids) == {c1.id, c2.id} for r in r_slot.reasons)

  ds_brk = ds.model_copy(deep=True)
  c1, c2 = ds_brk.classes[0], ds_brk.classes[1]
  c1.units_per_week = c1.units_per_meeting = 1
  c2.units_per_week = c2.units_per_meeting = 1
  c1.lecturer_id = c2.lecturer_id = ds_brk.lecturers[0].id
  for s in ds_brk.subjects:
    s.lecturer_pools = None
  ds_brk.lecturers[0].competences = sorted({s.competence for s in ds_brk.subjects})
  ds_brk.lecturers[0].availability = [Availability(day="Pn", from_="08:00", to="09:35")]
  ds_brk.classes = [c1, c2]
  ds_brk.config.time_grid.breaks.min_between_classes_minutes = 10
  assert analyze(ds_brk, period=(FROM, TO))[1].errors == 0
  r_brk = solve_plan(ds_brk, FROM, TO, 10)
  assert (r_brk.status, r_brk.plan) == ("infeasible", None)
  assert {"przerwa-miedzy-zajeciami", "dostepnosc-prowadzacego"} <= {r.rule_id for r in r_brk.reasons}
  assert all(set(r.class_ids) == {c1.id, c2.id} for r in r_brk.reasons)
