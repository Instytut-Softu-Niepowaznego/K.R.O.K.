"""Walidator planu (#36): reguły z `rulesSnapshot` planu, raport z metrykami i naruszeniami (docs/etap3/walidator.md)."""

from .context import ConfigError, meeting_end, min_between
from .core import RULE_IDS, soft_metrics, validate

__all__ = ["ConfigError", "RULE_IDS", "meeting_end", "min_between", "soft_metrics", "validate"]
