"""uv run krok-pool --preset mini --seed 42 --count 80
   uv run krok-pool --data data/generated/mini --out data/generated/pool-mini.json"""

import argparse
import statistics
import sys
from pathlib import Path

from pydantic import ValidationError

from krok.console import closed_pipe_safe, describe, safe_output, write_outputs
from krok.generator import generate, load_preset
from krok.model import DatasetError, dump_json, load_dataset, reference_errors
from krok.validation import ConfigError

from .pool import GeneratorBug, PlanPool, PoolError, generate_pool


def render(pool: PlanPool) -> str:
  """Rozrzut metryk miękkich w puli: reguła o stałej wartości nie da się nauczyć (#38)."""
  lines = [f"{len(pool.plans)} planów z {pool.attempts} prób (seed {pool.seed})", "",
           f"  {'reguła':28} {'min':>8} {'max':>8} {'średnia':>8} {'odch.':>8}"]
  for rule_id in pool.plans[0].metrics:
    v = [p.metrics[rule_id] for p in pool.plans]
    lines.append(f"  {rule_id:28} {min(v):8.1f} {max(v):8.1f} {statistics.mean(v):8.1f} {statistics.pstdev(v):8.1f}")
  return "\n".join(lines)


@closed_pipe_safe
def main(argv: list[str] | None = None) -> int:
  """Punkt wejścia `krok-pool`; zwraca 0 po zapisie puli, 1 gdy nie udało się zebrać puli, 2 przy złych danych."""
  safe_output()
  p = argparse.ArgumentParser(prog="krok-pool", description="Pula wariantów planów dla uczenia wag (K.R.O.K. #37)")
  src = p.add_mutually_exclusive_group(required=True)
  src.add_argument("--data", type=Path, help="katalog z danymi w formacie z modelu domeny (np. z krok-gen)")
  src.add_argument("--preset", help="wygeneruj dane z presetu w pamięci (domyślne ziarno presetu)")
  p.add_argument("--seed", type=int, default=42, help="ziarno puli (domyślnie 42)")
  p.add_argument("--count", type=int, default=80, help="liczba planów (domyślnie 80)")
  p.add_argument("--out", type=Path, help="plik puli (domyślnie data/generated/pool-<preset albo katalog>.json)")
  p.add_argument("-q", "--quiet", action="store_true", help="bez podsumowania w terminalu")
  args = p.parse_args(argv)
  if args.count < 1:
    p.error("--count musi być dodatnie")

  preset = None
  try:
    if args.preset:
      loaded = load_preset(args.preset)
      preset = loaded.name  # --preset może być ścieżką do .toml: nazwa z presetu, nie z argumentu
      ds = generate(loaded).dataset
    else:
      ds = load_dataset(args.data)
  except ValidationError as e:  # przed ValueError: ValidationError dziedziczy po ValueError
    print(f"Dane nie przechodzą walidacji modelu: {describe(e)}. Najpierw import i czyszczenie (#9).", file=sys.stderr)
    return 2
  except (DatasetError, ValueError) as e:
    print(f"Nie można wczytać danych: {describe(e)}", file=sys.stderr)
    return 2
  broken = reference_errors(ds)
  if broken:
    print(f"Dane mają {len(broken)} błędów spójności, np. {broken[0]}. Najpierw import i czyszczenie (#9).", file=sys.stderr)
    return 2

  try:
    pool = generate_pool(ds, args.count, args.seed, preset=preset)
  except ConfigError as e:
    print(f"Zasady w konfiguracji są niepoprawne: {e}", file=sys.stderr)
    return 2
  except PoolError as e:
    print(f"Nie udało się zebrać puli: {e}", file=sys.stderr)
    return 1
  except GeneratorBug as e:  # błąd generatora, nie danych: komunikat zamiast tracebacku, ale z treścią naruszenia
    print(f"Generator zbudował plan, który walidator odrzuca (błąd w krok.pool): {e}", file=sys.stderr)
    return 1
  name = preset or args.data.resolve().name or "dane"  # `--data .` → nazwa bieżącego katalogu
  out = args.out or Path("data/generated") / f"pool-{name}.json"
  failed = write_outputs(out.parent, {out.name: dump_json(pool.model_dump(mode="json"))})
  if failed:
    print(failed, file=sys.stderr)
    return 2
  if not args.quiet:
    print(render(pool))
    print(f"\nZapisano {out}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
