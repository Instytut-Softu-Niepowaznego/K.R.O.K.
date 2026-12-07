from krok.generator import generate, load_preset
from krok.model import dump_json
from krok.pool import PlanPool, generate_pool
from krok.validation import soft_metrics, validate


def test_pool_plans_are_valid_distinct_and_vary_in_every_learned_rule(tmp_path):
  """Pula z pliku: każdy plan poprawny wg walidatora, metryki w pliku zgodne z walidatorem, wektory różne,
  a każda uczona reguła miękka (wszystkie poza stabilnosc-planu, #38) ma w puli różne wartości."""
  ds = generate(load_preset("mini")).dataset
  path = tmp_path / "pool.json"
  path.write_text(dump_json(generate_pool(ds, 20, seed=7, preset="mini").model_dump(mode="json")), encoding="utf-8")
  pool = PlanPool.model_validate_json(path.read_text(encoding="utf-8"))

  assert len(pool.plans) == 20 and len({p.plan_id for p in pool.plans}) == 20
  for entry in pool.plans:
    plan = pool.plan(entry)
    report = validate(plan, ds)
    assert report.valid, (entry.plan_id, [v.message for v in report.violations][:3])
    assert soft_metrics(plan, ds) == entry.metrics
  assert len({tuple(sorted(p.metrics.items())) for p in pool.plans}) == 20
  learned = [r.id for r in pool.rules_snapshot.rules if r.kind == "soft" and r.id != "stabilnosc-planu"]
  assert len(learned) == 6
  flat = [rule_id for rule_id in learned if len({p.metrics[rule_id] for p in pool.plans}) == 1]
  assert not flat, f"reguły bez zmienności w puli: {flat}"
