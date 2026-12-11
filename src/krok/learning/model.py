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

# Siła przyciągania do wag startowych: kara za kwadrat logarytmu względnej zmiany wagi. Strata to suma po ocenach,
# więc im więcej ocen, tym słabsza kara względem danych. Wartości z pomiaru na puli mini (docs/etap4/uczenie-wag.md):
# L2 dla wielu ocen naraz, ONLINE_L2 dla jednej nowej oceny, gdy bieżące wagi podsumowują wcześniejsze oceny.
L2 = 0.3
ONLINE_L2 = 1.0
MAX_LOG = 50.0  # |log θ| ponad to: krok optymalizacji odrzucony zamiast przepełnienia exp()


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
  """Reguły do uczenia: z dodatnią wagą w konfiguracji i ze zmiennością w puli (np. bez `stabilnosc-planu`, zawsze 0).
  Waga 0 to reguła wyłączona przez planistę: uczenie jej nie włącza."""
  return [r for r in weights if weights[r] > 0 and spread.get(r, 0.0) > 0]


def cost(vector: SoftMetrics, weights: dict[str, float]) -> float:
  """Koszt planu z kryteriów: suma waga × wartość. Mniejszy = lepszy."""
  return sum(w * vector.get(r, 0.0) for r, w in weights.items())


def _sigmoid(x: float) -> float:
  return 1 / (1 + math.exp(-x)) if x >= 0 else math.exp(x) / (1 + math.exp(x))


def _log1pexp(a: float) -> float:
  """log(1 + e^a) bez przepełnienia."""
  return a + math.log1p(math.exp(-a)) if a > 0 else math.log1p(math.exp(a))


def fit(prefs: list[Preference], weights: dict[str, float], spread: dict[str, float], *, l2: float = L2,
        epochs: int = 2000) -> dict[str, float]:
  """Nowe wagi reguł miękkich po preferencjach `prefs`, zaczynając od `weights` (np. z konfiguracji).

  Uczymy logarytmów wag: wagi zostają dodatnie bez sztucznego progu, a kara `l2` liczy względną zmianę wagi,
  więc reguła z małą wagą nie spada do zera po jednej ocenie. `weights` są rozkładem a priori: mało ocen zmienia
  wagi trochę, dużo ocen bardziej (strata jest sumą po ocenach, a kara stała). Adaptacja przyrostowa to to samo
  wywołanie z bieżącymi wagami i samymi nowymi ocenami. Reguły bez zmienności w puli zachowują wagę.
  Zwraca wszystkie wagi.
  """
  rules = learnable(weights, spread)
  if not rules or not prefs:
    return dict(weights)
  prior = [weights[r] * spread[r] for r in rules]
  mean = sum(prior) / len(prior)
  start = [math.log(p / mean) for p in prior]  # θ ≈ 1 na regułę: skala współczynników logistycznych
  # Różnica „gorszy − lepszy”: model ma dawać dodatnie θ·x, czyli wyższy koszt planu gorszego.
  xs = [[(p.worse.get(r, 0.0) - p.better.get(r, 0.0)) / spread[r] for r in rules] for p in prefs]

  def loss_grad(u):
    if max(abs(v) for v in u) > MAX_LOG:
      return math.inf, [0.0] * len(u)
    theta = [math.exp(v) for v in u]
    loss = l2 * sum((v - s) ** 2 for v, s in zip(u, start))
    grad = [2 * l2 * (v - s) for v, s in zip(u, start)]
    for x in xs:
      z = sum(t * v for t, v in zip(theta, x))
      loss += _log1pexp(-z)
      miss = _sigmoid(-z)  # P(model myli się co do tej pary)
      for j, v in enumerate(x):
        grad[j] -= miss * v * theta[j]
    return loss, grad

  u, lr = list(start), 1.0
  loss, grad = loss_grad(u)
  for _ in range(epochs):
    if max(abs(g) for g in grad) < 1e-7:
      break
    # Spadek gradientu z cofaniem kroku: zbieżny bez strojenia długości kroku. Krok bez spadku straty
    # (także poza MAX_LOG) jest odrzucany, a gdy nie da się już zmniejszyć kroku, kończymy.
    while lr >= 1e-12:
      cand = [v - lr * g for v, g in zip(u, grad)]
      new_loss, new_grad = loss_grad(cand)
      if new_loss <= loss - 1e-4 * lr * sum(g * g for g in grad):
        break
      lr /= 2
    else:
      break
    u, loss, grad, lr = cand, new_loss, new_grad, min(lr * 2, 1e3)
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
  """Kendall τ_b rankingów planów według dwóch zestawów wag: 1 = ten sam porządek, −1 = odwrotny. Remisy obniżają
  wynik, więc wagi, które nie rozróżniają planów, nie dostają wysokiej zgodności."""
  ca, cb = [cost(v, a) for v in vectors], [cost(v, b) for v in vectors]
  concordant = discordant = ties_a = ties_b = 0
  for i in range(len(vectors)):
    for j in range(i + 1, len(vectors)):
      da, db = ca[i] - ca[j], cb[i] - cb[j]
      if da == 0 and db == 0:
        continue
      if da == 0:
        ties_a += 1
      elif db == 0:
        ties_b += 1
      elif da * db > 0:
        concordant += 1
      else:
        discordant += 1
  n = concordant + discordant
  denom = math.sqrt((n + ties_a) * (n + ties_b))
  return (concordant - discordant) / denom if denom else float("nan")
