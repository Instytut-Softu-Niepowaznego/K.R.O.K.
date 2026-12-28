"""Model domeny K.R.O.K. — jedyne źródło prawdy o formacie danych (docs/etap1/model-domeny.md).

Generator (#7), baza (#9), percepcja (#10, #11) i walidator planu (#36) importują encje stąd.
"""

from .base import DAYS, Day, Degree, Form, GroupKind, Parity, StudyMode, WeekParity, to_hhmm, to_minutes
from .calendar import Calendar, CalendarException, DayOverride, Holiday, PartTimeSessions, Rector, ResourceBlock, Scope, WeekParityOverride
from .config import Breaks, BreakOverride, Config, Rule, Target, TimeGrid
from .dataset import FILES, Dataset, DatasetError, dataset_from_files, dump_json, load_dataset, read_files, reference_errors, save_dataset
from .decision import Decision, DecisionMaker, DecisionStatus, Reaction
from .events import EVENT_TYPES, Event, dump_event, parse_event
from .plan import Assignment, Plan, PlanStatus, RulesSnapshot, SavedPlan, SoftMetrics
from .report import Performance, PlanReport, RuleMetric, Violation
from .resources import Availability, Building, Lecturer, Room
from .schedule import MeetingStatus, ScheduledMeeting
from .solve import InfeasibilityReason, SolveResult, SolveStatus
from .structure import Faculty, Group, Program, StudyField
from .teaching import Class, Subject

__all__ = [
  "DAYS", "Day", "Degree", "Form", "GroupKind", "Parity", "StudyMode", "WeekParity", "to_hhmm", "to_minutes",
  "Calendar", "CalendarException", "DayOverride", "Holiday", "PartTimeSessions", "Rector", "ResourceBlock", "Scope", "WeekParityOverride",
  "Breaks", "BreakOverride", "Config", "Rule", "Target", "TimeGrid",
  "FILES", "Dataset", "DatasetError", "dataset_from_files", "dump_json", "load_dataset", "read_files", "reference_errors", "save_dataset",
  "Decision", "DecisionMaker", "DecisionStatus", "Reaction",
  "EVENT_TYPES", "Event", "dump_event", "parse_event",
  "Assignment", "Plan", "PlanStatus", "RulesSnapshot", "SavedPlan", "SoftMetrics",
  "Performance", "PlanReport", "RuleMetric", "Violation",
  "Availability", "Building", "Lecturer", "Room",
  "MeetingStatus", "ScheduledMeeting",
  "InfeasibilityReason", "SolveResult", "SolveStatus",
  "Faculty", "Group", "Program", "StudyField",
  "Class", "Subject",
]
