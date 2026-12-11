import json
import math
import random
import statistics
from pathlib import Path

import pytest

from krok.learning import load_profiles
from krok.learning.evaluate import evaluate, main, spearman, top_overlap
from krok.model import Config, RulesSnapshot
from krok.pool.pool import PlanPool, PoolPlan

RANGES = {"okienka-studentow": (0, 5720), "najdluzsze-okienko": (0, 19), "przejscia-miedzy-budynkami": (0, 40),
          "budynek-macierzysty": (0, 46), "rownomierny-rozklad": (7, 38), "pozne-zajecia": (0, 475)}
CONFIG = Path(__file__).parent.parent / "src/krok/data/wj/config.json"


@pytest.fixture
def pool() -> PlanPool:
  config = Config.model_validate(json.loads(CONFIG.read_text(encoding="utf-8")))
  rng = random.Random(5)
  plans = [PoolPlan(plan_id=f"p{i:02d}", strategy="test", weights={}, assignments=[],
                    metrics={**{r: float(rng.randint(lo, hi)) for r, (lo, hi) in RANGES.items()}, "stabilnosc-planu": 0.0})
           for i in range(50)]
  return PlanPool(preset="mini", seed=0, attempts=50, rules_snapshot=RulesSnapshot.from_config(config), plans=plans)


def test_rank_metrics():
  vectors = [{"a": float(i), "b": float(10 - i)} for i in range(6)]
  assert spearman(vectors, {"a": 1}, {"a": 2}) == pytest.approx(1)
  assert spearman(vectors, {"a": 1}, {"b": 1}) == pytest.approx(-1)
  assert math.isnan(spearman(vectors, {"a": 1}, {"a": 0}))
  assert spearman([{"a": 1.0}, {"a": 1.0}, {"a": 2.0}], {"a": 1}, {"a": 1}) == pytest.approx(1)
  plans = {f"p{i}": v for i, v in enumerate(vectors)}
  assert top_overlap(plans, {"a": 1}, {"a": 3}, k=3) == 1
  assert top_overlap(plans, {"a": 1}, {"b": 1}, k=3) == 0


def test_learning_curve_and_report(pool, tmp_path):
  profile = load_profiles()["budynki-i-wieczory"]
  res = evaluate(pool, [profile], seeds=[1, 2, 3], sizes=[5, 40], test_pairs=150)
  runs = res["profiles"][profile.name]["runs"]

  def mean(mode, n, metric):
    return statistics.mean(r[mode][n][metric] for r in runs)

  for mode in ("batch", "online"):
    assert mean(mode, 40, "accuracy") > mean(mode, 0, "accuracy") + 0.05
    assert mean(mode, 40, "kendall") > mean(mode, 0, "kendall") + 0.1
    assert mean(mode, 40, "spearman") > mean(mode, 0, "spearman")
  assert all(r["weights"]["stabilnosc-planu"] == 30 for r in runs)
  assert statistics.mean(r["choice"]["learned"]["regret"] for r in runs) <= runs[0]["choice"]["default"]["regret"]
  assert all(r["choice"]["profile"]["rank"] == 1 for r in runs)

  out, js = tmp_path / "wyniki.md", tmp_path / "wyniki.json"
  pool_file = tmp_path / "pool.json"
  pool_file.write_text(pool.model_dump_json(by_alias=True), encoding="utf-8")
  args = ["--pool", str(pool_file), "--seeds", "2", "--sizes", "5,10", "--test-pairs", "100"]
  assert main([*args, "--profile", "zrownowazony", "--out", str(out), "--json", str(js)]) == 0
  text = out.read_text(encoding="utf-8")
  for section in ("Krzywa uczenia", "Górna granica", "Plan wybrany", "Wagi po uczeniu"):
    assert section in text
  assert list(json.loads(js.read_text(encoding="utf-8"))["profiles"]) == ["zrownowazony"]
  assert main([*args, "--profile", "nie-ma"]) == 2
  assert main([*args, "--test-pairs", "5000"]) == 2
