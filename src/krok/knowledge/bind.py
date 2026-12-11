"""Łączy katalog semantyczny z aktualnym `Config` w zwięzły format dla narzędzi agenta (#13)."""

from typing import Any

from krok.model import Config, Rule
from krok.validation.soft import SOFT as SOFT_UNITS

from .catalog import FACTS, RULES

NOTE = ("Reguły twarde musi spełnić każdy plan. Miękkie są karane w funkcji celu: waga × wartość. "
        "Szczegóły jednej reguły: rule_id.")


def config_value(config: Config, path: str) -> Any:
  value = config.model_dump(mode="json", by_alias=True)
  for key in path.split("."):
    value = value[key]
  return value


def _text(value: Any) -> str:
  if isinstance(value, float) and value.is_integer():
    return str(int(value))
  if isinstance(value, list):
    return ", ".join(map(_text, value))
  return str(value)


def _values(config: Config, refs: tuple[str, ...]) -> dict[str, Any]:
  return {path: config_value(config, path) for path in refs}


def render(template: str, config: Config, refs: tuple[str, ...], rule: Rule | None = None) -> str:
  names = {path.rsplit(".", 1)[-1]: value for path, value in _values(config, refs).items()}
  if rule is not None:
    names |= rule.params | {"weight": rule.weight}
  return template.format_map({k: _text(v) for k, v in names.items()})


def _unit(rule: Rule) -> str:
  return SOFT_UNITS[rule.id][1] if rule.kind == "soft" and rule.id in SOFT_UNITS else "naruszenia"


def _brief(rule: Rule) -> dict:
  info = RULES.get(rule.id)
  out = {"id": rule.id, "kind": rule.kind, "enabled": rule.enabled}
  if rule.kind == "soft":
    out["weight"] = rule.weight
  if info:
    out["name"] = info.name
  return out


def _full(rule: Rule, config: Config) -> dict:
  info = RULES.get(rule.id)
  out = _brief(rule) | {"unit": _unit(rule)}
  if info:
    out |= {"ifThen": render(info.if_then, config, info.config_refs, rule), "category": info.category,
            "description": info.description, "entities": list(info.entities), "hint": info.hint}
    if info.config_refs:
      out["config"] = _values(config, info.config_refs)
  if rule.target is not None:
    out["target"] = [t.model_dump(mode="json") for t in rule.target]
  if rule.params:
    meanings = info.params if info else {}
    out["params"] = {k: {"value": v, "meaning": meanings.get(k)} for k, v in rule.params.items()}
  return out


def rules_knowledge(config: Config, rule_id: str | None = None) -> dict:
  if rule_id is not None:
    rules = {r.id: r for r in config.rules}
    if rule_id not in rules:
      raise KeyError(rule_id)
    return _full(rules[rule_id], config)
  return {
    "hard": [_brief(r) for r in config.rules if r.kind == "hard"],
    "soft": [_brief(r) for r in config.rules if r.kind == "soft"],
    "note": NOTE,
  }


def domain_facts(config: Config) -> dict[str, str]:
  return {fid: f"{fact.name}: {render(fact.text, config, fact.config_refs)}" for fid, fact in FACTS.items()}
