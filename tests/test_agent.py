import itertools

import pytest

import krok.harness.tools.save_plan as save_plan_module
from krok.harness.agent import MAX_STEPS, run_agent
from fake_llm import call, text

pytestmark = pytest.mark.usefixtures("test_data")


@pytest.fixture
def saved_plan(tmp_path, monkeypatch, valid_plan):
  """Argumenty poprawnego save_plan, z zapisem do katalogu tymczasowego."""
  monkeypatch.setattr(save_plan_module, "PLANS", tmp_path / "plans")
  return {"lessons": [l.model_dump() for l in valid_plan]}


def test_finishes_only_after_finish_tool_succeeds(llm, saved_plan):
  """Model kończy za wcześnie, potem save_plan się nie udaje, dopiero drugi zapis kończy pracę."""
  client = llm(text("mam pytanie"), call("save_plan", {"lessons": []}), text("koniec"), call("save_plan", saved_plan),
               text("zapisane"))

  assert run_agent("sys", "zadanie", finish_tool="save_plan") == "zapisane"
  assert "popraw je przed zapisem" in client.tool_results()[0]["error"]
  assert len(client.nudges()) == 2 and "save_plan" in client.nudges()[0]["content"]


def test_tool_errors_go_back_to_model(llm):
  """Zły JSON i nieznane narzędzie wracają do modelu jako błąd, a agent pracuje dalej."""
  client = llm(call("validate_plan", "{zły json"), call("brak", {}), text("gotowe"))

  assert run_agent("sys", "zadanie") == "gotowe"
  results = client.tool_results()
  assert "nie jest poprawny JSON" in results[0]["error"]
  assert results[1] == {"error": "Nieznane narzędzie: brak"}


def test_raises_when_nudges_run_out(llm):
  """Model, który nie wywołuje narzędzia kończącego mimo ponagleń, kończy pracę błędem."""
  client = llm(*[text("nie umiem")] * 3)

  with pytest.raises(RuntimeError, match="save_plan.*nie umiem"):
    run_agent("sys", "zadanie", finish_tool="save_plan", max_nudges=2)
  assert client.calls == 3


def test_raises_after_max_steps(llm):
  """Agent przerywa po limicie kroków."""
  client = llm(*itertools.repeat(call("validate_plan", {"lessons": []}), MAX_STEPS + 1))

  with pytest.raises(RuntimeError, match=f"{MAX_STEPS} krokach"):
    run_agent("sys", "zadanie")
  assert client.calls == MAX_STEPS
