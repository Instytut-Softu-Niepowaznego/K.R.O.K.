"""Obsada przedmiotów: `lecturerPools` per forma (docs/etap1/model-domeny.md, „Przedmiot”).

Część przedmiotów (`lecturers.pool_share`) dostaje pule. Pula formy:
- zawiera tylko prowadzących z kompetencją przedmiotu i niepustą dostępnością,
- ma w każdym trybie studiów formy co najmniej jedną osobę, której spotkanie mieści się w oknie dostępności,
- ma łączny limit (po rezerwacjach wcześniejszych pul) ≥ zapotrzebowanie formy w gorszym tygodniu A/B × `slack`, a w każdym trybie osobno limit
  i dostępność osób, które zmieszczą spotkanie w tym trybie, ≥ zapotrzebowanie tego trybu × `slack` i łączną dostępność w każdym trybie ≥ czas zajęć × `slack`,
  o ile kandydatów starcza.
Gdy tych warunków nie da się spełnić, forma zostaje bez puli (solver wybiera spośród wszystkich z kompetencją).
"""

import random
from collections import defaultdict
from functools import cache

from krok.model import Class, Config, Group, Lecturer, Program, Subject
from krok.model import to_minutes
from krok.perception.measures import fits, meeting_minutes

from .lecturers import available_minutes, class_modes, peak_units
from .settings import Preset

def build_pools(preset: Preset, config: Config, subjects: list[Subject], classes: list[Class], lecturers: list[Lecturer],
                groups: list[Group], programs: list[Program], rng: random.Random) -> None:
  spec = preset.lecturers
  modes = class_modes(classes, groups, programs)
  modes_of: dict[tuple[str, str], set[str]] = defaultdict(set)
  by_form: dict[tuple[str, str], list[Class]] = defaultdict(list)
  for c in classes:
    modes_of[(c.subject_id, c.form)].add(modes[c.id])
    by_form[(c.subject_id, c.form)].append(c)
  # Posortowane: kolejność trybów zmienia rezerwacje w commit(), a kolejność iteracji po zbiorze napisów
  # zależy od PYTHONHASHSEED, więc ten sam seed dawał różne pule w różnych procesach.
  form_modes = {key: tuple(sorted(ms)) for key, ms in modes_of.items()}
  demand = {key: peak_units(cs) for key, cs in by_form.items()}  # jednostki w gorszym tygodniu A/B

  @cache
  def minutes(key: tuple[str, str], mode: str) -> int:
    cs = [c for c in by_form[key] if modes[c.id] == mode]
    return max(sum(c.meetings_per_week * meeting_minutes(c.units_per_meeting, config.time_grid)
                   for c in cs if c.parity in ("every", w)) for w in ("A", "B"))

  @cache
  def mode_units(key: tuple[str, str], mode: str) -> int:
    return peak_units([c for c in by_form[key] if modes[c.id] == mode])

  # Rezerwacje: pule dzielą ludzi, więc każda przyjęta pula zajmuje część limitu i czasu swoich członków,
  # a kolejne pule liczą tylko na to, co zostało. Bez tego dwie pule z tymi samymi osobami mogły razem
  # potrzebować więcej, niż te osoby mają, choć każda osobno się mieściła (wykrył to raport z #10).
  units_left = {lec.id: float(lec.max_units_weekly) for lec in lecturers}
  minutes_left = {(lec.id, m): float(available_minutes(lec, m, config)) for lec in lecturers
                  for m in config.time_grid.days_by_study_mode}

  def enough(pool: list[Lecturer], key: tuple[str, str]) -> bool:
    """Łączny limit i, w każdym trybie osobno, limit i dostępność osób, które zmieszczą spotkanie w tym trybie
    (po odjęciu rezerwacji wcześniejszych pul)."""
    if sum(units_left[lec.id] for lec in pool) < demand[key] * spec.slack:
      return False
    for m in form_modes[key]:
      able = [lec for lec in pool if can_teach(lec, key, m)]
      if sum(units_left[lec.id] for lec in able) < mode_units(key, m) * spec.slack:
        return False
      if sum(minutes_left[(lec.id, m)] for lec in able) < minutes(key, m) * spec.slack:
        return False
    return True

  def reserve(left: dict, keys: list, need: float) -> None:
    """Zdejmuje `need` z zapasu `keys` proporcjonalnie do tego, ile każdy jeszcze ma."""
    have = sum(left[k] for k in keys)
    for k in keys:
      left[k] -= need * left[k] / have if have else 0

  def commit(pool: list[Lecturer], key: tuple[str, str]) -> None:
    for m in form_modes[key]:
      able = [lec for lec in pool if can_teach(lec, key, m)]
      reserve(units_left, [lec.id for lec in able], mode_units(key, m) * spec.slack)
      reserve(minutes_left, [(lec.id, m) for lec in able], minutes(key, m) * spec.slack)

  @cache
  def meeting(key: tuple[str, str], mode: str) -> int:
    return max(meeting_minutes(c.units_per_meeting, config.time_grid) for c in by_form[key] if modes[c.id] == mode)

  def can_teach(lec: Lecturer, key: tuple[str, str], mode: str) -> bool:
    """Czy spotkanie formy mieści się w którymś oknie dostępności prowadzącego w dniach trybu."""
    days = config.time_grid.days_by_study_mode[mode]
    return any(fits((to_minutes(a.from_), to_minutes(a.to)), meeting(key, mode), config.time_grid)
               for a in lec.availability if a.day in days)

  for s in subjects:
    if rng.random() >= spec.pool_share:
      continue
    candidates = [lec for lec in lecturers if s.competence in lec.competences and lec.availability]
    pools = {}
    for form in ("W", "C", "L", "P"):
      key = (s.id, form)
      if key not in demand:
        continue
      pool: list[Lecturer] = []
      for mode in form_modes[key]:
        if any(can_teach(lec, key, mode) for lec in pool):
          continue  # ktoś wybrany dla innego trybu poprowadzi też ten
        fitting = [lec for lec in candidates if can_teach(lec, key, mode) and lec not in pool]
        if not fitting:
          break  # nikt nie zmieści spotkania: forma bez puli, solver wybierze spośród wszystkich z kompetencją
        pool.append(rng.choice(fitting))
      else:
        rest = [lec for lec in candidates if lec not in pool and any(can_teach(lec, key, m) for m in form_modes[key])]
        rng.shuffle(rest)
        while rest and not enough(pool, key):
          pool.append(rest.pop())
        if enough(pool, key):
          commit(pool, key)
          pools[form] = sorted(lec.id for lec in pool)
    s.lecturer_pools = pools or None

  _drop_overloading_pools(subjects, classes, lecturers, modes, demand, can_teach)


def _drop_overloading_pools(subjects, classes, lecturers, modes, demand, can_teach) -> None:
  """Zajęcia, które może poprowadzić tylko zbiór osób S, nie mogą wymagać więcej niż suma limitów S.

  Rezerwacje w `build_pools` liczą tylko pule, więc pula z jedną osobą razem z przedmiotem, którego kompetencję
  ma tylko ta osoba, mogła przekroczyć jej limit (np. `mini`, seed 42: P-0003 ma 14 wymuszonych jednostek przy
  limicie 13). Wtedy forma z największym zapotrzebowaniem traci pulę i prowadzącego wybiera się spośród wszystkich
  z kompetencją. Dane bez takiego przekroczenia zostają bez zmian.
  """
  subject_of = {s.id: s for s in subjects}
  lec_by_id = {lec.id: lec for lec in lecturers}

  def able(c: Class) -> frozenset[str]:
    s = subject_of[c.subject_id]
    pool = s.pool(c.form)  # pusta pula to nikt, a nie wszyscy z kompetencją (jak w EnvironmentState)
    ids = [c.lecturer_id] if c.lecturer_id else pool if pool is not None else [
      lec.id for lec in lecturers if s.competence in lec.competences]
    return frozenset(lid for lid in ids if lid in lec_by_id and can_teach(lec_by_id[lid], (c.subject_id, c.form), modes[c.id]))

  def overloading_pools() -> list[tuple[str, str]]:
    sets = {c.id: able(c) for c in classes}
    for group in sorted({s for s in sets.values() if s}, key=lambda s: (len(s), sorted(s))):
      inside = [c for c in classes if sets[c.id] and sets[c.id] <= group]
      if peak_units(inside) > sum(lec_by_id[lid].max_units_weekly for lid in group):
        pooled = sorted({(c.subject_id, c.form) for c in inside
                         if not c.lecturer_id and subject_of[c.subject_id].pool(c.form) is not None})
        if pooled:
          return pooled
    return []

  while pooled := overloading_pools():
    sid, form = max(pooled, key=lambda k: (demand[k], k))
    s = subject_of[sid]
    s.lecturer_pools = {f: p for f, p in s.lecturer_pools.items() if f != form} or None
