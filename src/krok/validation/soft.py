"""Reguły miękkie (docs/etap1/kryteria.md, „Reguły miękkie”).

Każda funkcja zwraca statystyki dla każdego tygodnia z `ctx.weeks`: `{tydzień: {"total": ..., ...}}`.
Wartość reguły to `total` gorszego tygodnia (wybiera go `core`).
"""

from collections.abc import Iterator

from krok.model import Rule, to_minutes

from .context import Context, Days, Meeting, param

Stats = dict[str, float]


def _mean(total: float, n: int) -> float:
  return total / n if n else 0.0


def _gaps(days: Days) -> Iterator[int]:
  """Przerwy między zajętymi przedziałami planu: od najpóźniejszego dotychczasowego końca do startu następnych zajęć.
  Spotkanie zagnieżdżone w dłuższym albo z nim kolidujące nie wydłuża okienka."""
  for ms in days.values():
    end = ms[0].end
    for m in ms[1:]:
      if m.start >= end:
        yield m.start - end
      end = max(end, m.end)


def _per_leaf(ctx: Context, week: str, value) -> Stats:
  """Wartość liczona dla każdej grupy-liścia, zsumowana: total, średnia i maksimum na grupę-liść."""
  per = [value(leaf, days) for leaf, days in ctx.students[week].items()]
  return {"total": float(sum(per)), "meanPerLeafGroup": _mean(sum(per), len(per)), "maxPerLeafGroup": float(max(per, default=0))}


def okienka_studentow(ctx: Context, rule: Rule) -> dict[str, Stats]:
  tolerance = param(rule, "toleranceMinutes")
  return {w: _per_leaf(ctx, w, lambda leaf, days: sum(g for g in _gaps(days) if g > tolerance)) for w in ctx.weeks}


def najdluzsze_okienko(ctx: Context, rule: Rule) -> dict[str, Stats]:
  longest = param(rule, "maxGapMinutes")
  return {w: _per_leaf(ctx, w, lambda leaf, days: sum(g >= longest for g in _gaps(days))) for w in ctx.weeks}


def _changes(ms: list[Meeting]) -> int:
  """Zmiany budynku między kolejnymi zajęciami, w parach jak przerwy (`hard._consecutive`): od spotkania kończącego
  się najpóźniej. Spotkanie zagnieżdżone albo kolidujące nie tworzy przejścia."""
  changes, last = 0, ms[0]
  for y in ms[1:]:
    if y.start >= last.end and last.building and y.building and last.building != y.building:
      changes += 1
    if y.end > last.end:
      last = y
  return changes


def przejscia_miedzy_budynkami(ctx: Context, rule: Rule) -> dict[str, Stats]:
  limit = param(rule, "maxPerDay")
  out = {}
  for w in ctx.weeks:
    per_day = [_changes(ms) for days in ctx.students[w].values() for ms in days.values()]
    per_day += [_changes(ms) for lid, days in ctx.lecturer_days[w].items() if lid in ctx.lecturers for ms in days.values()]
    leaf_days = sum(len(ctx.mode_days(leaf)) for leaf in ctx.students[w])
    total = sum(per_day)
    out[w] = {"total": float(total), "meanPerLeafGroupDay": _mean(total, leaf_days),
              "daysOverMaxPerDay": float(sum(n > limit for n in per_day))}
  return out


def budynek_macierzysty(ctx: Context, rule: Rule) -> dict[str, Stats]:
  out = {}
  for w in ctx.weeks:
    ms = [m for m in ctx.meetings if m.in_week(w)]
    away = sum(m.a.units for m in ms if m.room and m.lecturer and m.room.building_id != m.lecturer.home_building_id)
    out[w] = {"total": float(away), "shareOfUnits": _mean(away, sum(m.a.units for m in ms))}
  return out


def rownomierny_rozklad(ctx: Context, rule: Rule) -> dict[str, Stats]:
  def spread(leaf: str, days: Days) -> int:
    per_day = [sum(m.a.units for m in days.get(d, [])) for d in ctx.mode_days(leaf)]
    return max(per_day) - min(per_day) if per_day else 0
  return {w: _per_leaf(ctx, w, spread) for w in ctx.weeks}


def pozne_zajecia(ctx: Context, rule: Rule) -> dict[str, Stats]:
  after = to_minutes(param(rule, "after"))
  modes = set(param(rule, "studyModes"))
  out = {}
  for w in ctx.weeks:
    late = sum(max(0, m.end - max(m.start, after)) for m in ctx.meetings
               if m.in_week(w) and m.group and ctx.group_mode[m.group.id] in modes)
    out[w] = {"total": float(late)}
  return out


def stabilnosc_planu(ctx: Context, rule: Rule) -> dict[str, Stats]:
  """Zmienione przydziały względem planu bazowego (po `id`). Bez planu bazowego 0.

  Sprint 2 nie zna zdarzenia, które wywołało przeplanowanie, więc każda zmiana liczy się jako
  `changedUnaffected` (górne ograniczenie). Rozróżnienie według zdarzenia to Sprint 3.
  """
  base = {}
  for a in ctx.baseline.assignments if ctx.baseline else []:
    base.setdefault(a.id, a)
  out = {}
  for w in ctx.weeks:
    changed = 0
    for m in ctx.meetings:
      old = base.get(m.a.id)
      if m.in_week(w) and old and (old.day, old.start, old.room_id, old.lecturer_id) != (m.a.day, m.a.start, m.a.room_id,
                                                                                         m.a.lecturer_id):
        changed += 1
    out[w] = {"total": float(changed), "changedUnaffected": float(changed)}
  return out


LEAF_STATS = {"total", "meanPerLeafGroup", "maxPerLeafGroup"}
# Statystyki, które liczy każda reguła miękka: `target` może odwoływać się tylko do nich.
STATS = {
  "okienka-studentow": LEAF_STATS,
  "najdluzsze-okienko": LEAF_STATS,
  "przejscia-miedzy-budynkami": {"total", "meanPerLeafGroupDay", "daysOverMaxPerDay"},
  "budynek-macierzysty": {"total", "shareOfUnits"},
  "rownomierny-rozklad": LEAF_STATS,
  "pozne-zajecia": {"total"},
  "stabilnosc-planu": {"total", "changedUnaffected"},
}

SOFT = {
  "okienka-studentow": (okienka_studentow, "minuty"),
  "najdluzsze-okienko": (najdluzsze_okienko, "okienka"),
  "przejscia-miedzy-budynkami": (przejscia_miedzy_budynkami, "przejścia"),
  "budynek-macierzysty": (budynek_macierzysty, "jednostki"),
  "rownomierny-rozklad": (rownomierny_rozklad, "jednostki"),
  "pozne-zajecia": (pozne_zajecia, "minuty"),
  "stabilnosc-planu": (stabilnosc_planu, "przydziały"),
}
