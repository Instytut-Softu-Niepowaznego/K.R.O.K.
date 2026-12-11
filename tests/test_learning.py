import json
import random

import pytest

from krok.db import connect, import_dir
from krok.generator import generate, load_preset, write
from krok.learning import cost, kendall_tau, load_profiles, read_feedback, scales, soft_weights
from krok.learning.cli import main
from krok.learning.store import read_config
from krok.model import RulesSnapshot
from krok.pool.pool import PlanPool, PoolPlan

# Rozrzut jak w puli mini z #37 (docs/etap4/pula-wariantow.md): skale reguł różnią się o trzy rzędy wielkości.
RANGES = {"okienka-studentow": (0, 5720), "najdluzsze-okienko": (0, 19), "przejscia-miedzy-budynkami": (0, 40),
          "budynek-macierzysty": (0, 46), "rownomierny-rozklad": (7, 38), "pozne-zajecia": (0, 475)}


@pytest.fixture
def setup(tmp_path):
  """Baza mini, jej config.json i pula 60 planów z losowymi wektorami metryk (stabilnosc-planu zawsze 0, jak w #37)."""
  preset = load_preset("mini")
  preset.noise.enabled = False
  write(generate(preset), tmp_path / "src")
  engine = connect(tmp_path / "krok.db", create=True)
  try:
    ds, _ = import_dir(tmp_path / "src", engine)
  finally:
    engine.dispose()
  rng = random.Random(3)
  plans = [PoolPlan(plan_id=f"p{i:02d}", strategy="test", weights={}, assignments=[],
                    metrics={**{r: float(rng.randint(lo, hi)) for r, (lo, hi) in RANGES.items()}, "stabilnosc-planu": 0.0})
           for i in range(60)]
  pool = PlanPool(preset="mini", seed=0, attempts=60, rules_snapshot=RulesSnapshot.from_config(ds.config), plans=plans)
  (tmp_path / "pool.json").write_text(pool.model_dump_json(by_alias=True), encoding="utf-8")
  args = ["--db", str(tmp_path / "krok.db"), "--config", str(tmp_path / "src" / "config.json")]
  return tmp_path, args, {p.plan_id: p.metrics for p in plans}


def weights(tmp_path):
  """Wagi reguł miękkich z bazy i z config.json."""
  engine = connect(tmp_path / "krok.db")
  try:
    db = soft_weights(read_config(engine))
  finally:
    engine.dispose()
  rules = json.loads((tmp_path / "src" / "config.json").read_text(encoding="utf-8"))["rules"]
  return db, {r["id"]: r["weight"] for r in rules if r["id"] in db}


def test_learned_weights_reproduce_planner_ranking_and_reach_config(setup):
  """Po 40 ocenach symulowanego planisty wagi w bazie i config.json układają plany prawie jak jego ukryte wagi."""
  tmp_path, args, vectors = setup
  profile = load_profiles()["budynki-i-wieczory"]
  before, _ = weights(tmp_path)

  assert main([*args, "simulate", "--pool", str(tmp_path / "pool.json"), "--profile", profile.name, "--apply"]) == 0

  after, in_file = weights(tmp_path)
  plans = list(vectors.values())
  assert in_file == after
  assert after["stabilnosc-planu"] == before["stabilnosc-planu"]  # bez zmienności w puli: waga z konfiguracji
  assert all(w > 0 for w in after.values())
  assert kendall_tau(plans, before, profile.weights) < 0.5 < 0.8 < kendall_tau(plans, after, profile.weights)
  assert len(read_feedback(tmp_path / "feedback.jsonl")) == 40


def test_each_preference_moves_weights_until_the_plan_wins(setup):
  """Pojedyncze oceny planisty (`prefer`) przesuwają wagi, aż wskazany plan stanie się tańszy, a każda trafia do historii."""
  tmp_path, args, vectors = setup
  spread = scales(list(vectors.values()))
  before, _ = weights(tmp_path)
  # Para, w której plan lepszy wg wag domyślnych przegrywa wyraźnie: kilka ocen musi odwrócić kolejność.
  better, worse = max(((a, b) for a in vectors for b in vectors
                       if vectors[a]["okienka-studentow"] > vectors[b]["okienka-studentow"] + 2 * spread["okienka-studentow"]
                       and vectors[a]["przejscia-miedzy-budynkami"] + 20 < vectors[b]["przejscia-miedzy-budynkami"]),
                      key=lambda p: cost(vectors[p[0]], before) - cost(vectors[p[1]], before))
  assert cost(vectors[better], before) > cost(vectors[worse], before)

  for n in range(1, 11):
    assert main([*args, "prefer", better, worse, "--pool", str(tmp_path / "pool.json")]) == 0
    now, in_file = weights(tmp_path)
    if cost(vectors[better], now) < cost(vectors[worse], now):
      break
  assert cost(vectors[better], now) < cost(vectors[worse], now)
  assert n > 1  # jedna ocena nie przekreśla wcześniejszych wag (adaptacja, a nie nadpisanie)
  assert in_file == now and len(read_feedback(tmp_path / "feedback.jsonl")) == n
