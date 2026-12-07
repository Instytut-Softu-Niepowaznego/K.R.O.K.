import math
from collections import defaultdict

import pytest

from krok.generator import generate, load_preset
from krok.model import Assignment, Plan, ResourceBlock, RulesSnapshot, Scope, Target, to_hhmm, to_minutes
from krok.perception import build_state
from krok.perception.measures import day_window
from krok.validation import ConfigError, meeting_end, soft_metrics, validate
from krok.validation.soft import SOFT, STATS


def greedy_plan(ds) -> Plan:
  """Poprawny plan bez solvera (zajęcia `every`): pierwsze wolne miejsce dla każdego spotkania.

  Odstęp między spotkaniami tego samego prowadzącego, sali albo planu studenta pokrywa najdłuższe przejście,
  więc plan spełnia reguły twarde niezależnie od budynków. Prowadzący z puli, dostępny i z zapasem limitu.
  """
  state = build_state(ds)
  grid = ds.config.time_grid
  day_start, day_end = day_window(grid)
  gap = grid.breaks.min_between_classes_minutes + math.ceil(max(t for row in state.travel.values() for t in row.values()))
  max_units = next(r.params["maxUnits"] for r in ds.config.rules if r.id == "max-jednostek-dziennie")
  leaves = {g.id: [f"G:{leaf.id}" for leaf in state.leaf_groups if g.id in state.ancestors[leaf.id]] for g in ds.groups}
  left = {lec.id: lec.max_units_weekly for lec in ds.lecturers}
  size = {g.id: g.size for g in ds.groups}
  busy = defaultdict(list)  # "L:prowadzący" / "R:sala" / "G:grupa-liść" → [(dzień, start, koniec, jednostki)]

  def free(key, day, start, end):
    return all(d != day or s >= end + gap or start >= e + gap for d, s, e, _ in busy[key])

  def inside(intervals, start, end):
    return any(s <= start and end <= e for s, e in intervals)

  def place(c, day, lecturers):
    units = c.units_per_meeting
    if any(sum(u for d, *_, u in busy[g] if d == day) + units > max_units for g in leaves[c.group_id]):
      return None
    for start in range(day_start, day_end, grid.start_step_minutes):
      end = meeting_end(grid, start, units)
      if end > day_end or not all(free(g, day, start, end) for g in leaves[c.group_id]):
        continue
      lecs = [lid for lid in lecturers if left[lid] >= units and free(f"L:{lid}", day, start, end)
              and inside(state.lecturer_availability[lid].get(day, []), start, end)]
      rooms = [r for r in state.rooms_by_type.get(c.room_type, []) if r.capacity >= size[c.group_id]
               and free(f"R:{r.id}", day, start, end) and inside(state.room_availability[r.id].get(day, []), start, end)]
      if lecs and rooms:
        return day, start, end, max(lecs, key=left.get), rooms[0].id

  out = []
  # Najpierw zajęcia z najmniejszym wyborem prowadzących. Wszystkie spotkania zajęć prowadzi ta sama osoba.
  for i, c in enumerate(sorted(ds.classes, key=lambda c: (len(state.classes[c.id].available), c.id))):
    days = state.mode_days(state.classes[c.id].study_mode)
    lecturers = state.classes[c.id].available
    for n in range(1, c.meetings_per_week + 1):
      found = next(filter(None, (place(c, d, lecturers) for d in days[i % len(days):] + days[:i % len(days)])), None)
      assert found, f"nie da się umieścić {c.id}"
      day, start, end, lid, rid = found
      lecturers = [lid]
      left[lid] -= c.units_per_meeting
      for key in [f"L:{lid}", f"R:{rid}", *leaves[c.group_id]]:
        busy[key].append((day, start, end, c.units_per_meeting))
      out.append(Assignment(id=f"{c.id}#{n}", class_id=c.id, group_id=c.group_id, lecturer_id=lid, room_id=rid,
                            day=day, start=to_hhmm(start), units=c.units_per_meeting, parity=c.parity))
  return Plan(plan_id="greedy", rules_snapshot=RulesSnapshot.from_config(ds.config), assignments=out)


@pytest.fixture(scope="module")
def mini():
  ds = generate(load_preset("mini")).dataset
  return ds, greedy_plan(ds)


def test_valid_plan_has_no_hard_violations_and_full_soft_vector(mini):
  """Poprawny plan: brak naruszeń, metryka każdej włączonej reguły, wektor wszystkich 7 reguł miękkich."""
  ds, plan = mini
  report = validate(plan, ds)
  assert report.valid, [v.message for v in report.violations]
  assert [m.rule_id for m in report.metrics] == [r.id for r in plan.rules_snapshot.rules]
  assert all(m.met for m in report.metrics if m.kind == "hard")
  assert all(set(m.stats) == STATS[m.rule_id] for m in report.metrics if m.kind == "soft")
  vector = soft_metrics(plan, ds)
  assert set(vector) == {r.id for r in plan.rules_snapshot.rules if r.kind == "soft"} and len(vector) == 7
  assert report.performance.validate_seconds < 1


def _end(ds, a) -> int:
  return meeting_end(ds.config.time_grid, to_minutes(a.start), a.units)


def _hard_cases(ds, plan):
  """Dla każdej reguły twardej: zmiana danych lub planu, która ją łamie."""
  kind = {g.id: g.kind for g in ds.groups}
  lab = [a for a in plan.assignments if kind[a.group_id] == "lab"]
  x, sibling = lab[0], next(a for a in lab if a.group_id != lab[0].group_id)
  lecture = next(a for a in plan.assignments if kind[a.group_id] == "lecture")  # przodek każdej grupy lab
  rooms = {r.id: r for r in ds.rooms}
  subject = {c.id: c.subject_id for c in ds.classes}
  competence = {s.id: s.competence for s in ds.subjects}
  state = build_state(ds)

  def at(a, day, start):
    a.day, a.start = day, to_hhmm(start)

  def after_lecture_in_other_building(ds, p):
    far = next(r for r in ds.rooms if r.type == rooms[x.room_id].type and r.capacity >= rooms[x.room_id].capacity
               and state.travel[r.building_id][rooms[lecture.room_id].building_id] > 0)
    at(x, lecture.day, _end(ds, lecture) + ds.config.time_grid.breaks.min_between_classes_minutes)
    x.room_id = far.id

  def block_room(ds, p):
    ds.calendar.exceptions.append(ResourceBlock(id="test", type="resourceBlock", from_=ds.calendar.semester_start,
                                                to=ds.calendar.semester_end, scope=Scope(room_ids=[x.room_id])))

  return {
    "spojnosc-planu": lambda ds, p: setattr(x, "id", "bez-numeru"),
    "kolizja-grup": lambda ds, p: at(x, lecture.day, to_minutes(lecture.start)),
    "kolizja-prowadzacych": lambda ds, p: (at(sibling, x.day, to_minutes(x.start)),
                                           setattr(sibling, "lecturer_id", x.lecturer_id)),
    "kolizja-sal": lambda ds, p: (at(sibling, x.day, to_minutes(x.start)), setattr(sibling, "room_id", x.room_id)),
    "przerwa-miedzy-zajeciami": lambda ds, p: at(x, lecture.day, _end(ds, lecture)),
    "czas-przejscia": after_lecture_in_other_building,
    "typ-sali": lambda ds, p: setattr(x, "room_id", next(r.id for r in ds.rooms if r.type != rooms[x.room_id].type)),
    "pojemnosc-sali": lambda ds, p: setattr(next(g for g in ds.groups if g.id == x.group_id), "size", 10_000),
    "kompetencja-prowadzacego": lambda ds, p: setattr(x, "lecturer_id", next(
      lec.id for lec in ds.lecturers if competence[subject[x.class_id]] not in lec.competences)),
    "dostepnosc-prowadzacego": lambda ds, p: setattr(lecturers_of(ds)[x.lecturer_id], "availability", []),
    "blokady-zasobow": block_room,
    "limit-godzin-prowadzacego": lambda ds, p: setattr(lecturers_of(ds)[x.lecturer_id], "max_units_weekly", 0),
    "komplet-godzin": lambda ds, p: p.assignments.remove(x),
    "godziny-dnia": lambda ds, p: setattr(x, "start", "07:31"),
    "max-jednostek-dziennie": lambda ds, p: next(r for r in p.rules_snapshot.rules
                                                 if r.id == "max-jednostek-dziennie").params.update(maxUnits=1),
  }


def lecturers_of(ds):
  """Prowadzący po id, żeby zmieniać ich w kopii danych."""
  return {lec.id: lec for lec in ds.lecturers}


def test_every_injected_violation_is_detected(mini):
  """Każda reguła twarda wykrywa wstrzyknięte naruszenie, a reguły miękkie dają wartości policzone ręcznie."""
  ds0, plan0 = mini
  cases = _hard_cases(ds0, plan0)
  assert set(cases) == {r.id for r in plan0.rules_snapshot.rules if r.kind == "hard"}
  for rule_id in cases:
    ds, plan = ds0.model_copy(deep=True), plan0.model_copy(deep=True)
    fresh = _hard_cases(ds, plan)  # te same przydziały, ale w kopiach
    fresh[rule_id](ds, plan)
    report = validate(plan, ds)
    found = [v for v in report.violations if v.rule_id == rule_id]
    assert not report.valid and found, f"{rule_id} nie wykryła naruszenia"
    assert next(m for m in report.metrics if m.rule_id == rule_id).value == len(found)

  for suffix in ("\n", "\u0663"):  # końcowy znak nowej linii, cyfra spoza ASCII
    bad_id = plan0.model_copy(deep=True)
    bad_id.assignments[0].id += suffix
    assert any(v.rule_id == "spojnosc-planu" for v in validate(bad_id, ds0).violations), repr(suffix)

  # Blokady nie zależą od innych reguł i obejmują studentów podgrup: blokada laboratorium łamie wykład rocznika,
  # a blokada prowadzącego jest zgłaszana także przy wyłączonej dostępności i poza godzinami dnia.
  kind = {g.id: g.kind for g in ds0.groups}
  lab_group = next(g.id for g in ds0.groups if g.kind == "lab")
  lecture = next(a for a in plan0.assignments if kind[a.group_id] == "lecture")
  ds, plan = ds0.model_copy(deep=True), plan0.model_copy(deep=True)
  late = next(a for a in plan.assignments if a.id == lecture.id)
  late.start = "21:00"
  for r in plan.rules_snapshot.rules:
    r.enabled = r.id in ("blokady-zasobow", "spojnosc-planu")
  for scope in (Scope(group_ids=[lab_group]), Scope(lecturer_ids=[lecture.lecturer_id])):
    ds.calendar.exceptions.append(ResourceBlock(id=f"b{len(ds.calendar.exceptions)}", type="resourceBlock", scope=scope,
                                                from_=ds.calendar.semester_start, to=ds.calendar.semester_end))
  found = [v.message for v in validate(plan, ds).violations if v.rule_id == "blokady-zasobow" and lecture.id in v.assignment_ids]
  assert any(lab_group in msg for msg in found) and any("prowadzący" in msg for msg in found), found
  # Blokada z jawnymi godzinami równymi oknu dnia nie obejmuje spotkania o 21:00 (tylko blokada bez godzin to cały dzień).
  grid = ds0.config.time_grid
  ds.calendar.exceptions = [ResourceBlock(id="timed", type="resourceBlock", scope=Scope(room_ids=[late.room_id]),
                                          from_=ds.calendar.semester_start, to=ds.calendar.semester_end,
                                          from_time=grid.day_start, to_time=grid.day_end)]
  assert not [v for v in validate(plan, ds).violations if v.rule_id == "blokady-zasobow" and late.id in v.assignment_ids]
  ds.calendar.exceptions[0].from_time, ds.calendar.exceptions[0].to_time = "21:00", "22:00"
  assert [v for v in validate(plan, ds).violations if v.rule_id == "blokady-zasobow" and late.id in v.assignment_ids]

  # Dzień spotkania sprawdza się trybem grupy zajęć także przy wiszącym groupId.
  sunday = plan0.model_copy(deep=True)
  sunday.assignments[0].group_id, sunday.assignments[0].day = "NIE-MA", "Nd"
  assert any(v.rule_id == "godziny-dnia" for v in validate(sunday, ds0).violations)

  # Reguły miękkie na planie z dwóch wykładów dla całego rocznika: każda z 4 grup-liści widzi oba.
  kind = {g.id: g.kind for g in ds0.groups}
  x, y = [a.model_copy() for a in plan0.assignments if kind[a.group_id] == "lecture"][:2]
  near = {r.building_id: r.id for r in ds0.rooms if r.type == "lecture-hall"}
  b1, b2 = sorted(near)[:2]
  x.day = y.day = "Pn"
  x.start, x.room_id, y.room_id, y.lecturer_id = "08:00", near[b1], near[b2], x.lecturer_id
  y.start = to_hhmm(_end(ds0, x) + 200)
  plan = plan0.model_copy(update={"assignments": [x, y]})
  leaves = 4
  v = soft_metrics(plan, ds0)
  assert v["okienka-studentow"] == leaves * 200
  assert v["najdluzsze-okienko"] == leaves
  assert v["przejscia-miedzy-budynkami"] == leaves + 1  # 4 plany studentów + prowadzący
  assert v["rownomierny-rozklad"] == leaves * (x.units + y.units)
  assert v["pozne-zajecia"] == max(0, _end(ds0, y) - to_minutes("18:00"))
  late = plan.model_copy(deep=True)
  late.assignments[1].start = "18:30"
  assert soft_metrics(late, ds0)["pozne-zajecia"] == _end(ds0, late.assignments[1]) - to_minutes("18:30")
  assert soft_metrics(late, ds0, baseline=plan)["stabilnosc-planu"] == 1

  # Spotkanie zagnieżdżone w dłuższym: przerwę i okienko liczy się od końca dłuższego, także bez reguł kolizji.
  big, inner, after = (x.model_copy(update={"id": f"{x.class_id}#{n}"}) for n in (1, 2, 3))
  big.start, big.units, inner.start, inner.units = "08:00", 4, "09:00", 1
  after.start = to_hhmm(_end(ds0, big))  # przerwa 0 min po dłuższym, a długa po zagnieżdżonym
  nested = plan0.model_copy(deep=True, update={"assignments": [big, inner, after]})
  inner.room_id = near[b2]  # zagnieżdżone w innym budynku: bez przejścia, bo dłuższe trwa dalej w b1
  for r in nested.rules_snapshot.rules:
    r.enabled = r.id in ("przerwa-miedzy-zajeciami", "okienka-studentow", "najdluzsze-okienko", "przejscia-miedzy-budynkami")
  report = validate(nested, ds0)
  assert any(v.rule_id == "przerwa-miedzy-zajeciami" and v.assignment_ids == [big.id, after.id] for v in report.violations)
  assert {m.rule_id: m.value for m in report.metrics if m.kind == "soft"} == {
    "okienka-studentow": 0, "najdluzsze-okienko": 0, "przejscia-miedzy-budynkami": 0}

  # Tydzień B ma okienko, tydzień A nie: wartość to gorszy tydzień, raport podaje oba.
  ab = plan.model_copy(deep=True)
  ab.assignments[1].parity = "B"
  metric = next(m for m in validate(ab, ds0).metrics if m.rule_id == "okienka-studentow")
  assert metric.value == leaves * 200 and metric.by_week["A"]["total"] == 0 and metric.by_week["B"]["total"] == 800


def test_rules_are_data(mini, monkeypatch):
  """Wyłączenie reguły, zmiana parametru i nieznana reguła działają przez rulesSnapshot, bez zmian w kodzie."""
  ds, plan = mini
  broken = plan.model_copy(deep=True)
  a, b = broken.assignments[:2]
  b.day, b.start, b.room_id = a.day, a.start, a.room_id  # kolizja sal

  off = broken.model_copy(deep=True)
  next(r for r in off.rules_snapshot.rules if r.id == "kolizja-sal").enabled = False
  report = validate(off, ds)
  assert "kolizja-sal" not in {m.rule_id for m in report.metrics} | {v.rule_id for v in report.violations}
  assert any("kolizja-sal" in w for w in report.warnings)
  assert any(v.rule_id == "kolizja-sal" for v in validate(broken, ds).violations)

  # Zasady planu, a nie bieżącej konfiguracji: zmiana config.json nie zmienia oceny zapisanego planu.
  changed = ds.model_copy(deep=True)
  next(r for r in changed.config.rules if r.id == "max-jednostek-dziennie").params["maxUnits"] = 1
  assert validate(plan, changed).valid

  target = plan.model_copy(deep=True)
  next(r for r in target.rules_snapshot.rules if r.id == "okienka-studentow").target[0].max = -1
  assert not next(m for m in validate(target, ds).metrics if m.rule_id == "okienka-studentow").met

  def rule_of(p, rule_id):
    return next(r for r in p.rules_snapshot.rules if r.id == rule_id)

  bad_rules = [
    (lambda p: setattr(rule_of(p, "max-jednostek-dziennie"), "id", "nie-ma-takiej"), "nieznane reguły"),
    (lambda p: rule_of(p, "max-jednostek-dziennie").params.clear(), "brak parametru maxUnits"),
    (lambda p: p.rules_snapshot.rules.append(rule_of(p, "kolizja-sal").model_copy()), "powtórzone reguły: kolizja-sal"),
    (lambda p: setattr(rule_of(p, "okienka-studentow"), "kind", "hard"), "okienka-studentow \\(hard, obsługa: soft\\)"),
    (lambda p: setattr(rule_of(p, "kolizja-sal"), "kind", "soft"), "kolizja-sal \\(soft, obsługa: hard\\)"),
    (lambda p: p.rules_snapshot.time_grid.days_by_study_mode.pop("full-time"), "nie ma dni dla trybów: full-time"),
    (lambda p: p.rules_snapshot.time_grid.days_by_study_mode.update({"full-time": []}), "nie ma dni dla trybów: full-time"),
    (lambda p: setattr(rule_of(p, "kolizja-grup"), "target", []), "celem innym niż total = 0: kolizja-grup"),
    (lambda p: rule_of(p, "max-jednostek-dziennie").params.update(maxUnits="8"), "niepoprawny parametr maxUnits='8'"),
    (lambda p: rule_of(p, "najdluzsze-okienko").params.update(maxGapMinutes=float("inf")), "niepoprawny parametr maxGapMinutes"),
    (lambda p: (setattr(rule_of(p, "max-jednostek-dziennie"), "enabled", False),
                rule_of(p, "max-jednostek-dziennie").params.clear()), "brak parametru maxUnits"),
    (lambda p: (setattr(rule_of(p, "okienka-studentow"), "enabled", False),
                setattr(rule_of(p, "okienka-studentow"), "target", [Target(stat="nie-ma", max=1)])), "nieznana statystyka"),
  ]
  for mutate, message in bad_rules:
    p = plan.model_copy(deep=True)
    mutate(p)
    with pytest.raises(ConfigError, match=message):
      validate(p, ds)

  # Cel przy tygodniach A/B musi spełniać każdy tydzień, nie tylko ten z większym total.
  fn, unit = SOFT["pozne-zajecia"]
  monkeypatch.setitem(SOFT, "pozne-zajecia", (lambda ctx, rule: {"A": {"total": 10, "late": 1}, "B": {"total": 5, "late": 9}}, unit))
  monkeypatch.setitem(STATS, "pozne-zajecia", {"total", "late"})
  weeks = plan.model_copy(deep=True)
  rule_of(weeks, "pozne-zajecia").target = [Target(stat="late", max=2)]
  metric = next(m for m in validate(weeks, ds).metrics if m.rule_id == "pozne-zajecia")
  assert metric.stats == {"total": 10, "late": 1} and not metric.met
  monkeypatch.undo()

  # Sale zablokowane na cały semestr nie liczą się jako sale, które mieszczą grupę (jak brak-sali w percepcji).
  blocked = ds.model_copy(deep=True)
  c = blocked.classes[0]
  size = next(g.size for g in blocked.groups if g.id == c.group_id)
  fitting = [r.id for r in blocked.rooms if r.type == c.room_type and r.capacity >= size]
  blocked.calendar.exceptions.append(ResourceBlock(id="all", type="resourceBlock", from_=blocked.calendar.semester_start,
                                                   to=blocked.calendar.semester_end, scope=Scope(room_ids=fitting)))
  assert any(v.rule_id == "pojemnosc-sali" and v.class_ids == [c.id] for v in validate(plan, blocked).violations)
