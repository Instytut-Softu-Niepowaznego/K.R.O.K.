from krok.knowledge.catalog import RULES
from krok.model import Dataset, Day, Form, GroupKind, Parity, PlanReport, SolveResult, to_hhmm, to_minutes
from krok.model.base import Id, Model, Time
from krok.perception import build_state
from krok.validation import meeting_end, validate

KIND_LABELS: dict[GroupKind, str] = {
  "cohort": "Cały rocznik", "lecture": "Grupa wykładowa", "exercise": "Grupa ćwiczeniowa", "lab": "Grupa laboratoryjna",
  "project": "Grupa projektowa",
}
MODE_LABELS = {"full-time": "dzienne", "part-time": "zaoczne"}


class MeetingView(Model):
  id: str
  subject: str
  form: Form
  group_id: Id
  lecturer_id: Id
  room_id: Id
  day: Day
  start: Time
  end: Time
  units: int
  parity: Parity


class GroupView(Model):
  id: Id
  label: str
  program: str
  size: int
  is_leaf: bool
  with_ancestors: list[Id]


class LecturerView(Model):
  id: Id
  name: str


class RoomView(Model):
  id: Id
  building: str
  capacity: int


class PlanView(Model):
  result: SolveResult
  report: PlanReport | None
  rule_names: dict[Id, str]
  meetings: list[MeetingView]
  groups: list[GroupView]
  lecturers: list[LecturerView]
  rooms: list[RoomView]


def plan_view(ds: Dataset, result: SolveResult) -> PlanView:
  meetings = _meetings(ds, result)
  used_lecturers = {m.lecturer_id for m in meetings}
  used_rooms = {m.room_id for m in meetings}
  buildings = {b.id: b.name for b in ds.buildings}
  return PlanView(
    result=result,
    report=validate(result.plan, ds) if result.plan else None,
    rule_names={rule_id: info.name for rule_id, info in RULES.items()},
    meetings=meetings,
    groups=_groups(ds),
    lecturers=[LecturerView(id=x.id, name=x.name) for x in ds.lecturers if x.id in used_lecturers],
    rooms=[RoomView(id=r.id, building=buildings[r.building_id], capacity=r.capacity) for r in ds.rooms if r.id in used_rooms],
  )


def _meetings(ds: Dataset, result: SolveResult) -> list[MeetingView]:
  if result.plan is None:
    return []
  grid = result.plan.rules_snapshot.time_grid
  classes = {c.id: c for c in ds.classes}
  subjects = {s.id: s.name for s in ds.subjects}
  return [
    MeetingView(id=a.id, subject=subjects[classes[a.class_id].subject_id], form=classes[a.class_id].form, group_id=a.group_id,
                lecturer_id=a.lecturer_id, room_id=a.room_id, day=a.day, start=a.start,
                end=to_hhmm(meeting_end(grid, to_minutes(a.start), a.units)), units=a.units, parity=a.parity)
    for a in result.plan.assignments
  ]


def _groups(ds: Dataset) -> list[GroupView]:
  state = build_state(ds)
  leaves = {g.id for g in state.leaf_groups}
  groups = {g.id: g for g in ds.groups}
  programs = {p.id: p for p in ds.programs}
  fields = {f.id: f.name for f in ds.fields}

  def view(group_id: str) -> GroupView:
    group = groups[group_id]
    ancestors = list(state.ancestors[group_id])
    cohort = next(groups[i] for i in ancestors if groups[i].kind == "cohort")
    program = programs[group.program_id]
    number = "" if group.kind == "cohort" else f" {group.id.rsplit('-', 1)[-1]}"
    return GroupView(
      id=group.id, label=f"{KIND_LABELS[group.kind]}{number}", size=group.size, is_leaf=group.id in leaves,
      program=f"{fields[program.field_id]} {program.degree}., {MODE_LABELS[program.study_mode]}, semestr {cohort.semester}",
      with_ancestors=ancestors)

  return [view(g.id) for g in ds.groups]
