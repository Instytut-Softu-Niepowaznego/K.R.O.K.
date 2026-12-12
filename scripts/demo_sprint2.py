"""Kroki demo Sprintu 2 (#40), które nie mają własnego polecenia CLI.

  uv run python scripts/demo_sprint2.py walidacja --data DIR --pool POOL   plan z puli: poprawny, potem z błędem
  uv run python scripts/demo_sprint2.py reguly [RULE_ID]                    narzędzie get_rules doradcy, bez LLM
  uv run python scripts/demo_sprint2.py wybor --pool POOL --before CFG      plan wybrany przed i po uczeniu wag

Baza: `--db` albo `$KROK_DB` albo `data/krok.db`, jak w pozostałych poleceniach. Pełny scenariusz: docs/sprint2/demo.md.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from krok.db.schema import connect
from krok.harness.registry import ASK_TOOLS, run_tool
from krok.learning import cost, soft_weights
from krok.learning.store import read_config
from krok.model.config import Config
from krok.model.dataset import load_dataset
from krok.pool import PlanPool
from krok.validation import validate


def _pool(path: str) -> PlanPool:
  return PlanPool.model_validate_json(Path(path).read_text(encoding="utf-8"))


def walidacja(args) -> int:
  ds, pool = load_dataset(Path(args.data)), _pool(args.pool)
  plan = pool.plan(pool.plans[0])
  report = validate(plan, ds)
  print(f"{plan.plan_id}: {len(plan.assignments)} przydziałów, poprawny = {report.valid}, "
        f"naruszeń {len(report.violations)}, metryk reguł {len(report.metrics)}")
  # Wstrzyknięty błąd: drugie spotkanie w tej samej sali, dniu i godzinie co pierwsze.
  a = plan.assignments
  broken = a[1].model_copy(update={"room_id": a[0].room_id, "day": a[0].day, "start": a[0].start})
  bad = plan.model_copy(update={"assignments": [a[0], broken, *a[2:]]})
  report = validate(bad, ds)
  print(f"\nPo przeniesieniu {a[1].id} do {a[0].room_id} {a[0].day} {a[0].start}: poprawny = {report.valid}")
  for v in report.violations:
    print(f"  [{v.rule_id}] {v.message}")
  return 0


def reguly(args) -> int:
  call = {"rule_id": args.rule_id} if args.rule_id else {}
  print(json.dumps(run_tool("get_rules", call, ASK_TOOLS), ensure_ascii=False, indent=1))
  return 0


def wybor(args) -> int:
  pool = _pool(args.pool)
  before = soft_weights(Config.model_validate_json(Path(args.before).read_text(encoding="utf-8")))
  engine = connect(args.db)
  try:
    after = soft_weights(read_config(engine))
  finally:
    engine.dispose()
  ranked = {name: sorted(pool.plans, key=lambda p: cost(p.metrics, w)) for name, w in (("przed", before), ("po", after))}
  best = {name: plans[0] for name, plans in ranked.items()}
  print(f"{'reguła':<30}{'waga przed':>12}{'waga po':>10}   {best['przed'].plan_id:>9}{best['po'].plan_id:>10}")
  for rule in before:
    print(f"{rule:<30}{before[rule]:>12.4g}{after.get(rule, 0):>10.4g}   "
          f"{best['przed'].metrics.get(rule, 0):>9g}{best['po'].metrics.get(rule, 0):>10g}")
  print(f"\nPlan wybrany przed uczeniem: {best['przed'].plan_id}, po uczeniu: {best['po'].plan_id}")
  for name, plans in ranked.items():
    print(f"5 najtańszych {name:<6} {' '.join(p.plan_id for p in plans[:5])}")
  return 0


def main(argv: list[str] | None = None) -> int:
  p = argparse.ArgumentParser(description="Kroki demo Sprintu 2 (K.R.O.K. #40)")
  p.add_argument("--db", default=None, help="baza (domyślnie $KROK_DB albo data/krok.db)")
  sub = p.add_subparsers(dest="cmd", required=True)
  s = sub.add_parser("walidacja", help="walidacja planu z puli i planu ze wstrzykniętą kolizją")
  s.add_argument("--data", required=True)
  s.add_argument("--pool", required=True)
  s = sub.add_parser("reguly", help="get_rules doradcy bez modelu LLM")
  s.add_argument("rule_id", nargs="?")
  s = sub.add_parser("wybor", help="najtańszy plan puli według wag przed i po uczeniu")
  s.add_argument("--pool", required=True)
  s.add_argument("--before", required=True, help="config.json z wagami sprzed uczenia")
  args = p.parse_args(argv)
  if args.db:
    os.environ["KROK_DB"] = args.db  # narzędzia doradcy czytają bazę z KROK_DB
  try:
    return {"walidacja": walidacja, "reguly": reguly, "wybor": wybor}[args.cmd](args)
  except (OSError, ValueError) as e:
    print(f"Błąd: {e}", file=sys.stderr)
    return 2


if __name__ == "__main__":
  sys.exit(main())
