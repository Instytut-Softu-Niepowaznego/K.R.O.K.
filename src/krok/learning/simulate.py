"""Symulowany planista (#38, #39): profil z ukrytymi wagami porównuje pary planów z puli."""

import math
import random
import statistics
import tomllib
from dataclasses import dataclass
from importlib.resources import files
from itertools import combinations
from pathlib import Path

from krok.model import SoftMetrics

from .model import Preference, cost


@dataclass(frozen=True)
class Profile:
  name: str
  description: str
  weights: dict[str, float]
  noise: float = 0.0


class ProfileError(ValueError):
  """Nieznany profil albo zły plik profili."""


def load_profiles(path=None) -> dict[str, Profile]:
  """Profile z `profiles.toml` w pakiecie albo z podanego pliku."""
  source = Path(path) if path else files("krok.learning") / "profiles.toml"
  try:
    data = tomllib.loads(source.read_text(encoding="utf-8"))
    return {name: Profile(name, p.get("description", ""), {k: float(v) for k, v in p["weights"].items()},
                          float(p.get("noise", 0.0))) for name, p in data.items()}
  except (OSError, tomllib.TOMLDecodeError, KeyError, TypeError, ValueError, AttributeError) as e:
    raise ProfileError(f"Nie można wczytać profili z {source}: {e}") from e


def sample_pairs(ids: list[str], count: int, rng: random.Random, exclude: set = frozenset()) -> list[tuple[str, str]]:
  """`count` różnych par planów (bez par z `exclude`, w dowolnej kolejności planów), w losowej kolejności."""
  excluded = {tuple(sorted(p)) for p in exclude}
  pool = [p for p in combinations(sorted(ids), 2) if p not in excluded]
  if count > len(pool):
    raise ValueError(f"Pula ma tylko {len(pool)} wolnych par planów, a potrzeba {count}")
  return [p if rng.random() < 0.5 else (p[1], p[0]) for p in rng.sample(pool, count)]


def judge(profile: Profile, pairs: list[tuple[str, str]], vectors: dict[str, SoftMetrics],
          rng: random.Random) -> list[Preference]:
  """Oceny planisty dla par: który plan z pary jest lepszy według jego ukrytych wag."""
  spread = statistics.pstdev([cost(v, profile.weights) for v in vectors.values()]) or 1.0
  out = []
  for a, b in pairs:
    diff = cost(vectors[b], profile.weights) - cost(vectors[a], profile.weights)  # > 0: a jest lepszy
    if profile.noise > 0:
      a_wins = rng.random() < 1 / (1 + math.exp(max(min(-diff / (profile.noise * spread), 700), -700)))
    else:
      a_wins = diff > 0 or (diff == 0 and rng.random() < 0.5)
    better, worse = (a, b) if a_wins else (b, a)
    out.append(Preference(vectors[better], vectors[worse], better, worse))
  return out
