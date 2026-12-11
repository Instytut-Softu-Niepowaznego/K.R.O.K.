"""uv run krok-learn simulate --pool data/generated/pool-mini.json --profile malo-okienek --pairs 40
   uv run krok-learn simulate --pool data/generated/pool-mini.json --profile malo-okienek --apply
   uv run krok-learn prefer mini-007 mini-031 --pool data/generated/pool-mini.json"""

import argparse
import random
import sys
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from krok.console import closed_pipe_safe, safe_output
from krok.db import connect, db_path
from krok.pool.pool import PlanPool

from .model import ONLINE_L2, Preference, fit, kendall_tau, pairwise_accuracy, scales
from .simulate import ProfileError, judge, load_profiles, sample_pairs
from .store import (StoreError, check_pool, feedback_lines, feedback_path, prepare_config_file, read_config, read_feedback,
                    replace_file, separator, soft_weights, write_weights)


def _table(columns: dict[str, dict[str, float]]) -> str:
  rules = list(next(iter(columns.values())))
  lines = [f"  {'reguła':28}" + "".join(f"{name:>12}" for name in columns)]
  for r in rules:
    lines.append(f"  {r:28}" + "".join(f"{c.get(r, float('nan')):12.4g}" for c in columns.values()))
  return "\n".join(lines)


def _rescaled(target: dict[str, float], like: dict[str, float], spread: dict[str, float]) -> dict[str, float]:
  """Ukryte wagi profilu w skali wag systemu (ta sama suma waga × rozrzut), żeby dało się je porównać."""
  rules = [r for r in like if spread.get(r, 0) > 0 and r in target]
  k = sum(like[r] * spread[r] for r in rules) / (sum(target[r] * spread[r] for r in rules) or 1)
  return {r: target[r] * k for r in rules}


def _save(engine, db: Path, args, weights, prefs, source: str) -> None:
  """Najpierw sprawdza wszystko, co może się nie udać (plik config.json, historia ocen), dopiero potem zapisuje.
  Baza, config.json i historia zmieniają się razem: zapis bazy zatwierdza się na końcu, a gdy cokolwiek się nie uda,
  pliki wracają do stanu sprzed zapisu."""
  history = feedback_path(db)
  read_feedback(history)  # zepsuta historia: błąd przed zapisem, a nie po nim
  config_text = prepare_config_file(args.config, weights) if args.config else None
  old_config = args.config.read_text(encoding="utf-8") if args.config else None
  old_size = history.stat().st_size if history.exists() else None
  lines = separator(history) + feedback_lines(prefs, source, str(args.pool))
  try:
    with engine.begin() as conn:
      write_weights(conn, weights)
      if config_text is not None:
        replace_file(args.config, config_text)
      with history.open("a", encoding="utf-8") as f:
        f.write(lines)
  except BaseException as e:
    _restore(args.config, old_config, history, old_size)
    if isinstance(e, OSError):
      raise StoreError(f"Nie można dopisać ocen do {history}: {e}") from e
    raise
  count = sum(1 for line in history.read_text(encoding="utf-8").splitlines() if line.strip())
  print(f"\nZapisano wagi do bazy {db}" + (f" i {args.config}" if args.config else "")
        + f", historia ocen: {history} ({count} ocen)")


def _restore(config: Path | None, old_config: str | None, history: Path, old_size: int | None) -> None:
  """Pliki jak przed nieudanym zapisem (baza wycofuje się sama, bo transakcja nie doszła do commita).
  Każdy plik osobno: błąd przy jednym nie zostawia drugiego zmienionego. Taki błąd tylko zgłasza, a dalej leci
  pierwotny wyjątek zapisu."""
  try:
    if old_config is not None:
      replace_file(config, old_config)
  except StoreError as e:
    print(f"Nie udało się przywrócić {config}: {e}", file=sys.stderr)
  try:
    if old_size is None:
      history.unlink(missing_ok=True)
    elif history.exists():
      with history.open("r+b") as f:
        f.truncate(old_size)
  except OSError as e:
    print(f"Nie udało się przywrócić historii {history}: {e}", file=sys.stderr)


def _simulate(args, engine, db, config, vectors, spread) -> int:
  try:
    profile = load_profiles()[args.profile]
  except KeyError:
    print(f"Nieznany profil {args.profile}. Dostępne: {', '.join(load_profiles())}", file=sys.stderr)
    return 2
  rng = random.Random(args.seed)
  ids = list(vectors)
  try:
    test_pairs = sample_pairs(ids, args.test_pairs, rng)
    test = judge(profile, test_pairs, vectors, rng)  # przed parami uczącymi: ten sam test przy każdym --pairs
    train_pairs = sample_pairs(ids, args.pairs, rng, exclude=set(test_pairs))
  except ValueError as e:
    print(f"{e}. Zmniejsz --pairs albo --test-pairs.", file=sys.stderr)
    return 2
  train = judge(profile, train_pairs, vectors, rng)
  before = soft_weights(config)
  after = fit(train, before, spread)
  plans = list(vectors.values())
  print(f"Profil {profile.name}: {profile.description} (szum {profile.noise})")
  print(f"{len(train)} ocen do uczenia, {len(test)} par testowych, {len(plans)} planów\n")
  print(f"  trafność par testowych   {pairwise_accuracy(test, before):.3f} -> {pairwise_accuracy(test, after):.3f}")
  print(f"  Kendall tau z profilem   {kendall_tau(plans, before, profile.weights):.3f} -> "
        f"{kendall_tau(plans, after, profile.weights):.3f}\n")
  print(_table({"przed": before, "po": after, "profil": _rescaled(profile.weights, before, spread)}))
  if args.apply:
    _save(engine, db, args, after, train, f"sim:{profile.name}")
  return 0


def _prefer(args, engine, db, config, vectors, spread) -> int:
  missing = [i for i in (args.better, args.worse) if i not in vectors]
  if missing or args.better == args.worse:
    print(f"Podaj dwa różne plany z puli. Nieznane: {', '.join(missing) or 'brak'}", file=sys.stderr)
    return 2
  pref = Preference(vectors[args.better], vectors[args.worse], args.better, args.worse)
  before = soft_weights(config)
  after = fit([pref], before, spread, l2=ONLINE_L2)
  def verdict(w):
    return "lepszy" if pairwise_accuracy([pref], w) == 1 else "nie lepszy"
  print(f"{args.better} lepszy od {args.worse}. Według wag przed: {verdict(before)}, po: {verdict(after)}\n")
  print(_table({"przed": before, "po": after}))
  _save(engine, db, args, after, [pref], "cli")
  return 0


@closed_pipe_safe
def main(argv: list[str] | None = None) -> int:
  """Punkt wejścia `krok-learn`; zwraca 0, a 2 przy złych danych lub argumentach."""
  safe_output()
  p = argparse.ArgumentParser(prog="krok-learn", description="Uczenie wag reguł miękkich z ocen planisty (K.R.O.K. #38)")
  p.add_argument("--db", type=Path, help="baza z konfiguracją (domyślnie $KROK_DB albo data/krok.db)")
  p.add_argument("--config", type=Path, help="zapisz wagi także do tego config.json")
  sub = p.add_subparsers(dest="command", required=True)
  sim = sub.add_parser("simulate", help="symulowany planista ocenia pary planów, wagi uczą się na jego ocenach")
  sim.add_argument("--pool", type=Path, required=True, help="pula planów z krok-pool")
  sim.add_argument("--profile", required=True, help=f"profil planisty: {', '.join(load_profiles())}")
  sim.add_argument("--pairs", type=int, default=40, help="ile ocen do uczenia (domyślnie %(default)s)")
  sim.add_argument("--test-pairs", type=int, default=300, help="ile par do oceny trafności (domyślnie %(default)s)")
  sim.add_argument("--seed", type=int, default=1)
  sim.add_argument("--apply", action="store_true", help="zapisz nauczone wagi i oceny (bez tego tylko raport)")
  pref = sub.add_parser("prefer", help="dopisz jedną ocenę planisty i popraw wagi (adaptacja przyrostowa)")
  pref.add_argument("better", help="id planu lepszego")
  pref.add_argument("worse", help="id planu gorszego")
  pref.add_argument("--pool", type=Path, required=True, help="pula planów z krok-pool")
  args = p.parse_args(argv)
  if args.command == "simulate" and (args.pairs < 1 or args.test_pairs < 1):
    p.error("--pairs i --test-pairs muszą być dodatnie")

  try:
    pool = PlanPool.model_validate_json(args.pool.read_text(encoding="utf-8"))
  except (OSError, ValueError) as e:  # ValidationError dziedziczy po ValueError
    print(f"Nie można wczytać puli {args.pool}: {e}", file=sys.stderr)
    return 2
  db = db_path(args.db)
  if not db.is_file():
    print(f"Brak bazy {db}. Najpierw uruchom: krok-db import <katalog z danymi>", file=sys.stderr)
    return 2
  engine = connect(db)
  try:
    config = read_config(engine)
    check_pool(config, pool.rules_snapshot)
    vectors = {e.plan_id: e.metrics for e in pool.plans}
    spread = scales(list(vectors.values()))
    run = _simulate if args.command == "simulate" else _prefer
    return run(args, engine, db, config, vectors, spread)
  except (StoreError, ProfileError) as e:
    print(e, file=sys.stderr)
    return 2
  except (SQLAlchemyError, ValidationError) as e:
    print(f"{db} nie jest bazą K.R.O.K. po krok-db import: {type(e).__name__}", file=sys.stderr)
    return 2
  finally:
    engine.dispose()


if __name__ == "__main__":
  sys.exit(main())
