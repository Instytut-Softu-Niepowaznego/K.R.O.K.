"""Pula wariantów planów (#37): zróżnicowane, poprawne plany z wektorami metryk miękkich dla uczenia wag (#38, #39).

Każdy plan powstaje z jednej strategii: zakresów wag cech miejsca, z których losujemy konkretne wagi.
Plan trafia do puli, gdy walidator (#36) nie znajduje naruszeń reguł twardych, a jego wektor metryk
miękkich jest inny niż wektory planów już przyjętych.
"""

import random
from collections import Counter
from itertools import cycle

from krok.model import Assignment, Dataset, Plan, RulesSnapshot, SoftMetrics
from krok.model.base import Id, Model
from krok.perception.state import build_state
from krok.validation import validate

from .greedy import FEATURES, PlacementError, build_plan

Range = tuple[float, float]
_ANY: Range = (-1.0, 1.0)

# Strategia = zakresy wag cech (waga < 0 nagradza cechę). Cechy spoza słownika dostają _ANY, więc każda strategia
# zmienia też pozostałe metryki, a nie tylko swoją.
STRATEGIES: dict[str, dict[str, Range]] = {
  "zwarty-rano": {"early": (0.5, 2.0), "late": (2.0, 5.0), "gap": (1.0, 3.0), "long": (1.0, 3.0), "moves": (1.0, 3.0),
                  "away": (0.0, 2.0)},
  # Dwie strategie okienek, żeby suma okienek i liczba długich okienek nie szły zawsze razem (#38 rozdziela ich wagi).
  "krotkie-okienka": {"gap": (-3.0, -1.0), "long": (3.0, 6.0)},
  "dlugie-okienka": {"gap": (0.0, 0.5), "long": (-6.0, -3.0)},
  "wieczor": {"early": (-2.0, -0.5), "late": (-3.0, -1.0)},
  "budynki": {"away": (-3.0, -1.0), "moves": (-3.0, -1.0)},
  "losowa": {},
}


STALL_ROUNDS = 5  # pełne rundy strategii bez nowego planu, po których pula się poddaje


class PoolError(RuntimeError):
  """Nie udało się zebrać żądanej liczby różnych poprawnych planów."""


class GeneratorBug(AssertionError):
  """Generator zbudował plan, który walidator odrzuca: generator i walidator rozumieją reguły inaczej."""


class PoolPlan(Model):
  """Plan z puli: strategia i wylosowane wagi (skąd wziął się plan; szumu nie zapisujemy, więc same wagi nie
  odtwarzają przydziałów, cała pula odtwarza się z `seed`), wektor metryk miękkich i przydziały."""

  plan_id: Id
  strategy: str
  weights: dict[str, float]
  metrics: SoftMetrics
  assignments: list[Assignment]


class PlanPool(Model):
  """Plik puli. Zasady są wspólne dla wszystkich planów, więc zapisujemy je raz (`rulesSnapshot`)."""

  preset: str | None = None  # None, gdy dane pochodzą z katalogu (`krok-pool --data`)
  seed: int
  attempts: int  # ile planów zbudowano, łącznie z nieudanymi, niepoprawnymi i powtórzonymi
  rules_snapshot: RulesSnapshot
  plans: list[PoolPlan]

  def plan(self, entry: PoolPlan) -> Plan:
    """Pełny plan z wpisu puli, np. do walidacji albo pokazania planiście."""
    return Plan(plan_id=entry.plan_id, rules_snapshot=self.rules_snapshot, assignments=entry.assignments)


def generate_pool(ds: Dataset, count: int, seed: int, preset: str | None = None, max_attempts: int | None = None) -> PlanPool:
  """`count` różnych poprawnych planów. Ten sam `ds` i `seed` dają tę samą pulę. Strategie idą po kolei.

  Zasady, których walidator nie umie ocenić → ConfigError (przed pierwszą próbą). Plan z naruszeniem reguły
  twardej → GeneratorBug, bo generator sprawdza te warunki ostrzej niż walidator. Gdy przez `STALL_ROUNDS` pełnych
  rund strategii nie przybywa żaden plan (dane, których algorytm nie umie ułożyć, albo stały wektor metryk),
  PoolError od razu, zamiast wyczerpywać `max_attempts`.
  """
  snapshot = RulesSnapshot.from_config(ds.config)
  validate(Plan(plan_id="config-check", rules_snapshot=snapshot), ds)  # ConfigError dla złych zasad
  rng = random.Random(f"{seed}:pool")
  state = build_state(ds)
  if max_attempts is None:
    max_attempts = 20 * count
  unplaced: Counter[str] = Counter()
  duplicates = 0
  stall_limit = STALL_ROUNDS * len(STRATEGIES)
  since_last = 0  # próby od ostatniego przyjętego planu
  seen: set[tuple] = set()
  plans: list[PoolPlan] = []
  strategies = cycle(STRATEGIES)
  attempts = 0
  while len(plans) < count and attempts < max_attempts and since_last < stall_limit:
    attempts += 1
    since_last += 1
    strategy = next(strategies)
    ranges = STRATEGIES[strategy]
    weights = {f: round(rng.uniform(*ranges.get(f, _ANY)), 3) for f in FEATURES}
    plan_id = f"{preset or 'plan'}-{len(plans) + 1:03d}"
    try:
      plan = build_plan(ds, state, weights, rng, plan_id)
    except PlacementError as e:
      unplaced[e.class_id] += 1
      continue
    report = validate(plan, ds)
    if not report.valid:
      raise GeneratorBug(f"{plan_id} ({strategy}): {report.violations[0].message}")
    metrics = {m.rule_id: m.value for m in report.metrics if m.kind == "soft"}
    key = tuple(sorted(metrics.items()))
    if key in seen:
      duplicates += 1
      continue
    seen.add(key)
    since_last = 0
    plans.append(PoolPlan(plan_id=plan_id, strategy=strategy, weights=weights, metrics=metrics,
                          assignments=plan.assignments))
  if len(plans) < count:
    worst = ", ".join(f"{c} ({n}×)" for c, n in unplaced.most_common(3))
    why = f"; najczęściej nie dało się umieścić: {worst}" if worst else ""
    if duplicates:
      why += f"; {duplicates} planów miało wektor metryk taki jak plan już w puli (czy są włączone reguły miękkie?)"
    stalled = f", bez nowego planu przez {since_last} prób" if since_last >= stall_limit else ""
    raise PoolError(f"po {attempts} próbach{stalled} tylko {len(plans)} z {count} różnych poprawnych planów{why}")
  return PlanPool(preset=preset, seed=seed, attempts=attempts, rules_snapshot=snapshot, plans=plans)
