"""Raport walidacji planu: metryki reguł, naruszenia, wydajność (docs/etap1/kryteria.md, „Raport”)."""

from typing import Literal

from .base import Id, Model, WeekParity
from .config import Target

Kind = Literal["hard", "soft"]


class Violation(Model):
  """Jedno naruszenie reguły: przydziały albo zajęcia, których dotyczy."""

  rule_id: Id
  kind: Kind
  message: str
  assignment_ids: list[str] = []
  class_ids: list[str] = []


class RuleMetric(Model):
  """Wartość jednej włączonej reguły. `value` i `stats` dotyczą gorszego z tygodni A i B."""

  rule_id: Id
  kind: Kind
  value: float
  unit: str
  stats: dict[str, float] = {}
  by_week: dict[WeekParity, dict[str, float]] | None = None  # tylko gdy plan ma tygodnie A/B
  target: list[Target]
  met: bool


class Performance(Model):
  """Czasy i status. Walidator wypełnia `validateSeconds`, resztę solver (#17)."""

  validate_seconds: float
  solve_seconds: float | None = None
  solver_status: str | None = None
  optimality_gap: float | None = None


class PlanReport(Model):
  """`valid` = brak naruszeń włączonych reguł twardych. `warnings` zgłasza m.in. wyłączone reguły twarde."""

  plan_id: Id
  valid: bool
  metrics: list[RuleMetric]
  performance: Performance
  violations: list[Violation]
  warnings: list[str] = []
