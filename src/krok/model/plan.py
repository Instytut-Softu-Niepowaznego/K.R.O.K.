"""Wyjście układania: plan jako lista przydziałów (docs/etap1/model-domeny.md, „Wyjścia”)."""

from pydantic import Field

from .base import Day, Id, Model, Parity, Time
from .config import Config, Rule, TimeGrid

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
