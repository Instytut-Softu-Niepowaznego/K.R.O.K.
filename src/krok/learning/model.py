"""Uczenie wag reguł miękkich z preferencji planisty (#38): model Bradley–Terry, czyli regresja logistyczna na
różnicach znormalizowanych wektorów metryk, w czystym Pythonie.

Ocena planu to koszt `sum(weight * value)` z kryteriów (#3): mniejszy koszt = lepszy plan. Model zakłada
P(A lepszy od B) = σ(koszt(B) − koszt(A)). Cechy dzielimy przez rozrzut reguły w puli (`scales`), bo skale są
bardzo różne (minuty okienek vs liczba przejść). Wtedy koszt = Σ θ_j · v_j / s_j, a waga w jednostkach surowych
to w_j = θ_j / s_j (odskalowanie). Model wyznacza wagi tylko z dokładnością do stałego mnożnika, więc po uczeniu
skalujemy je tak, żeby suma θ była taka jak przed uczeniem: wagi reguł, których nie uczymy, zachowują sens.
"""

import math
import statistics
from dataclasses import dataclass

from krok.model import SoftMetrics

MIN_START = 1e-3  # waga 0 w konfiguracji: start uczenia od małej dodatniej (logarytm zera nie istnieje)
# Siła przyciągania do wag startowych (kara za kwadrat logarytmu względnej zmiany wagi). Wartości z pomiaru na puli
# mini: docs/etap4/uczenie-wag.md (sekcja „Adaptacja przyrostowa”).
BATCH_L2 = 0.01
ONLINE_L2 = 1.0


@dataclass(frozen=True)
class Preference:
  """Planista uznał plan `better` za lepszy od `worse`."""

  better: SoftMetrics
  worse: SoftMetrics
  better_id: str = ""
  worse_id: str = ""


def scales(vectors: list[SoftMetrics]) -> dict[str, float]:
  """Rozrzut (odchylenie standardowe) każdej reguły w puli. Reguła o stałej wartości ma 0 i nie da się jej uczyć."""
  rules = sorted(set().union(*vectors)) if vectors else []
  return {r: statistics.pstdev([v.get(r, 0.0) for v in vectors]) for r in rules}


def learnable(weights: dict[str, float], spread: dict[str, float]) -> list[str]:
  """Reguły do uczenia: z wagą w konfiguracji i ze zmiennością w puli (np. bez `stabilnosc-planu`, zawsze 0)."""
  return [r for r in weights if spread.get(r, 0.0) > 0]


def cost(vector: SoftMetrics, weights: dict[str, float]) -> float:
  """Koszt planu z kryteriów: suma waga × wartość. Mniejszy = lepszy."""
  return sum(w * vector.get(r, 0.0) for r, w in weights.items())


def _sigmoid(x: float) -> float:
  return 1 / (1 + math.exp(-x)) if x >= 0 else math.exp(x) / (1 + math.exp(x))


def _log1pexp(a: float) -> float:
  """log(1 + e^a) bez przepełnienia."""
  return a + math.log1p(math.exp(-a)) if a > 0 else math.log1p(math.exp(a))


def fit(prefs: list[Preference], weights: dict[str, float], spread: dict[str, float], *, l2: float = BATCH_L2,
        epochs: int = 2000) -> dict[str, float]:
  """Nowe wagi reguł miękkich po preferencjach `prefs`, zaczynając od `weights` (np. z konfiguracji).

  Uczymy logarytmów wag: wagi zostają dodatnie bez sztucznego progu, a kara `l2` liczy względną zmianę wagi,
  więc reguła z małą wagą nie spada do zera po jednej ocenie. `weights` są rozkładem a priori: mało ocen zmienia
  wagi trochę, dużo ocen bardziej. Adaptacja przyrostowa to to samo wywołanie z bieżącymi wagami, samymi nowymi
  ocenami i większym `l2` (`ONLINE_L2`). Reguły bez zmienności w puli zachowują wagę. Zwraca wszystkie wagi.
  """
  rules = learnable(weights, spread)
  if not rules or not prefs:
    return dict(weights)
  prior = [max(weights[r], 0.0) * spread[r] for r in rules]
  mean = sum(prior) / len(prior) or 1.0
  start = [math.log(max(p / mean, MIN_START)) for p in prior]  # θ ≈ 1 na regułę: skala współczynników logistycznych
  # Różnica „gorszy − lepszy”: model ma dawać dodatnie θ·x, czyli wyższy koszt planu gorszego.
  xs = [[(p.worse.get(r, 0.0) - p.better.get(r, 0.0)) / spread[r] for r in rules] for p in prefs]
  n = len(xs)

  def loss_grad(u):
    theta = [math.exp(v) for v in u]
    loss = l2 * sum((v - s) ** 2 for v, s in zip(u, start))
    grad = [2 * l2 * (v - s) for v, s in zip(u, start)]
    for x in xs:
      z = sum(t * v for t, v in zip(theta, x))
      loss += _log1pexp(-z) / n
      miss = _sigmoid(-z)  # P(model myli się co do tej pary)
      for j, v in enumerate(x):
        grad[j] -= miss * v * theta[j] / n
    return loss, grad

  u, lr = list(start), 1.0
  loss, grad = loss_grad(u)
  for _ in range(epochs):
    if max(abs(g) for g in grad) < 1e-7:
      break
    while True:  # spadek gradientu z cofaniem kroku: zbieżny bez strojenia długości kroku
      cand = [v - lr * g for v, g in zip(u, grad)]
      new_loss, new_grad = loss_grad(cand)
      if new_loss <= loss - 1e-4 * lr * sum(g * g for g in grad) or lr < 1e-12:
        break
      lr /= 2
    u, loss, grad, lr = cand, new_loss, new_grad, lr * 2
  theta = [math.exp(v) for v in u]
  k = sum(prior) / sum(theta)  # ta sama suma waga × rozrzut co przed uczeniem
  out = dict(weights)
  out.update({r: t * k / spread[r] for r, t in zip(rules, theta)})
  return out


def pairwise_accuracy(prefs: list[Preference], weights: dict[str, float]) -> float:
  """Część par, w których wagi dają planowi lepszemu niższy koszt (remis liczy się jako pół)."""
  if not prefs:
    return float("nan")
  hits = 0.0
  for p in prefs:
    diff = cost(p.worse, weights) - cost(p.better, weights)
    hits += 1.0 if diff > 0 else 0.5 if diff == 0 else 0.0
  return hits / len(prefs)


def kendall_tau(vectors: list[SoftMetrics], a: dict[str, float], b: dict[str, float]) -> float:
  """Zgodność rankingów planów według dwóch zestawów wag: 1 = ten sam porządek, −1 = odwrotny."""
  ca, cb = [cost(v, a) for v in vectors], [cost(v, b) for v in vectors]
  concordant = discordant = 0
  for i in range(len(vectors)):
    for j in range(i + 1, len(vectors)):
      s = (ca[i] - ca[j]) * (cb[i] - cb[j])
      concordant += s > 0
      discordant += s < 0
  pairs = concordant + discordant
  return (concordant - discordant) / pairs if pairs else float("nan")
