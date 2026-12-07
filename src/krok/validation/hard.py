"""Reguły twarde (docs/etap1/kryteria.md, „Reguły twarde”). Wartość reguły = liczba naruszeń.

Każda funkcja dostaje kontekst i regułę z `rulesSnapshot` i zwraca listę naruszeń.
"""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator

from krok.model import Rule, Violation, to_hhmm, to_minutes
from krok.perception.measures import day_window

from .context import Context, Meeting, min_between, param, within

ID_PATTERN = re.compile(r"(?P<class_id>.+)#(?P<n>[1-9][0-9]*)")  # \d przepuściłby cyfry spoza ASCII


def _v(rule: Rule, message: str, meetings: Iterable[Meeting] = (), class_ids: Iterable[str] = ()) -> Violation:
  return Violation(rule_id=rule.id, kind=rule.kind, message=message,
                   assignment_ids=[m.a.id for m in meetings], class_ids=list(class_ids))


def _when(m: Meeting) -> str:
  return f"{m.a.day} {m.a.start}–{to_hhmm(m.end)}"


def _parity_ok(x: Meeting, y: Meeting) -> bool:
  """Spotkania A i B nie kolidują ze sobą, `every` koliduje z oboma."""
  return {x.a.parity, y.a.parity} != {"A", "B"}


def _overlapping(meetings: list[Meeting]) -> Iterator[tuple[Meeting, Meeting]]:
  """Pary nakładających się spotkań jednego dnia w zgodnej parzystości."""
  ms = sorted(meetings, key=lambda m: (m.start, m.index))
  for i, x in enumerate(ms):
    for y in ms[i + 1:]:
      if y.start >= x.end:
        break
      if _parity_ok(x, y):
        yield x, y


def _by(ctx: Context, key) -> dict[tuple, list[Meeting]]:
  out: dict[tuple, list[Meeting]] = defaultdict(list)
  for m in ctx.meetings:
    k = key(m)
    if k is not None:
      out[(m.a.day, k)].append(m)
  return out


def _consecutive(ctx: Context, plans: Iterable[str]) -> Iterator[tuple[Meeting, Meeting]]:
  """Kolejne zajęcia w planach studentów, prowadzących lub sal, w każdym tygodniu, bez powtórzeń.

  Para to (spotkanie kończące się najpóźniej spośród wcześniejszych, następne spotkanie), więc spotkanie
  zagnieżdżone w dłuższym nie ukrywa krótkiej przerwy po dłuższym, nawet przy wyłączonych regułach kolizji.
  Nakładające się spotkania nie tworzą pary (to kolizja).
  """
  seen = set()
  sources = {"students": ctx.students, "lecturers": ctx.lecturer_days, "rooms": ctx.room_days}
  for name in plans:
    for week in ctx.weeks:
      for days in sources[name][week].values():
        for ms in days.values():
          last = ms[0]
          for y in ms[1:]:
            if y.start >= last.end and (last.index, y.index) not in seen:
              seen.add((last.index, y.index))
              yield last, y
            if y.end > last.end:
              last = y


def spojnosc_planu(ctx: Context, rule: Rule) -> list[Violation]:
  out = []
  known = {"classId": ctx.classes, "groupId": ctx.groups, "lecturerId": ctx.lecturers, "roomId": ctx.rooms}
  for m in ctx.meetings:
    a, c = m.a, m.cls
    for kind, value in (("classId", a.class_id), ("groupId", a.group_id), ("lecturerId", a.lecturer_id),
                        ("roomId", a.room_id)):
      if value not in known[kind]:
        out.append(_v(rule, f"{a.id}: nieznane {kind} {value}", [m]))
    match = ID_PATTERN.fullmatch(a.id)  # match z $ przepuściłby końcowe "\n"
    if not match or match["class_id"] != a.class_id:
      out.append(_v(rule, f"id przydziału {a.id!r} nie ma postaci {a.class_id}#n (n ≥ 1)", [m]))
    if c is None:
      continue
    for name, got, want in (("groupId", a.group_id, c.group_id), ("units", a.units, c.units_per_meeting),
                            ("parity", a.parity, c.parity)):
      if got != want:
        out.append(_v(rule, f"{a.id}: {name} {got}, a zajęcia mają {want}", [m], [c.id]))
    if c.lecturer_id and a.lecturer_id != c.lecturer_id:
      out.append(_v(rule, f"{a.id}: prowadzący {a.lecturer_id}, a zajęcia mają przydział {c.lecturer_id}", [m], [c.id]))
  for aid, n in Counter(a.id for a in ctx.plan.assignments).items():
    if n > 1:
      out.append(_v(rule, f"id przydziału {aid} powtórzone {n} razy", [m for m in ctx.meetings if m.a.id == aid]))
  for cid, ms in ctx.by_class.items():
    lecturers = sorted({m.a.lecturer_id for m in ms})
    if len(lecturers) > 1:
      out.append(_v(rule, f"zajęcia {cid} mają różnych prowadzących: {', '.join(lecturers)}", ms, [cid]))
  return out


def kolizja_grup(ctx: Context, rule: Rule) -> list[Violation]:
  out = []
  for (day, _), ms in _by(ctx, lambda m: "grupy" if m.group else None).items():
    for x, y in _overlapping(ms):
      if y.group.id in ctx.related[x.group.id]:
        out.append(_v(rule, f"grupy {x.group.id} i {y.group.id} mają zajęcia naraz: {_when(x)} i {_when(y)}", [x, y]))
  return out


def _collisions(ctx: Context, rule: Rule, key, label: str) -> list[Violation]:
  out = []
  for (day, k), ms in _by(ctx, key).items():
    for x, y in _overlapping(ms):
      out.append(_v(rule, f"{label} {k} ma dwa spotkania naraz: {_when(x)} i {_when(y)}", [x, y]))
  return out


def kolizja_prowadzacych(ctx: Context, rule: Rule) -> list[Violation]:
  return _collisions(ctx, rule, lambda m: m.a.lecturer_id, "prowadzący")


def kolizja_sal(ctx: Context, rule: Rule) -> list[Violation]:
  return _collisions(ctx, rule, lambda m: m.a.room_id, "sala")


def przerwa_miedzy_zajeciami(ctx: Context, rule: Rule) -> list[Violation]:
  out = []
  for x, y in _consecutive(ctx, ("students", "lecturers", "rooms")):
    need = min_between(ctx.grid, y.start)
    if y.start - x.end < need:
      out.append(_v(rule, f"przerwa {y.start - x.end} min < {need} min między {_when(x)} i {_when(y)}", [x, y]))
  return out


def czas_przejscia(ctx: Context, rule: Rule) -> list[Violation]:
  out = []
  for x, y in _consecutive(ctx, ("students", "lecturers")):
    if not x.building or not y.building or x.building == y.building:
      continue
    need = min_between(ctx.grid, y.start) + ctx.state.travel[x.building][y.building]
    if y.start - x.end < need:
      out.append(_v(rule, f"przejście {x.building} → {y.building} wymaga {need:.1f} min, przerwa {y.start - x.end} min",
                    [x, y]))
  return out


def typ_sali(ctx: Context, rule: Rule) -> list[Violation]:
  return [_v(rule, f"{m.a.id}: sala {m.room.id} typu {m.room.type}, zajęcia wymagają {m.cls.room_type}", [m], [m.cls.id])
          for m in ctx.meetings if m.room and m.cls and m.room.type != m.cls.room_type]


def pojemnosc_sali(ctx: Context, rule: Rule) -> list[Violation]:
  out = [_v(rule, f"{m.a.id}: sala {m.room.id} ma {m.room.capacity} miejsc, grupa {m.group.id} {m.group.size} osób", [m])
         for m in ctx.meetings if m.room and m.group and m.room.capacity < m.group.size]
  by_type = ctx.enabled("typ-sali")
  # Sale dostępne w semestrze: bez zablokowanych na cały semestr, gdy blokady-zasobow jest włączona (percepcja #10).
  usable = [r for rooms in ctx.state.rooms_by_type.values() for r in rooms]
  for c in ctx.ds.classes:
    size = ctx.groups[c.group_id].size
    if not any(r.capacity >= size for r in usable if not by_type or r.type == c.room_type):
      where = f"typu {c.room_type} " if by_type else ""
      out.append(_v(rule, f"żadna sala {where}nie mieści grupy {c.group_id} ({size} osób)", class_ids=[c.id]))
  return out


def kompetencja_prowadzacego(ctx: Context, rule: Rule) -> list[Violation]:
  out = []
  for m in ctx.meetings:
    if not m.lecturer or not m.cls:
      continue
    subject = ctx.subjects[m.cls.subject_id]
    pool = subject.pool(m.cls.form)
    if subject.competence not in m.lecturer.competences:
      out.append(_v(rule, f"{m.a.id}: {m.lecturer.id} nie ma kompetencji {subject.competence}", [m], [m.cls.id]))
    elif pool is not None and m.lecturer.id not in pool:
      out.append(_v(rule, f"{m.a.id}: {m.lecturer.id} spoza puli {subject.id}/{m.cls.form}", [m], [m.cls.id]))
  return out


def dostepnosc_prowadzacego(ctx: Context, rule: Rule) -> list[Violation]:
  return [_v(rule, f"{m.a.id}: {m.lecturer.id} niedostępny {_when(m)}", [m])
          for m in ctx.meetings if m.lecturer and not within(ctx.lecturer_raw[m.lecturer.id].get(m.a.day, []), m)]


def blokady_zasobow(ctx: Context, rule: Rule) -> list[Violation]:
  """Blokady na cały semestr: spotkanie nachodzi na przedział wycięty blokadą sali, prowadzącego albo grupy,
  której studenci w nim uczestniczą (ona, jej przodkowie i podgrupy: wykład rocznika łamie blokadę laboratorium).
  Przedziały liczy percepcja (#10). Reguła nie zależy od `godziny-dnia` ani `dostepnosc-prowadzacego`."""
  window = day_window(ctx.grid)
  def hit(kind: str, rid: str, m: Meeting) -> bool:
    for s, e in ctx.state.block_cuts.get((kind, rid), []):
      if (s, e) == window:  # blokada całego dnia, także poza godzinami zajęć
        s, e = 0, math.inf
      if s < m.end and m.start < e:
        return True
    return False

  out = []
  for m in ctx.meetings:
    if m.room and hit("rooms", m.room.id, m):
      out.append(_v(rule, f"{m.a.id}: sala {m.room.id} zablokowana {_when(m)}", [m]))
    if m.lecturer and hit("lecturers", m.lecturer.id, m):
      out.append(_v(rule, f"{m.a.id}: prowadzący {m.lecturer.id} zablokowany {_when(m)}", [m]))
    group = ctx.group_of(m)
    blocked = sorted(g for g in ctx.related.get(group.id, ()) if hit("groups", g, m)) if group else []
    if blocked:
      more = f" i {len(blocked) - 3} innych" if len(blocked) > 3 else ""
      out.append(_v(rule, f"{m.a.id}: zablokowane grupy {', '.join(blocked[:3])}{more} {_when(m)}", [m]))
  return out


def limit_godzin_prowadzacego(ctx: Context, rule: Rule) -> list[Violation]:
  over: dict[str, list[str]] = defaultdict(list)
  for week in ctx.weeks:
    units = Counter()
    for m in ctx.meetings:
      if m.lecturer and m.in_week(week):
        units[m.lecturer.id] += m.a.units
    for lid, n in units.items():
      if n > ctx.lecturers[lid].max_units_weekly:
        over[lid].append(f"{n}" if week == "every" else f"{n} w tygodniu {week}")
  return [_v(rule, f"{lid}: {' i '.join(w)} jednostek, limit {ctx.lecturers[lid].max_units_weekly}",
             [m for m in ctx.meetings if m.a.lecturer_id == lid]) for lid, w in over.items()]


def komplet_godzin(ctx: Context, rule: Rule) -> list[Violation]:
  out = []
  for c in ctx.ds.classes:
    ms = ctx.by_class.get(c.id, [])
    need = c.meetings_per_week
    for k in range(len(ms), need):
      out.append(_v(rule, f"zajęcia {c.id}: brak spotkania {k + 1} z {need}", class_ids=[c.id]))
    for m in ms[need:]:
      out.append(_v(rule, f"zajęcia {c.id}: nadmiarowe spotkanie ({len(ms)} zamiast {need})", [m], [c.id]))
  return out


def godziny_dnia(ctx: Context, rule: Rule) -> list[Violation]:
  grid = ctx.grid
  start, end = day_window(grid)
  allowed = None if grid.allowed_start_times is None else {to_minutes(t) for t in grid.allowed_start_times}
  out = []
  for m in ctx.meetings:
    why = []
    group = ctx.group_of(m)
    if group and m.a.day not in ctx.mode_days(group.id):
      why.append(f"dzień {m.a.day} spoza trybu {ctx.group_mode[group.id]}")
    elif not group and m.a.day not in grid.days:
      why.append(f"dzień {m.a.day} spoza timeGrid.days")
    if m.start < start:
      why.append(f"start przed {grid.day_start}")
    if m.end > end:
      why.append(f"koniec {to_hhmm(m.end)} po {grid.day_end}")
    if allowed is not None and m.start not in allowed:
      why.append(f"start {m.a.start} spoza allowedStartTimes")
    elif allowed is None and (m.start - start) % grid.start_step_minutes:
      why.append(f"start {m.a.start} niezgodny z krokiem {grid.start_step_minutes} min od {grid.day_start}")
    if why:
      out.append(_v(rule, f"{m.a.id}: {', '.join(why)}", [m]))
  return out


def max_jednostek_dziennie(ctx: Context, rule: Rule) -> list[Violation]:
  limit = param(rule, "maxUnits")
  over: dict[tuple[str, str], tuple[int, list[Meeting]]] = {}
  for week in ctx.weeks:
    for leaf, days in ctx.students[week].items():
      for day, ms in days.items():
        n = sum(m.a.units for m in ms)
        if n > limit and n > over.get((leaf, day), (0, []))[0]:
          over[(leaf, day)] = (n, ms)
  return [_v(rule, f"grupa {leaf} w dniu {day}: {n} jednostek, limit {limit}", ms) for (leaf, day), (n, ms) in over.items()]


HARD = {
  "spojnosc-planu": spojnosc_planu,
  "kolizja-grup": kolizja_grup,
  "kolizja-prowadzacych": kolizja_prowadzacych,
  "kolizja-sal": kolizja_sal,
  "przerwa-miedzy-zajeciami": przerwa_miedzy_zajeciami,
  "czas-przejscia": czas_przejscia,
  "typ-sali": typ_sali,
  "pojemnosc-sali": pojemnosc_sali,
  "kompetencja-prowadzacego": kompetencja_prowadzacego,
  "dostepnosc-prowadzacego": dostepnosc_prowadzacego,
  "blokady-zasobow": blokady_zasobow,
  "limit-godzin-prowadzacego": limit_godzin_prowadzacego,
  "komplet-godzin": komplet_godzin,
  "godziny-dnia": godziny_dnia,
  "max-jednostek-dziennie": max_jednostek_dziennie,
}
