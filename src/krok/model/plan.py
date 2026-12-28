"""Wyjście układania: plan jako lista przydziałów (docs/etap1/model-domeny.md, „Wyjścia”)."""

import datetime as dt
from typing import Literal

from pydantic import Field, NaiveDatetime, model_validator

from .base import Day, Id, Model, Parity, Time
from .config import Config, Rule, TimeGrid

PlanStatus = Literal["proposal", "approved", "rejected"]
SoftMetrics = dict[str, float]
"""Wektor wartości reguł miękkich planu: klucz = `rule.id`, wartość = wartość reguły (docs/etap1/kryteria.md).

Kontrakt między walidatorem (#36) a uczeniem wag (#38).
"""


class RulesSnapshot(Model):
  """Kopia zasad z chwili układania, czyli wszystkiego, od czego zależą godziny i czasy przejść."""

  time_grid: TimeGrid
  rules: list[Rule]
  walking_speed_kmh: float = Field(gt=0)
  route_factor: float = Field(ge=1)

  @classmethod
  def from_config(cls, config: Config) -> "RulesSnapshot":
    """Niezależna kopia zasad z konfiguracji: późniejsza zmiana `config` nie zmienia planu."""
    return cls.model_validate(config.model_dump(include=set(cls.model_fields)))


class Assignment(Model):
  """Jedno spotkanie. `id` = `classId#n` (n ≥ 1), więc nie zmienia się po ponownym ułożeniu planu.

  Model nie odrzuca złego formatu ani powtórzeń `id`: zgłasza je walidator jako naruszenie `spojnosc-planu`.
  """

  id: str
  class_id: Id
  group_id: Id
  lecturer_id: Id
  room_id: Id
  day: Day
  start: Time
  units: int = Field(ge=1)
  parity: Parity


class Plan(Model):
  """Plan tygodnia. Koniec zajęć wynika ze `start`, `units` i przerw z `rulesSnapshot`, więc nie jest zapisany."""

  plan_id: Id
  rules_snapshot: RulesSnapshot
  assignments: list[Assignment] = []


class SavedPlan(Model):
  plan: Plan
  from_: dt.date = Field(alias="from")
  to: dt.date
  status: PlanStatus = "proposal"
  approved_at: NaiveDatetime | None = None

  @model_validator(mode="after")
  def _check(self):
    if self.from_ > self.to:
      raise ValueError(f"{self.plan.plan_id}: from po to")
    if (self.status == "approved") != (self.approved_at is not None):
      raise ValueError(f"{self.plan.plan_id}: approvedAt podaje się wtedy i tylko wtedy, gdy plan jest zatwierdzony")
    return self
