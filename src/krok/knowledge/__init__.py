"""Baza wiedzy K.R.O.K. (#35): katalog semantyczny reguł z `config.json` i fakty domenowe (docs/etap3/reprezentacja-wiedzy.md)."""

from .bind import config_value, domain_facts, render, rules_knowledge
from .catalog import FACTS, HARD, RULES, SOFT, Fact, RuleInfo

__all__ = ["FACTS", "HARD", "RULES", "SOFT", "Fact", "RuleInfo", "config_value", "domain_facts", "render", "rules_knowledge"]
