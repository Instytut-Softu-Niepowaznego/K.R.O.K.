from fastapi.testclient import TestClient

from krok.api import create_app
from krok.generator import generate, load_preset
from krok.model import to_minutes


def test_page_gets_complete_week_for_every_group_lecturer_and_room():
  ds = generate(load_preset("mini")).dataset
  view = TestClient(create_app(ds)).get("/api/plan").json()

  assert view["result"]["status"] in ("optimal", "feasible") and view["report"]["valid"]
  assert {m["ruleId"] for m in view["report"]["metrics"]} <= view["ruleNames"].keys()
  meetings = view["meetings"]
  assert {m["id"] for m in meetings} == {i for c in ds.classes for i in c.meeting_ids}
  assert all(to_minutes(m["end"]) - to_minutes(m["start"]) >= 45 * m["units"] for m in meetings)
  assert {m["lecturerId"] for m in meetings} == {x["id"] for x in view["lecturers"]}
  assert {m["roomId"] for m in meetings} == {r["id"] for r in view["rooms"]}

  leaves = [g for g in view["groups"] if g["isLeaf"]]
  assert len(leaves) == 4
  for leaf in leaves:
    week = [m for m in meetings if m["groupId"] in leaf["withAncestors"]]
    assert {m["form"] for m in week} == {"W", "C", "L"}
    assert {m["subject"] for m in week} == {s.name for s in ds.subjects}
