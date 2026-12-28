import datetime as dt
from typing import Literal

from .base import Id, Model

MeetingStatus = Literal["held", "cancelled", "needsMove"]


class ScheduledMeeting(Model):
  plan_id: Id
  assignment_id: Id
  date: dt.date
  status: MeetingStatus
  exception_ids: list[Id] = []
