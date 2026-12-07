"""Walidator planu: rejestr reguł po `rule.id` i raport (docs/etap1/kryteria.md, „Jak liczymy: walidator”)."""

from time import perf_counter
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from krok.model import Dataset, Performance, Plan, PlanReport, RuleMetric, SoftMetrics, Target
from krok.model.base import StudyMode, Time

from .context import ConfigError, build_context
from .hard import HARD
from .soft import SOFT, STATS

RULE_IDS = [*HARD, *SOFT]

_COUNT = TypeAdapter(Annotated[int, Field(ge=0, strict=True)])
_MINUTES = TypeAdapter(Annotated[float, Field(ge=0, strict=True, allow_inf_nan=False)])
# Wymagane parametry reguł i ich typy (docs/etap1/kryteria.md). Sprawdzane także dla wyłączonych reguł.
PARAMS = {
  "max-jednostek-dziennie": {"maxUnits": _COUNT},
  "okienka-studentow": {"toleranceMinutes": _MINUTES},
  "najdluzsze-okienko": {"maxGapMinutes": _MINUTES},
  "przejscia-miedzy-budynkami": {"maxPerDay": _COUNT},
  "pozne-zajecia": {"after": TypeAdapter(Time), "studyModes": TypeAdapter(list[StudyMode])},
}


def _check_rules(plan: Plan, ds: Dataset) -> None:
  """Zasady, których walidator nie umie ocenić, to ConfigError, a nie cicho zły wynik."""
  rules = plan.rules_snapshot.rules
  unknown = [r.id for r in rules if r.id not in HARD and r.id not in SOFT]
  if unknown:
    raise ConfigError(f"nieznane reguły: {', '.join(unknown)}")
  repeated = sorted({r.id for r in rules if sum(x.id == r.id for x in rules) > 1})
  if repeated:
    raise ConfigError(f"powtórzone reguły: {', '.join(repeated)}")
  # Reguła ma obsługę tylko w jednej postaci (kryteria: twarde tylko twarde, miękkie tylko miękkie).
  wrong = [f"{r.id} ({r.kind}, obsługa: {'hard' if r.id in HARD else 'soft'})" for r in rules
           if r.kind != ("hard" if r.id in HARD else "soft")]
  if wrong:
    raise ConfigError(f"reguły z rodzajem bez obsługi: {', '.join(wrong)}")
  # Parametry i statystyki w target sprawdzamy dla wszystkich reguł, także wyłączonych: włączenie reguły
  # nie może dopiero wtedy ujawnić błędu konfiguracji.
  for r in rules:
    for name, adapter in PARAMS.get(r.id, {}).items():
      if name not in r.params:
        raise ConfigError(f"reguła {r.id}: brak parametru {name}")
      try:
        adapter.validate_python(r.params[name])
      except ValidationError:
        raise ConfigError(f"reguła {r.id}: niepoprawny parametr {name}={r.params[name]!r}") from None
    stats = STATS.get(r.id, {"total"})
    unknown_stats = [t.stat for t in r.target or [] if t.stat not in stats]
    if unknown_stats:
      raise ConfigError(f"reguła {r.id}: nieznana statystyka w target: {', '.join(unknown_stats)} "
                        f"(są: {', '.join(sorted(stats))})")
  # Reguła twarda ma zawsze cel 0 naruszeń (kryteria), inny target dawałby met przy naruszeniach.
  targeted = [r.id for r in rules if r.kind == "hard" and r.target is not None
              and [(t.stat, t.max) for t in r.target] != [("total", 0)]]
  if targeted:
    raise ConfigError(f"reguły twarde z celem innym niż total = 0: {', '.join(targeted)}")
  days = plan.rules_snapshot.time_grid.days_by_study_mode
  missing = sorted(m for m in {p.study_mode for p in ds.programs} if not days.get(m))
  if missing:
    raise ConfigError(f"timeGrid.daysByStudyMode nie ma dni dla trybów: {', '.join(missing)}")


def validate(plan: Plan, ds: Dataset, baseline: Plan | None = None) -> PlanReport:
  """Ocenia plan regułami z `plan.rulesSnapshot`. `baseline` to plan bazowy dla `stabilnosc-planu`.

  Nieznane albo powtórzone `id` reguły, `kind` bez obsługi, cel reguły twardej inny niż 0, tryb studiów bez dni,
  brak wymaganego parametru albo nieznana statystyka w `target` → ConfigError.
  """
  t0 = perf_counter()
  _check_rules(plan, ds)
  rules = plan.rules_snapshot.rules
  ctx = build_context(plan, ds, baseline)

  metrics, violations, warnings = [], [], []
  for rule in rules:
    if not rule.enabled:
      if rule.kind == "hard":
        warnings.append(f"reguła twarda {rule.id} jest wyłączona: plan może łamać podstawowe założenia")
      continue
    by_week = None
    if rule.id in HARD:
      found = HARD[rule.id](ctx, rule)
      violations += found
      stats, unit = {"total": float(len(found))}, "naruszenia"
      weeks = {"all": stats}
    else:
      fn, unit = SOFT[rule.id]
      weeks = fn(ctx, rule)
      stats = max(weeks.values(), key=lambda s: s["total"])  # gorszy tydzień; przy remisie A
      by_week = weeks if len(weeks) > 1 else None
    target = rule.target if rule.target is not None else [Target(stat="total", max=0)] if rule.kind == "hard" else []
    # Cel musi spełniać każdy tydzień: gorszy pod względem total nie musi być gorszy w innej statystyce.
    met = all(w[t.stat] <= t.max for w in weeks.values() for t in target)
    metrics.append(RuleMetric(rule_id=rule.id, kind=rule.kind, value=stats["total"], unit=unit, stats=stats,
                              by_week=by_week, target=target, met=met))

  return PlanReport(plan_id=plan.plan_id, valid=not any(v.kind == "hard" for v in violations), metrics=metrics,
                    performance=Performance(validate_seconds=round(perf_counter() - t0, 4)), violations=violations,
                    warnings=warnings)


def soft_metrics(plan: Plan, ds: Dataset, baseline: Plan | None = None) -> SoftMetrics:
  """Wektor wartości włączonych reguł miękkich (klucz = `rule.id`): wejście uczenia wag (#38) i puli planów (#37)."""
  return {m.rule_id: m.value for m in validate(plan, ds, baseline).metrics if m.kind == "soft"}
