# Demo Sprintu 2: wiedza i uczenie (#40)

Scenariusz: baza wiedzy → walidacja planu → doradca odpowiada na pytania o stan, zdarzenia i reguły → uczenie wag z ocen → nowe wagi w `config.json` i porównanie planu wybranego przed i po adaptacji. Całość trwa ok. 2 minuty (najdłużej pula, ok. 30 s). Wszystkie wyniki są deterministyczne (seed 42 dla danych i puli, seed 1 dla symulowanego planisty), więc liczby poniżej powtarzają się co do cyfry.

Polecenia z katalogu repozytorium (PowerShell lub bash). Bez `uv` w PATH zamiast `uv run X` można użyć `.venv\Scripts\python -m …` z `PYTHONPATH=src`.

## 1. Dane i baza wiedzy

```bash
uv run krok-gen --preset mini                                   # dane → data/generated/mini
uv run krok-events generate --data data/generated/mini          # strumień zdarzeń → events.jsonl
uv run krok-db import data/generated/mini                       # baza data/krok.db, reguły i wagi z config.json
uv run krok-db events data/generated/mini/events.jsonl          # Zdarzenia: {'applied': 75, 'rejected': 4}
copy data\generated\mini\config.json data\generated\config-przed.json   # bash: cp; wagi sprzed uczenia do kroku 5
```

## 2. Walidacja planu regułami z konfiguracji (Etap 3, #36)

```bash
uv run krok-pool --preset mini                                  # 80 poprawnych planów → data/generated/pool-mini.json
uv run python scripts/demo_sprint2.py walidacja --data data/generated/mini --pool data/generated/pool-mini.json
```

Oczekiwany wynik: `mini-001` jest poprawny (0 naruszeń, 22 metryki reguł). Po przeniesieniu jednego spotkania na termin i salę innego walidator zgłasza 4 naruszenia: `kolizja-grup`, `kolizja-prowadzacych`, `kolizja-sal`, `dostepnosc-prowadzacego`.

## 3. Doradca: stan, zdarzenia, reguły (Etap 3, #13, #35)

Z lokalnym modelem (Ollama, `.env` jak w `.env.example`):

```bash
uv run krok-ask "Ile zdarzeń odrzucono i jakie zdarzenia zastosowano?"
uv run krok-ask "Co oznacza reguła okienka-studentow i jaką ma wagę?"
uv run krok-ask "Czy dane kierunku są wykonalne? Czego brakuje?"
```

Bez modelu LLM to samo narzędzie, z którego korzysta agent, można wywołać wprost:

```bash
uv run python scripts/demo_sprint2.py reguly okienka-studentow
```

Oczekiwany wynik: `"ifThen": "JEŚLI przerwa między kolejnymi zajęciami planu studenta jest dłuższa niż 20 min TO kara 1 × minuty przerwy"`.

## 4. Uczenie wag z ocen planisty (Etap 4, #38)

```bash
uv run krok-learn --config data/generated/mini/config.json simulate --pool data/generated/pool-mini.json --profile zrownowazony --pairs 40 --seed 1 --apply
```

Oczekiwany wynik: trafność par testowych `0.783 -> 0.947`, Kendall τ `0.512 -> 0.879`. Wagi np. `budynek-macierzysty 5 -> 20.15`, `rownomierny-rozklad 10 -> 44.97`. Nowe wagi trafiają do bazy i do `config.json`, historia 40 ocen do `data/krok.feedback.jsonl`.

Jedna ocena planisty (adaptacja przyrostowa):

```bash
uv run krok-learn prefer mini-055 mini-061 --pool data/generated/pool-mini.json
```

## 5. Plan wybrany przed i po adaptacji

```bash
uv run python scripts/demo_sprint2.py wybor --pool data/generated/pool-mini.json --before data/generated/config-przed.json
uv run python scripts/demo_sprint2.py reguly budynek-macierzysty     # agent widzi już nową wagę
```

Oczekiwany wynik (przed krokiem `prefer`): przed uczeniem wybrany jest `mini-061` (0 min okienek, 2 przejścia, 9 jednostek poza budynkiem macierzystym, rozkład 18), po uczeniu `mini-055` (80 min okienek, 6 przejść, 6 jednostek, rozkład 16). To dokładnie plan najlepszy dla profilu `zrownowazony` ([ewaluacja](../etap4/uczenie-i-adaptacja.md#plan-wybrany-przed-i-po-uczeniu-40-ocen)).

## 6. Ewaluacja (opcjonalnie, ok. 15 s)

```bash
uv run krok-eval --pool data/generated/pool-mini.json --seeds 20 --out wyniki.md
```

Daje tabele krzywych uczenia z [uczenia i adaptacji](../etap4/uczenie-i-adaptacja.md).

## Powrót do stanu wyjściowego

`uv run krok-gen --preset mini` nadpisuje `config.json` wagami domyślnymi, a `krok-db import` wczytuje je do bazy. Historię ocen usuwa się ręcznie (`data/krok.feedback.jsonl`).
