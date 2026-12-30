"""Stan otoczenia i raport wykonalności (#10)."""
import datetime as dt

import pytest

from krok.generator import generate, load_preset
from krok.model import Availability, Building, ResourceBlock, Scope
from krok.perception import analyze, build_state, travel_minutes


def data(name: str = "mini"):
  """Czyste dane presetu."""
  return generate(load_preset(name)).dataset


def codes(report, severity="error") -> set[str]:
  """Kody problemów o danej wadze z raportu."""
  return {p.code for p in report.problems if p.severity == severity}


def full_block(ds, bid: str, **scope) -> ResourceBlock:
  """Blokada zasobów na cały semestr."""
  return ResourceBlock(id=bid, type="resourceBlock", from_=ds.calendar.semester_start, to=ds.calendar.semester_end,
                       scope=Scope(**scope))


def rule(ds, rule_id: str):
  """Reguła z konfiguracji o podanym id."""
  return next(r for r in ds.config.rules if r.id == rule_id)


def test_travel_minutes_formula_from_criteria():
  """Przykład z kryteriów: 0,4 km × 1,3 / 5 km/h × 60 ≈ 6 min."""
  ds = data()
  a = Building(id="A", name="A", lat=50.0, lon=17.9, faculty_ids=["WJ"])
  b = Building(id="B", name="B", lat=50.0 + 0.4 / 111.195, lon=17.9, faculty_ids=["WJ"])
  assert travel_minutes(a, b, ds.config) == pytest.approx(0.4 * 1.3 / 5 * 60, abs=0.01)


def test_clean_presets_have_no_obstacles_across_seeds():
  """Typowe dane z generatora da się ułożyć. Regresje: wydzial/35 (dwie pule z tymi samymi osobami przekraczały limit),
  mini/domyślne, mini/36, kierunek/7 (pula z jedną osobą i przedmiot, którego kompetencję ma tylko ona)."""
  runs = [("mini", s) for s in (*range(15), None, 36)] + [("kierunek", s) for s in range(15)] + [("wydzial", s) for s in (None, 35, 42)]
  for name, seed in runs:
    _, report = analyze(generate(load_preset(name), seed).dataset)
    assert report.errors == 0, (name, seed, [p.message for p in report.problems if p.severity == "error"])


# Przypadek brzegowy, który jest przeszkodą → kod problemu w raporcie.
EXPECTED = {"grupa-wieksza-od-sal": "brak-sali", "przedmiot-bez-prowadzacego": "brak-kompetencji",
            "prowadzacy-bez-dostepnosci": "brak-dostepnego-prowadzacego", "limit-ponizej-obciazenia": "limit-prowadzacego",
            "zajecia-dluzsze-niz-dostepnosc": "brak-dostepnego-prowadzacego",
            "pula-niedostepna": "brak-dostepnego-prowadzacego", "pula-za-maly-limit": "limit-puli",
            "odpracowanie-w-dniu-wolnym": "odpracowanie-w-dniu-wolnym"}
NOT_OBSTACLES = ("zajecia-1-jednostkowe", "zajecia-ab", "prowadzacy-dzienne-i-zaoczne")


def test_edge_cases_are_detected_across_seeds():
  """Na każdym ziarnie każdy przypadek będący przeszkodą trafia do raportu, a pozostałe nie dają błędów."""
  preset = load_preset("edge-cases")
  for seed in range(40):
    r = generate(preset, seed)
    _, report = analyze(r.dataset)
    assert report.verdict == "infeasible", seed
    for case in r.meta["edgeCases"]:
      if code := EXPECTED.get(case["case"]):
        ids = set(case["ids"])
        assert any(p.code == code and ids & (set(p.ids) | set(p.class_ids)) for p in report.problems), (seed, case)
    big = next(c["ids"][0] for c in r.meta["edgeCases"] if c["case"] == "grupa-wieksza-od-sal")
    flagged = {cid for p in report.problems if p.severity == "error" and big not in p.ids for cid in p.class_ids}
    for case in r.meta["edgeCases"]:
      if case["case"] in NOT_OBSTACLES:
        assert not set(case["ids"]) & flagged, (seed, case)


def _few_lab_rooms(ds):
  """Jedna sala lab-it i zajęcia dzienne tylko w poniedziałek."""
  keep = next(r for r in ds.rooms if r.type == "lab-it")
  ds.rooms = [r for r in ds.rooms if r.type != "lab-it" or r is keep]
  ds.config.time_grid.days_by_study_mode["full-time"] = ["Pn"]


def _daily_limit(ds):
  """Limit 1 jednostki dziennie."""
  rule(ds, "max-jednostek-dziennie").params["maxUnits"] = 1


def _short_day(ds):
  """Dzień zajęć kończy się o 08:30."""
  ds.config.time_grid.day_end = "08:30"


def _low_limits(ds):
  """Każdy prowadzący ma limit 1 jednostki tygodniowo."""
  for lec in ds.lecturers:
    lec.max_units_weekly = 1


def _blocked_cohort(ds):
  """Rocznik zablokowany na cały semestr."""
  cohort = next(g for g in ds.groups if g.kind == "cohort")
  ds.calendar.exceptions.append(full_block(ds, "g", group_ids=[cohort.id]))


def _pinned_outsider(ds):
  """Zajęcia przypisane prowadzącemu bez kompetencji przedmiotu."""
  c = ds.classes[0]
  subject = next(s for s in ds.subjects if s.id == c.subject_id)
  subject.lecturer_pools = None
  c.lecturer_id = next(lec for lec in ds.lecturers if subject.competence not in lec.competences).id


def _competence_two_hours(ds):
  """Prowadzący z kompetencją programowanie mają tylko 2 godziny w tygodniu."""
  for lec in ds.lecturers:
    if "programowanie" in lec.competences:
      lec.availability = [Availability(day="Pn", from_="08:00", to="10:00")]  # jedno spotkanie 95 min, nie więcej


def _shared_lecturer(ds):
  """Jedna osoba ma jedyną kompetencję przedmiotu A i jest całą pulą przedmiotu B. Każdy osobno mieści się w jej
  limicie, razem nie."""
  a, b = ds.subjects[:2]
  lec = ds.lecturers[0]
  for other in ds.lecturers[1:]:
    other.competences = [c for c in other.competences if c != a.competence]
  lec.competences = sorted({*lec.competences, a.competence, b.competence})
  lec.availability = [Availability(day=d, from_="07:30", to="20:00") for d in ("Pn", "Wt", "Śr", "Cz", "Pt")]
  a.lecturer_pools = None
  b.lecturer_pools = {c.form: [lec.id] for c in ds.classes if c.subject_id == b.id}
  need = {sid: sum(c.units_per_week for c in ds.classes if c.subject_id == sid) for sid in (a.id, b.id)}
  lec.max_units_weekly = max(need.values())


def _long_class_one_lecturer(ds):
  """Przedmiot z dwiema osobami z kompetencją: krótkie zajęcia może prowadzić każda, a 4-jednostkowe mieszczą się
  tylko w dostępności A, której limit jest mniejszy. Kontrole puli, kompetencji i trybu tego nie widzą."""
  s = ds.subjects[0]
  s.lecturer_pools = None
  long = next(c for c in ds.classes if c.subject_id == s.id)
  long.units_per_week = long.units_per_meeting = 4
  a = next(lec for lec in ds.lecturers if s.competence in lec.competences)
  b = next(lec for lec in ds.lecturers if lec is not a)
  for lec in ds.lecturers:
    lec.competences = [c for c in lec.competences if c != s.competence or lec is a]
  b.competences.append(s.competence)
  a.availability = [Availability(day=d, from_="07:30", to="20:00") for d in ("Pn", "Wt", "Śr", "Cz", "Pt")]
  b.availability = [Availability(day=d, from_="08:00", to="09:50") for d in ("Pn", "Wt", "Śr", "Cz", "Pt")]  # 2 jednostki
  a.max_units_weekly, b.max_units_weekly = 3, 40


def test_shared_limit_does_not_repeat_reported_overload():
  """Przeciążenie przydziałem na sztywno zgłasza limit-prowadzacego. Zbiór osób, który przekracza limit tylko
  przez to przeciążenie, nie dostaje drugiego błędu limit-wspolnych-prowadzacych."""
  ds = data()
  week = [Availability(day=d, from_="07:30", to="20:00") for d in ("Pn", "Wt", "Śr", "Cz", "Pt")]
  a, b = ds.subjects[:2]
  p, q = ds.lecturers[:2]
  for lec in ds.lecturers:
    lec.competences = [c for c in lec.competences if c != b.competence]
  p.competences = sorted({*p.competences, a.competence, b.competence})
  q.competences = sorted({*q.competences, b.competence})
  p.availability = q.availability = week
  a.lecturer_pools = b.lecturer_pools = None
  pinned = next(c for c in ds.classes if c.subject_id == a.id)
  pinned.lecturer_id = p.id
  p.max_units_weekly = pinned.units_per_week - 1  # sam przydział przekracza limit P
  # Limit {P, Q} o 1 mniejszy niż wszystkie zajęcia, które mogą poprowadzić tylko P lub Q: bez przydziału P mieszczą się.
  only_pq = [i for i in build_state(ds).classes.values() if i.available and set(i.available) <= {p.id, q.id}]
  need = max(sum(i.cls.units_per_week for i in only_pq if i.in_week(w)) for w in ("A", "B"))
  q.max_units_weekly = need - 1 - p.max_units_weekly
  report = codes(analyze(ds)[1])
  assert "limit-prowadzacego" in report and "limit-wspolnych-prowadzacych" not in report, sorted(report)


@pytest.mark.parametrize("preset, broken, code", [
  ("mini", _few_lab_rooms, "za-malo-sal"),
  ("mini", _daily_limit, "spotkanie-ponad-limit-dzienny"),
  ("mini", _short_day, "zajecia-dluzsze-niz-dzien"),
  ("mini", _low_limits, "limit-kompetencji"),
  ("mini", _blocked_cohort, "zablokowana-grupa"),
  ("mini", _pinned_outsider, "przydzial-bez-kompetencji"),
  ("kierunek", _competence_two_hours, "za-malo-czasu-kompetencji"),
  ("mini", _shared_lecturer, "limit-wspolnych-prowadzacych"),
  ("mini", _long_class_one_lecturer, "limit-wspolnych-prowadzacych"),
], ids=lambda x: x.__name__.strip("_") if callable(x) else None)
def test_each_obstacle_is_detected(preset, broken, code):
  """Celowo zepsute dane dają w raporcie właściwy kod przeszkody."""
  ds = data(preset)
  broken(ds)
  _, report = analyze(ds)
  assert code in codes(report), sorted(codes(report))


def test_rules_from_config_switch_checks():
  """Wyłączona reguła w konfiguracji przestaje być przeszkodą."""
  ds = data("edge-cases")
  rule(ds, "pojemnosc-sali").enabled = False
  _, report = analyze(ds)
  assert "brak-sali" not in codes(report) and "brak-sali" in codes(report, "warning")

  ds = data("edge-cases")
  rule(ds, "komplet-godzin").enabled = False  # plan może pominąć zajęcia
  assert analyze(ds)[1].verdict == "no-obstacles-found"

  ds = data()
  ds.calendar.exceptions.append(full_block(ds, "w", room_ids=[r.id for r in ds.rooms]))
  assert analyze(ds)[1].verdict == "infeasible"
  rule(ds, "blokady-zasobow").enabled = False
  assert analyze(ds)[1].verdict == "no-obstacles-found"


def test_long_blocks_in_period_apply_and_short_blocks_are_ignored():
  ds = data()
  only_lec = next(lec.id for lec in ds.lecturers if lec.competences == ["systemy-operacyjne"])
  start = dt.date(2026, 11, 2)
  end = dt.date(2026, 11, 29)
  long_block = ResourceBlock(id="ill-28", type="resourceBlock", from_=start, to=end, scope=Scope(lecturer_ids=[only_lec]))
  short_block = ResourceBlock(id="ill-13", type="resourceBlock", from_=start, to=start + dt.timedelta(days=12),
                              scope=Scope(lecturer_ids=[only_lec]))

  ds_long = ds.model_copy(update={"calendar": ds.calendar.model_copy(update={"exceptions": [*ds.calendar.exceptions, long_block]})})
  assert analyze(ds_long)[1].verdict == "infeasible"
  assert analyze(ds_long, period=(start, end))[1].verdict == "infeasible"
  assert analyze(ds_long, period=(end + dt.timedelta(days=1), end + dt.timedelta(days=14)))[1].verdict == "no-obstacles-found"

  ds_short = ds.model_copy(update={"calendar": ds.calendar.model_copy(update={"exceptions": [*ds.calendar.exceptions, short_block]})})
  assert analyze(ds_short, period=(start, end))[1].verdict == "no-obstacles-found"
  ds_short_strict = ds_short.model_copy(update={"config": ds_short.config.model_copy(update={"long_change_min_days": 1})})
  assert analyze(ds_short_strict, period=(start, end))[1].verdict == "infeasible"
