import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from krok.model import (Building, Calendar, Class, Config, Decision, Faculty, Group, Lecturer, Plan, PlanReport, Program,
                        Room, RulesSnapshot, SavedPlan, ScheduledMeeting, SolveResult, StudyField, Subject, reference_errors)
from krok.model.config import BreakOverride, Rule
from krok.model.calendar import ResourceBlock
from krok.model.events import RoomUnavailablePayload
from krok.generator import generate, load_preset

DOCS = Path(__file__).parent.parent / "docs" / "etap1"


def doc_examples(name: str = "model-domeny.md", abbreviated: bool = False) -> list[dict]:
  """Bloki JSON z dokumentu w docs/etap1. Skrócone przykłady z "..." tylko przy `abbreviated=True`."""
  blocks = re.findall(r"```json\n(.*?)```", (DOCS / name).read_text(encoding="utf-8"), re.S)
  return [json.loads(b) for b in blocks if abbreviated or '"..."' not in b]


def test_doc_examples_match_model():
  """Przykłady ze specyfikacji muszą przechodzić walidację — inaczej model i docs się rozjechały."""
  ex = doc_examples()
  cfg = Config.model_validate({"timeGrid": ex[1]["timeGrid"], "roomTypes": ["lab-it"], "walkingSpeedKmh": 5,
                               "routeFactor": 1.3, "rules": ex[0]["rules"]})
  Calendar.model_validate(ex[2]["calendar"])
  for cls, key in [(Faculty, "faculties"), (StudyField, "fields"), (Program, "programs"), (Group, "groups")]:
    for item in ex[3][key]:
      cls.model_validate(item)
  Building.model_validate(ex[4])
  Room.model_validate(ex[5])
  Lecturer.model_validate(ex[6])
  Subject.model_validate(ex[7])
  Class.model_validate(ex[8])

  # Przykład planu ma skrócony rulesSnapshot: klucze z docs muszą być polami modelu, a reszta przejść walidację.
  plan = next(b for b in doc_examples(abbreviated=True) if "assignments" in b)
  snapshot = RulesSnapshot.from_config(cfg).model_dump(mode="json")
  assert set(plan["rulesSnapshot"]) == set(snapshot)
  parsed = Plan.model_validate({**plan, "rulesSnapshot": snapshot})
  assert Plan.model_validate_json(parsed.model_dump_json()) == parsed

  # Wartości, które inaczej cicho nic by nie robiły albo wywracały percepcję, odpadają już przy wczytaniu.
  rule = {"id": "max-jednostek-dziennie", "kind": "hard"}
  period = {"from": "2026-10-01", "to": "2026-10-02", "fromTime": "22:00", "toTime": "06:00"}
  for cls, data in [(Rule, {**rule, "params": {"maxUnits": "8"}}), (Rule, rule),
                    (Rule, {"id": "najdluzsze-okienko", "kind": "soft", "params": {"maxGapMinutes": float("inf")}}),
                    (ResourceBlock, {"id": "b", "type": "resourceBlock", **period}),
                    (RoomUnavailablePayload, {"roomId": "P1-102", **period}),
                    (BreakOverride, {"from": "12:00", "to": "12:00"})]:
    with pytest.raises(ValidationError):
      cls.model_validate(data)


def test_planning_formats_accept_doc_examples_and_reject_contradictions():
  examples = doc_examples(abbreviated=True)
  config = Config.model_validate({**doc_examples()[0], **doc_examples()[1], "roomTypes": [], "walkingSpeedKmh": 5, "routeFactor": 1.3})
  assert config.long_change_min_days == 14
  plan = {"planId": "p", "rulesSnapshot": RulesSnapshot.from_config(config).model_dump(mode="json")}
  saved = {**next(e for e in examples if "approvedAt" in e), "plan": plan}
  failed = next(e for e in examples if "solveSeconds" in e)
  decision = next(e for e in examples if "whatHappened" in e)
  meeting = next(e for e in examples if "exceptionIds" in e)
  keep = {**decision, "reaction": "keepPlan", "proposedPlanId": None, "status": "approved", "resolvedAt": decision["createdAt"]}
  build = {**decision, "eventId": None, "reaction": None, "chosenBy": "planner"}
  for cls, data in [(SavedPlan, saved), (SolveResult, failed), (SolveResult, {"status": "optimal", "plan": plan, "solveSeconds": 1}),
                    (Decision, decision), (Decision, keep), (Decision, build), (ScheduledMeeting, meeting)]:
    parsed = cls.model_validate(data)
    assert cls.model_validate_json(parsed.model_dump_json()) == parsed

  for cls, data in [(SavedPlan, {**saved, "approvedAt": None}), (SavedPlan, {**saved, "to": "2026-01-01"}),
                    (SolveResult, {**failed, "status": "feasible"}), (SolveResult, {**failed, "plan": plan}),
                    (SolveResult, {**failed, "status": "unknown"}),
                    (SolveResult, {"status": "optimal", "plan": plan, "solveSeconds": 1, "optimalityGap": 0.5}),
                    (Decision, {**decision, "reaction": None}),
                    (Decision, {**decision, "status": "approved"}), (Decision, {**keep, "status": "pending", "resolvedAt": None}),
                    (Decision, {**keep, "proposedPlanId": "p"}), (Decision, {**keep, "resolvedAt": "2027-01-01T12:00:00"}),
                    (ScheduledMeeting, {**meeting, "status": "moved"})]:
    with pytest.raises(ValidationError):
      cls.model_validate(data)


def test_criteria_config_matches_model():
  """Pełna lista reguł z kryteriów (#3) przechodzi walidację i jest tą samą listą co w bazowym config.json.
  Przykład raportu z kryteriów pasuje do modelu raportu walidatora (#36)."""
  crit, report = doc_examples("kryteria.md")
  PlanReport.model_validate(report)
  cfg = Config.model_validate({"timeGrid": doc_examples()[1]["timeGrid"], "roomTypes": ["lab-it"], **crit})
  base = json.loads((Path(__file__).parent.parent / "src/krok/data/wj/config.json").read_text(encoding="utf-8"))
  assert Config.model_validate(base).rules == cfg.rules
  assert base["routeFactor"] == crit["routeFactor"] and base["walkingSpeedKmh"] == crit["walkingSpeedKmh"]


def test_reference_errors_finds_broken_references():
  """`reference_errors` zgłasza wiszące odwołania, duplikaty id, cykl grup, błędne pule prowadzących i tryb bez dni."""
  ds = generate(load_preset("mini")).dataset
  ds.classes[0].group_id = "NIE-MA"
  ds.rooms.append(ds.rooms[0])
  a, b = [g for g in ds.groups if g.kind == "exercise"][:2]
  a.parent_id, b.parent_id = b.id, a.id
  subject = ds.subjects[0]
  outsider = next(lec for lec in ds.lecturers if subject.competence not in lec.competences)
  insider = next(lec for lec in ds.lecturers if subject.competence in lec.competences)
  pinned = next(c for c in ds.classes if c.subject_id == subject.id)
  subject.lecturer_pools = {"P": [outsider.id, "P-9999"], pinned.form: [insider.id]}
  pinned.lecturer_id = outsider.id
  ds.config.time_grid.days_by_study_mode["full-time"] = []

  errors = "\n".join(reference_errors(ds))
  assert "nieznane groupId NIE-MA" in errors
  assert f"zduplikowane id {ds.rooms[0].id}" in errors
  assert "cykl" in errors
  assert f"{outsider.id} nie ma kompetencji {subject.competence}" in errors
  assert "nieznane lecturerId P-9999" in errors
  assert f"lecturerId {outsider.id} spoza puli {subject.id}/{pinned.form}" in errors
  assert "config: tryb full-time nie ma dni w timeGrid.daysByStudyMode" in errors
