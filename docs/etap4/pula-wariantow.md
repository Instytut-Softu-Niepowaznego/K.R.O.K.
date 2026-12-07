# Pula wariantów planów (#37)

Pula to kilkadziesiąt poprawnych, wyraźnie różnych planów dla presetu `mini` z wektorami metryk miękkich. Na niej uczenie wag (#38) i jego ocena (#39) pracują bez czekania na solver CP-SAT (#17). W Sprincie 3 to samo uczenie dostanie plany z solvera. Pula nie zastępuje solvera: plany są poprawne, ale nie optymalne.

```bash
uv run krok-pool --preset mini                     # 80 planów, seed 42 → data/generated/pool-mini.json
uv run krok-pool --preset mini --seed 7 --count 50 --out pula.json
uv run krok-pool --data data/generated/mini        # dane z katalogu (np. z krok-gen)
```

```python
from pathlib import Path
from krok.pool import generate_pool, PlanPool
pool = generate_pool(dataset, count=80, seed=42, preset="mini")
pool = PlanPool.model_validate_json(Path("data/generated/pool-mini.json").read_text())
vectors = [p.metrics for p in pool.plans]          # SoftMetrics: {"okienka-studentow": 1840.0, ...}
plan = pool.plan(pool.plans[0])                    # pełny Plan, np. do validate() albo pokazania planiście
```

Ten sam zbiór danych i ten sam `--seed` dają identyczny plik, niezależnie od `PYTHONHASHSEED` (`tests/test_determinism.py`).

## Format pliku

```json
{
  "preset": "mini",
  "seed": 42,
  "attempts": 81,
  "rulesSnapshot": { "timeGrid": {}, "rules": [], "walkingSpeedKmh": 5, "routeFactor": 1.3 },
  "plans": [
    {
      "planId": "mini-001",
      "strategy": "zwarty-rano",
      "weights": { "early": 1.663, "late": 3.734, "gap": 1.992, "long": 1.712, "load": -0.682, "away": 1.618, "moves": 1.343 },
      "metrics": { "okienka-studentow": 165.0, "najdluzsze-okienko": 0.0, "przejscia-miedzy-budynkami": 6.0,
                   "budynek-macierzysty": 6.0, "rownomierny-rozklad": 26.0, "pozne-zajecia": 0.0, "stabilnosc-planu": 0.0 },
      "assignments": [ { "id": "ASD-L-WJ-INF-inz-s3-L2#1", "classId": "…", "groupId": "…", "lecturerId": "P-0002",
                         "roomId": "P1-010", "day": "Cz", "start": "07:30", "units": 2, "parity": "every" } ]
    }
  ]
}
```

- `metrics` to `SoftMetrics` z walidatora (#36): klucz to `rule.id`, a wartość jest w jednostkach surowych reguły (minuty, okienka, przejścia, jednostki). Wektor zawiera wszystkie włączone reguły miękkie, także `stabilnosc-planu`. Ta reguła jest zawsze 0, bo pula nie ma planu bazowego, więc #38 jej nie uczy.
- `rulesSnapshot` jest wspólny dla wszystkich planów. Metryki zależą od parametrów reguł (`toleranceMinutes`, `maxGapMinutes`, `after`), ale nie od wag. Zmiana wag przez #38 nie unieważnia puli, a zmiana parametrów wymaga nowej puli.
- `weights` i `strategy` mówią, z jakiej strategii i wag powstał plan. Szum rozbijający remisy nie jest zapisany, więc same wagi nie odtwarzają przydziałów. Całą pulę odtwarza `seed`. Uczenie tych pól nie używa.

## Jak powstaje plan

Algorytm zachłanny (`src/krok/pool/greedy.py`) umieszcza zajęcia po kolei, zaczynając od tych z najmniejszym wyborem prowadzących. Każde spotkanie trafia w najtańsze wolne miejsce: dzień, godzinę startu (`allowedStartTimes` albo co `startStepMinutes` od początku dnia, jak w regule `godziny-dnia`), budynek i najmniejszą pasującą salę. Koszt miejsca to suma cech pomnożonych przez wagi plus mały losowy szum:

| Cecha | Co mierzy |
|---|---|
| `early` | godziny od początku dnia |
| `late` | godziny po `after` z reguły `pozne-zajecia`, tylko w trybach studiów z jej `studyModes` |
| `gap` | odległość w godzinach od najbliższych zajęć tej grupy-liścia tego dnia; okienko do `toleranceMinutes` z `okienka-studentow` liczy się jak 0 |
| `long` | czy powstaje okienko ≥ `maxGapMinutes` z reguły `najdluzsze-okienko` |
| `load` | jednostki, które grupa już ma tego dnia |
| `away` | sala poza budynkiem macierzystym prowadzącego |
| `moves` | zmiany budynku względem sąsiednich zajęć studentów i prowadzącego |

Strategia to zakresy wag, z których losujemy wagi każdego planu (`STRATEGIES` w `src/krok/pool/pool.py`). Strategie idą po kolei: `zwarty-rano`, `krotkie-okienka`, `dlugie-okienka`, `wieczor`, `budynki`, `losowa`. Cechy, których strategia nie ustala, dostają losową wagę z [−1, 1], więc każdy plan różni się we wszystkich metrykach. Cechy i strategie to parametry generatora danych uczących, a nie zasady układania: nie trafiają do `config.json` ani do planu. Parametry reguł (`after`, `studyModes`, `toleranceMinutes`, `maxGapMinutes`, `maxUnits`) generator czyta z konfiguracji, a reguły wyłączone pomija, tak jak walidator. Dwie strategie okienek istnieją po to, żeby suma okienek i liczba długich okienek nie szły zawsze razem. Przy jednej strategii korelacja tych metryk wynosiła 0,95 i uczenie nie mogło rozdzielić ich wag. Teraz wynosi około 0,72.

Plan jest poprawny z konstrukcji. Generator sprawdza warunki reguł twardych ostrzej niż walidator, w tym kompetencję i pulę także przy przydziale na sztywno (percepcja przyjmuje taki przydział bez tego sprawdzenia): przerwę i czas przejścia między każdą parą spotkań dnia, a nie tylko między kolejnymi, a spotkania A/B traktuje jak cotygodniowe. Mimo to każdy plan przechodzi przez `validate()`. Plan z naruszeniem reguły twardej kończy generowanie błędem `GeneratorBug`, bo oznacza, że generator i walidator rozumieją regułę inaczej. Do puli trafia plan z wektorem metryk innym niż wektory planów już przyjętych.

Zasady, których walidator nie umie ocenić (np. powtórzona reguła), kończą się `ConfigError` przed pierwszą próbą, a w `krok-pool` komunikatem i kodem 2. Gdy któregoś spotkania nie da się umieścić, próba przepada. Jeśli przez 5 pełnych rund strategii (30 prób) nie przybywa żaden plan, generowanie kończy się od razu `PoolError` z zajęciami, które najczęściej się nie mieściły, i liczbą planów z powtórzonym wektorem metryk (np. gdy wszystkie reguły miękkie są wyłączone). `krok-pool` kończy się wtedy kodem 1.

## Ograniczenia na `mini`

- Prowadzących się nie losuje. W `mini` 23 z 24 zajęć ma jednego dostępnego prowadzącego, a jedyną alternatywę blokuje limit godzin. Plany różnią się dniem, godziną i salą.
- Zajęcia po 18:00 są możliwe tylko u prowadzących dostępnych wieczorem, więc `pozne-zajecia` ma w puli wiele zer (około 1/3 planów).
- Generator jest tylko dla `mini`. Na `kierunek` nie buduje ani jednego planu: algorytm zachłanny bez cofania się zawsze utyka na części zajęć (np. laboratoriach SK z 5. semestru) i po około 25 s kończy się błędem. Plany większych presetów to zadanie solvera (#17).
- 80 planów dla `mini` powstaje w około 25 s.
- Przykładowy rozrzut dla `--count 80 --seed 42`:

| Reguła | min | max | zera |
|---|---|---|---|
| `okienka-studentow` | 0 | 5720 | 1 |
| `najdluzsze-okienko` | 0 | 19 | 33 |
| `przejscia-miedzy-budynkami` | 0 | 40 | 4 |
| `budynek-macierzysty` | 0 | 46 | 8 |
| `rownomierny-rozklad` | 7 | 38 | 0 |
| `pozne-zajecia` | 0 | 475 | 24 |

Skale są bardzo różne (minuty i liczby), więc #38 normalizuje cechy przed uczeniem i odskalowuje wagi do jednostek surowych.

## Test

`tests/test_pool.py` buduje pulę 20 planów i wczytuje ją z pliku. Sprawdza, że każdy plan jest poprawny według walidatora, że metryki w pliku zgadzają się z walidatorem, że wektory się nie powtarzają i że każda z 6 uczonych reguł miękkich ma w puli więcej niż jedną wartość.

`krok-pool` jest też w `tests/test_determinism.py` (ten sam seed daje ten sam plik) i `tests/test_cli_robustness.py` (zepsuty plik danych daje kod 2).
