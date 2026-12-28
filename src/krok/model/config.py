"""Zasady układania: siatka czasu, przerwy, reguły (`config.json`)."""

import datetime as dt
from typing import Annotated, Any, Literal

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from .base import Day, Id, Model, StudyMode, Time, to_minutes


class BreakOverride(Model):
  from_: Time = Field(alias="from")
  to: Time
  inner_minutes: int | None = Field(default=None, ge=0)
  min_between_classes_minutes: int | None = Field(default=None, ge=0)

  @model_validator(mode="after")
  def _check(self):
    if to_minutes(self.from_) >= to_minutes(self.to):
      raise ValueError(f"przerwy: from {self.from_} musi być przed to {self.to}")
    return self


class Breaks(Model):
  inner_minutes: int = Field(ge=0)
  min_between_classes_minutes: int = Field(ge=0)
  overrides: list[BreakOverride] = []


class TimeGrid(Model):
  days: list[Day]
  days_by_study_mode: dict[StudyMode, list[Day]]
  day_start: Time
  day_end: Time
  unit_minutes: int = Field(gt=0)
  start_step_minutes: int = Field(gt=0)
  allowed_start_times: list[Time] | None = None
  breaks: Breaks

  @model_validator(mode="after")
  def _check(self):
    if to_minutes(self.day_start) >= to_minutes(self.day_end):
      raise ValueError("dayStart musi być przed dayEnd")
    return self


class Target(Model):
  """Warunek wartości docelowej reguły, np. {"stat": "meanPerLeafGroup", "max": 120} (docs/etap1/kryteria.md)."""

  stat: Id
  max: float


_COUNT = TypeAdapter(Annotated[int, Field(ge=0, strict=True)])
_MINUTES = TypeAdapter(Annotated[float, Field(ge=0, strict=True, allow_inf_nan=False)])
# Wymagane parametry reguł i ich typy (docs/etap1/kryteria.md). Wspólne dla wczytania konfiguracji, percepcji (#10)
# i walidatora (#36), żeby żaden z nich nie dostał np. "8" zamiast 8.
RULE_PARAMS: dict[str, dict[str, TypeAdapter]] = {
  "max-jednostek-dziennie": {"maxUnits": _COUNT},
  "okienka-studentow": {"toleranceMinutes": _MINUTES},
  "najdluzsze-okienko": {"maxGapMinutes": _MINUTES},
  "przejscia-miedzy-budynkami": {"maxPerDay": _COUNT},
  "pozne-zajecia": {"after": TypeAdapter(Time), "studyModes": TypeAdapter(list[StudyMode])},
}


def rule_param_errors(rule: "Rule") -> list[str]:
  """Brakujące albo złego typu parametry reguły (także wyłączonej). Reguły bez wpisu w RULE_PARAMS nie mają wymagań."""
  errors = []
  for name, adapter in RULE_PARAMS.get(rule.id, {}).items():
    if name not in rule.params:
      errors.append(f"reguła {rule.id}: brak parametru {name}")
      continue
    try:
      adapter.validate_python(rule.params[name])
    except ValidationError:
      errors.append(f"reguła {rule.id}: niepoprawny parametr {name}={rule.params[name]!r}")
  return errors


class Rule(Model):
  id: Id
  enabled: bool = True
  kind: Literal["hard", "soft"]
  weight: float | None = None
  params: dict[str, Any] = {}
  target: list[Target] | None = None

  @model_validator(mode="after")
  def _check(self):
    errors = rule_param_errors(self)
    if errors:
      raise ValueError("; ".join(errors))
    return self


class Config(Model):
  time_grid: TimeGrid
  room_types: list[Id]
  walking_speed_kmh: float = Field(gt=0)
  route_factor: float = Field(ge=1)  # trasa piesza / linia prosta
  long_change_min_days: int = Field(default=14, ge=1)
  rules: list[Rule] = []

  def is_long_change(self, from_: dt.date, to: dt.date) -> bool:
    return (to - from_).days + 1 >= self.long_change_min_days
