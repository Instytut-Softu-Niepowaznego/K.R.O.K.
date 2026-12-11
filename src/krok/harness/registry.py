from collections.abc import Iterable

from pydantic import ValidationError
from .tools.environment import data_quality_report, feasibility_report, get_environment_state
from .tools.get_data import get_data
from .tools.knowledge import get_recent_events, get_rules
from .tools.validate_plan import validate_plan
from .tools.save_plan import save_plan

TOOLS = {t.name: t for t in [get_data, validate_plan, save_plan, get_environment_state, feasibility_report,
                             data_quality_report, get_recent_events, get_rules]}
# Prototyp planowania (`krok`) zostaje na starych narzędziach do #17. Doradca (`krok-ask`) dostaje tylko narzędzia z #13.
PLAN_TOOLS = ("get_data", "validate_plan", "save_plan")
ASK_TOOLS = ("get_environment_state", "feasibility_report", "data_quality_report", "get_recent_events", "get_rules")


def _allowed(names: Iterable[str] | None) -> dict:
  if names is None:
    return TOOLS
  names = tuple(names)  # generator dałby pusty zestaw przy drugim przejściu
  unknown = set(names) - TOOLS.keys()
  if unknown:
    raise ValueError(f"Nieznane narzędzia: {', '.join(sorted(unknown))}")
  return {n: TOOLS[n] for n in names}


def definitions(names: Iterable[str] | None = None):
  return [{"type": "function", "function": {
    "name": t.name, "description": t.description,
    "parameters": t.input.model_json_schema()
  }} for t in _allowed(names).values()]


def run_tool(name: str, raw_args: dict, names: Iterable[str] | None = None):
  tool = _allowed(names).get(name)
  if not tool:
    return {"error": f"Nieznane narzędzie: {name}"}
  try:
    return {"result": tool.run(tool.input.model_validate(raw_args))}
  except ValidationError as e:
    return {"error": str(e)}
  except ValueError as e:  # błędy argumentów od narzędzi (np. złe id) piszemy dla modelu, bez nazwy wyjątku
    return {"error": str(e)}
  except Exception as e:
    return {"error": repr(e)}
