import json
import string
from pathlib import Path

import pytest

import krok.model as model
from krok.knowledge import FACTS, RULES, config_value, domain_facts, rules_knowledge
from krok.model import Config
from krok.validation.core import RULE_IDS

CONFIG = Path(__file__).parent.parent / "src/krok/data/wj/config.json"


@pytest.fixture
def config() -> Config:
  return Config.model_validate(json.loads(CONFIG.read_text(encoding="utf-8")))


def _placeholders(template: str) -> set[str]:
  return {name for _, name, _, _ in string.Formatter().parse(template) if name}


def _model_fields(entity: str) -> set[str]:
  return {f.alias or name for name, f in getattr(model, entity).model_fields.items()}


def test_catalog_matches_config_and_validator(config):
  rules = {r.id: r for r in config.rules}
  assert list(RULES) == list(rules)
  assert set(RULES) == set(RULE_IDS)
  for rid, info in RULES.items():
    rule = rules[rid]
    assert info.kind == rule.kind, rid
    assert set(info.params) == set(rule.params), rid
    for path in info.config_refs:
      config_value(config, path)
    names = {p.rsplit(".", 1)[-1] for p in info.config_refs} | set(rule.params) | {"weight"}
    assert _placeholders(info.if_then) <= names, rid
    assert ("{weight}" in info.if_then) == (rule.kind == "soft"), rid
    for entity in info.entities:
      name, _, fieldname = entity.partition(".")
      assert not fieldname or fieldname in _model_fields(name), entity
  for fact in FACTS.values():
    assert _placeholders(fact.text) <= {p.rsplit(".", 1)[-1] for p in fact.config_refs}


def test_knowledge_follows_current_config(config):
  listed = rules_knowledge(config)
  assert len(listed["hard"]) == 15 and len(listed["soft"]) == 7
  gaps = next(r for r in listed["soft"] if r["id"] == "okienka-studentow")
  assert gaps == {"id": "okienka-studentow", "kind": "soft", "enabled": True, "weight": 1, "name": "Mało okienek"}
  assert "20 min" in rules_knowledge(config, "okienka-studentow")["ifThen"]

  rule = next(r for r in config.rules if r.id == "okienka-studentow")
  rule.weight, rule.params["toleranceMinutes"] = 7.5, 30
  next(r for r in config.rules if r.id == "kolizja-sal").enabled = False
  config.walking_speed_kmh = 4

  gaps = rules_knowledge(config, "okienka-studentow")
  assert gaps["weight"] == 7.5 and "30 min" in gaps["ifThen"] and "kara 7.5 ×" in gaps["ifThen"]
  assert gaps["params"]["toleranceMinutes"] == {"value": 30, "meaning": RULES["okienka-studentow"].params["toleranceMinutes"]}
  assert gaps["unit"] == "minuty" and gaps["target"] == [{"stat": "meanPerLeafGroup", "max": 120}]
  assert rules_knowledge(config, "kolizja-sal")["enabled"] is False
  travel = rules_knowledge(config, "czas-przejscia")
  assert travel["config"]["walkingSpeedKmh"] == 4 and "/ 4 km/h" in travel["ifThen"]
  assert "/ 4 km/h" in domain_facts(config)["czas-przejscia"]
  with pytest.raises(KeyError):
    rules_knowledge(config, "nie-ma-takiej")
