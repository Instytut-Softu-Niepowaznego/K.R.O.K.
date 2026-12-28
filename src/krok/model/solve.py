from typing import Literal

from pydantic import Field, model_validator

from .base import Id, Model
from .plan import Plan

SolveStatus = Literal["optimal", "feasible", "infeasible", "unknown"]


class InfeasibilityReason(Model):
  rule_id: Id
  class_ids: list[Id] = []
  message: str


class SolveResult(Model):
  status: SolveStatus
  plan: Plan | None = None
  solve_seconds: float = Field(ge=0, allow_inf_nan=False)
  optimality_gap: float | None = Field(default=None, ge=0, allow_inf_nan=False)
  reasons: list[InfeasibilityReason] = []

  @model_validator(mode="after")
  def _check(self):
    solved = self.status in ("optimal", "feasible")
    if solved != (self.plan is not None):
      raise ValueError(f"status {self.status} {'wymaga planu' if solved else 'nie może mieć planu'}")
    if self.optimality_gap is not None and not solved:
      raise ValueError("optimalityGap podaje się tylko razem z planem")
    if self.status == "optimal" and self.optimality_gap:
      raise ValueError("plan optimal nie może mieć dodatniej optimalityGap")
    if self.reasons and self.status != "infeasible":
      raise ValueError("reasons podaje się tylko przy statusie infeasible")
    return self
