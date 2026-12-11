"""uv run krok-eval --pool data/generated/pool-mini.json
   uv run krok-eval --pool data/generated/pool-mini.json --seeds 20 --out wyniki.md --json wyniki.json"""

import argparse
import json
import random
import statistics
import sys
from pathlib import Path

from krok.console import closed_pipe_safe, safe_output
from krok.model import SoftMetrics
from krok.pool.pool import PlanPool

from .model import ONLINE_L2, cost, fit, kendall_tau, pairwise_accuracy, scales
from .simulate import Profile, ProfileError, judge, load_profiles, sample_pairs
from .store import soft_weights

SIZES = (5, 10, 20, 40)
TOP = 10


# --- metryki ---

def _ranks(values: list[float]) -> list[float]:
  order = sorted(range(len(values)), key=values.__getitem__)
  ranks = [0.0] * len(values)
  i = 0
  while i < len(order):
    j = i
    while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
      j += 1
    for k in range(i, j + 1):
      ranks[order[k]] = (i + j) / 2 + 1
    i = j + 1
  return ranks


def spearman(vectors: list[SoftMetrics], a: dict[str, float], b: dict[str, float]) -> float:
  ra, rb = _ranks([cost(v, a) for v in vectors]), _ranks([cost(v, b) for v in vectors])
  if len(set(ra)) < 2 or len(set(rb)) < 2:
    return float("nan")
  return statistics.correlation(ra, rb)


def _scores(test, vectors, weights, truth) -> dict[str, float]:
  return {"accuracy": pairwise_accuracy(test, weights), "kendall": kendall_tau(vectors, weights, truth),
          "spearman": spearman(vectors, weights, truth)}


def _choice(ids: list[str], vectors: dict[str, SoftMetrics], weights: dict[str, float], truth: dict[str, float]) -> dict:
  best = min(ids, key=lambda i: (cost(vectors[i], weights), i))
  true_costs = {i: cost(vectors[i], truth) for i in ids}
  lo, hi = min(true_costs.values()), max(true_costs.values())
  rank = 1 + sum(c < true_costs[best] for c in true_costs.values())
  return {"planId": best, "rank": rank, "regret": (true_costs[best] - lo) / (hi - lo) if hi > lo else 0.0,
          "profileCost": true_costs[best], "metrics": vectors[best]}


def top_overlap(vectors: dict[str, SoftMetrics], weights: dict[str, float], truth: dict[str, float], k: int = TOP) -> float:
  def top(w):
    return set(sorted(vectors, key=lambda i: (cost(vectors[i], w), i))[:k])
  return len(top(weights) & top(truth)) / min(k, len(vectors))


def rescaled(truth: dict[str, float], like: dict[str, float], spread: dict[str, float]) -> dict[str, float]:
  rules = [r for r in like if spread.get(r, 0) > 0 and r in truth]
  k = sum(like[r] * spread[r] for r in rules) / (sum(truth[r] * spread[r] for r in rules) or 1)
  return {r: truth[r] * k for r in rules}


# --- eksperyment ---

def run_seed(profile: Profile, vectors: dict[str, SoftMetrics], defaults: dict[str, float], seed: int,
             sizes=SIZES, test_pairs: int = 300) -> dict:
  ids = list(vectors)
  plans = list(vectors.values())
  spread = scales(plans)
  rng = random.Random(seed)
  test_ids = sample_pairs(ids, test_pairs, rng)
  test = judge(profile, test_ids, vectors, rng)
  train = judge(profile, sample_pairs(ids, max(sizes), rng, exclude=set(test_ids)), vectors, rng)

  def scores(w):
    return _scores(test, plans, w, profile.weights)

  batch = {0: scores(defaults)}
  learned = {}
  for n in sizes:
    learned[n] = fit(train[:n], defaults, spread)
    batch[n] = scores(learned[n])
  online, w = {0: batch[0]}, dict(defaults)
  for i, pref in enumerate(train, 1):
    w = fit([pref], w, spread, l2=ONLINE_L2)
    if i in sizes:
      online[i] = scores(w)
  return {
    "seed": seed, "batch": batch, "online": online, "oracle": scores(profile.weights)["accuracy"],
    "weights": learned[max(sizes)],
    "top": {"default": top_overlap(vectors, defaults, profile.weights),
            "learned": top_overlap(vectors, learned[max(sizes)], profile.weights)},
    "choice": {"default": _choice(ids, vectors, defaults, profile.weights),
               "learned": _choice(ids, vectors, learned[max(sizes)], profile.weights),
               "profile": _choice(ids, vectors, profile.weights, profile.weights)},
  }


def evaluate(pool: PlanPool, profiles: list[Profile], seeds: list[int], sizes=SIZES, test_pairs: int = 300) -> dict:
  vectors = {p.plan_id: p.metrics for p in pool.plans}
  defaults = soft_weights(pool.rules_snapshot)
  spread = scales(list(vectors.values()))
  return {
    "pool": {"preset": pool.preset, "seed": pool.seed, "plans": len(vectors)}, "top": min(TOP, len(vectors)),
    "seeds": seeds, "sizes": list(sizes), "testPairs": test_pairs, "defaults": defaults, "spread": spread,
    "profiles": {p.name: {"description": p.description, "noise": p.noise, "weights": p.weights,
                          "runs": [run_seed(p, vectors, defaults, s, sizes, test_pairs) for s in seeds]}
                 for p in profiles},
  }


# --- raport ---

def _ms(values: list[float], digits: int = 3) -> str:
  values = [v for v in values if v == v]
  if not values:
    return "—"
  mean = statistics.mean(values)
  sd = statistics.pstdev(values) if len(values) > 1 else 0.0
  return f"{mean:.{digits}f} ± {sd:.{digits}f}".replace(".", ",")


def _num(v: float, digits: int = 3) -> str:
  return f"{v:.{digits}g}".replace(".", ",")


def _curve(name: str, runs: list[dict], sizes: list[int], mode: str) -> list[str]:
  rows = []
  for n in [0, *sizes]:
    cells = [_ms([r[mode][n][m] for r in runs]) for m in ("accuracy", "kendall", "spearman")]
    rows.append(f"| `{name}` | {n} | " + " | ".join(cells) + " |")
  return rows


def report(res: dict) -> str:
  sizes, runs_by = res["sizes"], {n: p["runs"] for n, p in res["profiles"].items()}
  pool = res["pool"]
  out = [f"Pula `{pool['preset']}` (seed {pool['seed']}, {pool['plans']} planów), {len(res['seeds'])} ziaren "
         f"({res['seeds'][0]}–{res['seeds'][-1]}), {res['testPairs']} par testowych rozłącznych z uczącymi. "
         "Wartości: średnia ± odchylenie standardowe po ziarnach.", ""]
  for mode, title in (("batch", "Krzywa uczenia: wszystkie oceny naraz (`L2`)"),
                      ("online", "Krzywa uczenia: oceny po jednej, adaptacja przyrostowa (`ONLINE_L2`)")):
    out += [f"### {title}", "", "| Profil | Ocen | Trafność par | Kendall τ_b | Spearman ρ |", "|---|---|---|---|---|"]
    for name, runs in runs_by.items():
      out += _curve(name, runs, sizes, mode)
    out.append("")
  out += ["### Trafność wag profilu (punkt odniesienia)", "",
          "Trafność ukrytych wag profilu na tych samych parach testowych. Planista jest omylny, więc ukryte wagi też "
          "mylą się na części par. Inne wagi mogą przypadkiem trafić w zaszumione oceny lepiej, więc to punkt "
          "odniesienia, a nie granica.", "",
          "| Profil | Szum | Trafność wag profilu |", "|---|---|---|"]
  for name, p in res["profiles"].items():
    out.append(f"| `{name}` | {_num(p['noise'])} | {_ms([r['oracle'] for r in p['runs']])} |")
  n, top = max(sizes), res["top"]
  out += ["", f"### Plan wybrany przed i po uczeniu ({n} ocen)", "",
          "Plan wybrany = najtańszy plan puli według wag. Pozycja i strata są liczone kosztem według ukrytych wag "
          "profilu: pozycja 1 to plan najlepszy dla planisty, strata 0 to plan najlepszy, 1 to najgorszy w puli.", "",
          f"Wspólne top {top} = część {top} najtańszych planów według wag, która jest też wśród {top} najlepszych "
          "dla profilu.", "",
          f"| Profil | Pozycja: domyślne | Pozycja: po uczeniu | Strata: domyślne | Strata: po uczeniu | "
          f"Wspólne top {top}: domyślne | Wspólne top {top}: po uczeniu |",
          "|---|---|---|---|---|---|---|"]
  for name, runs in runs_by.items():
    d, l = [r["choice"]["default"] for r in runs], [r["choice"]["learned"] for r in runs]
    out.append(f"| `{name}` | {d[0]['rank']} | {_ms([c['rank'] for c in l], 1)} | {_num(d[0]['regret'])} | "
               f"{_ms([c['regret'] for c in l])} | {_num(runs[0]['top']['default'])} | "
               f"{_ms([r['top']['learned'] for r in runs], 2)} |")
  seed = res["seeds"][0]
  out += ["", f"### Metryki z #3 planów wybranych (ziarno {seed})", ""]
  rules = list(res["defaults"])
  for name, runs in runs_by.items():
    c = runs[0]["choice"]
    out += [f"`{name}`", "", f"| Reguła | Wagi domyślne: {c['default']['planId']} | Po uczeniu: {c['learned']['planId']} | "
            f"Najlepszy dla profilu: {c['profile']['planId']} |", "|---|---|---|---|"]
    for r in rules:
      out.append(f"| `{r}` | " + " | ".join(_num(c[k]["metrics"].get(r, 0.0), 4) for k in ("default", "learned", "profile")) + " |")
    out.append("| koszt według profilu | " + " | ".join(_num(c[k]["profileCost"], 4) for k in ("default", "learned", "profile")) + " |")
    out.append("| pozycja w puli | " + " | ".join(str(c[k]["rank"]) for k in ("default", "learned", "profile")) + " |")
    out.append("")
  out += [f"### Wagi po uczeniu ({n} ocen, średnia po ziarnach)", "",
          "W nawiasie ukryte wagi profilu w skali wag systemu (ta sama suma waga × rozrzut co wagi domyślne).", "",
          "| Reguła | Domyślne | " + " | ".join(f"`{name}`" for name in runs_by) + " |",
          "|---|---|" + "---|" * len(runs_by)]
  truths = {name: rescaled(p["weights"], res["defaults"], res["spread"]) for name, p in res["profiles"].items()}
  for r in rules:
    cells = []
    for name, runs in runs_by.items():
      learned = _num(statistics.mean(x["weights"][r] for x in runs), 3)
      cells.append(f"{learned} ({_num(truths[name][r], 3)})" if r in truths[name] else learned)
    out.append(f"| `{r}` | {_num(res['defaults'][r], 4)} | " + " | ".join(cells) + " |")
  return "\n".join(out) + "\n"


def _json_safe(value):
  if isinstance(value, float) and value != value:
    return None
  if isinstance(value, dict):
    return {k: _json_safe(v) for k, v in value.items()}
  if isinstance(value, list):
    return [_json_safe(v) for v in value]
  return value


# --- CLI ---

@closed_pipe_safe
def main(argv: list[str] | None = None) -> int:
  safe_output()
  p = argparse.ArgumentParser(prog="krok-eval", description="Ewaluacja uczenia wag reguł miękkich (K.R.O.K. #39)")
  p.add_argument("--pool", type=Path, required=True, help="pula planów z krok-pool")
  p.add_argument("--profile", action="append", help="profil planisty (domyślnie wszystkie, można powtórzyć)")
  p.add_argument("--seeds", type=int, default=20, help="liczba ziaren 1..N (domyślnie %(default)s)")
  p.add_argument("--sizes", default=",".join(map(str, SIZES)), help="liczby ocen uczących (domyślnie %(default)s)")
  p.add_argument("--test-pairs", type=int, default=300, help="liczba par testowych (domyślnie %(default)s)")
  p.add_argument("--out", type=Path, help="zapisz raport Markdown do pliku")
  p.add_argument("--json", type=Path, help="zapisz pełne wyniki JSON do pliku")
  args = p.parse_args(argv)
  try:
    sizes = sorted({int(s) for s in args.sizes.split(",")})
  except ValueError:
    p.error("--sizes to liczby oddzielone przecinkami, np. 5,10,20,40")
  if args.seeds < 1 or args.test_pairs < 1 or sizes[0] < 1:
    p.error("--seeds, --test-pairs i --sizes muszą być dodatnie")

  try:
    pool = PlanPool.model_validate_json(args.pool.read_text(encoding="utf-8"))
    available = load_profiles()
  except (OSError, ValueError) as e:
    print(f"Nie można wczytać puli {args.pool}: {e}", file=sys.stderr)
    return 2
  except ProfileError as e:
    print(e, file=sys.stderr)
    return 2
  unknown = [n for n in args.profile or [] if n not in available]
  if unknown:
    print(f"Nieznane profile: {', '.join(unknown)}. Dostępne: {', '.join(available)}", file=sys.stderr)
    return 2
  profiles = [available[n] for n in args.profile or available]
  try:
    res = evaluate(pool, profiles, list(range(1, args.seeds + 1)), sizes, args.test_pairs)
  except ValueError as e:
    print(f"{e}. Zmniejsz --sizes albo --test-pairs.", file=sys.stderr)
    return 2
  text = report(res)
  if args.out:
    args.out.write_text(text, encoding="utf-8")
  if args.json:
    args.json.write_text(json.dumps(_json_safe(res), ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
  print(text)
  return 0


if __name__ == "__main__":
  sys.exit(main())
