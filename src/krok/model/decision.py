import datetime as dt
from typing import Literal

from pydantic import Field, NaiveDatetime, model_validator

from .base import Id, Model

Reaction = Literal["keepPlan", "repairPlan"]
DecisionStatus = Literal["pending", "approved", "rejected"]
DecisionMaker = Literal["program", "planner"]


class Decision(Model):
  id: Id
  event_id: Id | None = None
  from_: dt.date = Field(alias="from")
  to: dt.date
  what_happened: str
  affected_assignment_ids: list[Id] = []
  consequence: str
  reaction: Reaction | None = None
  reaction_reason: str
  uncertainties: list[str] = []
  proposed_plan_id: Id | None = None
  status: DecisionStatus
  chosen_by: DecisionMaker
  created_at: NaiveDatetime
  resolved_at: NaiveDatetime | None = None

  @model_validator(mode="after")
  def _check(self):
    if self.from_ > self.to:
      raise ValueError(f"{self.id}: from po to")
    if (self.event_id is None) != (self.reaction is None):
      raise ValueError(f"{self.id}: reaction podaje się wtedy i tylko wtedy, gdy decyzja dotyczy zdarzenia")
    if (self.status == "pending") != (self.resolved_at is None):
      raise ValueError(f"{self.id}: resolvedAt podaje się wtedy i tylko wtedy, gdy decyzja jest rozpatrzona")
    if self.resolved_at is not None and self.resolved_at < self.created_at:
      raise ValueError(f"{self.id}: resolvedAt przed createdAt")
    if self.reaction == "keepPlan":
      if self.proposed_plan_id is not None:
        raise ValueError(f"{self.id}: keepPlan nie ma proponowanego planu")
      if self.status == "pending":
        raise ValueError(f"{self.id}: keepPlan nie czeka na zgodę")
      if self.status == "approved" and self.resolved_at != self.created_at:
        raise ValueError(f"{self.id}: zatwierdzony keepPlan ma resolvedAt równe createdAt")
    elif self.status == "approved" and self.proposed_plan_id is None:
      raise ValueError(f"{self.id}: nie można zatwierdzić decyzji bez planu")
    return self
