# Solver CP-SAT (#17, #53, #56, #57)

Funkcja `solve_plan` z `krok.solver` układa i poprawia plan tygodnia w OR-Tools CP-SAT na zadany okres `[from_, to]` i limit czasu. Każdy wygenerowany plan jest weryfikowany niezależnym walidatorem (`krok.validation.validate`).

```python
from krok.solver import solve_plan

result = solve_plan(ds, od, do, time_limit_seconds=120)
repaired = solve_plan(ds_po_zmianie, od, do, 60, current_plan=result.plan, movable_assignment_ids=hit)
```

## Budowa (`src/krok/solver/`)

- `api.py` — punkt wejścia `solve_plan`, walidacja argumentów i konfiguracji (`_check_rules`), zarządzanie budżetem czasu, dwufazowe przeplanowanie oraz końcowa weryfikacja walidatorem.
- `domains.py` — dziedziny spotkań z `ds.config` i `EnvironmentState`: legalne dni trybu studiów, godziny startu z krokiem lub `allowedStartTimes`, wyjątki przerw (`breaks.overrides`), tygodnie A/B, dostępność i blokady zasobów (dla blokad trwających co najmniej `longChangeMinDays` dni w okresie `[from_, to]`), dopuszczalni prowadzący, budynki i sale.
- `stages.py` — czteroetapowy podział problemu CP-SAT (skalowany wspólnym dzielnikiem siatki `time_unit`):
  1. **Przydział prowadzących** (`assign_lecturers`) — kompetencje, pule, przydziały na sztywno, limity tygodniowe A/B, pakowanie okien dostępności oraz wyrównanie obciążenia (z pętlą zwrotną `find_infeasible_lecturers` i pełnym modelem łącznym `solve_joint_lecturer_time` w razie konfliktu).
  2. **Terminy spotkań** (`solve_times`) — kolizje grup (z hierarchią) i prowadzących, przerwy między zajęciami (z `breaks.overrides`), dzienny limit jednostek, globalna pojemność sal, a także reguły miękkie: `okienka-studentow`, `najdluzsze-okienko`, `rownomierny-rozklad`, `pozne-zajecia` i `stabilnosc-planu`.
  3. **Budynki** (`assign_buildings`) — `czas-przejscia`, lokalna pojemność sal w budynku z częściowymi blokadami oraz reguły miękkie: `przejscia-miedzy-budynkami`, `budynek-macierzysty` i `stabilnosc-planu` (z dokładaniem cięć czasu przejścia do etapu 2 przy konflikcie).
  4. **Konkretne sale** (`assign_rooms`) — szybki przydział zachłanny z preferencją dotychczasowej sali i dokładny fallback CP-SAT (`_assign_rooms_cpsat`), zgodny z sekwencyjną semantyką przerw walidatora również przy wyłączonej regule `kolizja-sal`.
- `diagnose.py` — wyjaśnianie braku planu:
  - przeszkody z percepcji (`krok.perception.analyze(ds, period=(from_, to))`) z minimalnym przypisaniem długich blokad;
  - dla sprzeczności kombinatorycznych wykrytych dopiero przez CP-SAT: rdzeń sprzeczności na założeniach (`sufficient_assumptions_for_infeasibility`) zawężający zbiór kolidujących zajęć, a następnie wyznaczenie minimalnego zbioru wykluczających się reguł twardych (MUS).

## Przeplanowanie po zmianie (#56)

Gdy podano `current_plan` i reguła `stabilnosc-planu` ma dodatnią wagę:
1. Faza pierwsza utrzymuje na sztywno wszystkie nieobjęte zmianą przydziały (`changedUnaffected = 0`).
2. Jeśli bez ich ruszenia plan nie istnieje, faza druga odblokowuje je z podpowiedziami warm-start i karą równą wadze `stabilnosc-planu` po prowadzących, terminach, budynkach i salach.

## Statusy wyniku i limity czasu (#57)

- `optimal` / `feasible` — poprawny plan spełniający wszystkie włączone reguły twarde (`plan` wypełniony, `reasons = []`).
- `infeasible` — udowodniony brak planu (przez percepcję albo nieograniczony model CP-SAT), `plan = None`, lista `reasons` z `ruleId`, `classIds` i opisem konfliktu (pusta tylko wtedy, gdy zabrakło czasu na wyizolowanie sprzecznych reguł).
- `unknown` — zabrakło czasu (lub limit 0) bez dowodu sprzeczności, `plan = None`, `reasons = []`.

## Zmierzone czasy

| Zestaw | Liczba zajęć | Wynik | Czas |
|---|---|---|---|
| `mini` | 24 | poprawny (0 naruszeń, wszystkie 6 bazowych reguł miękkich aktywne) | ~1 s |
| `kierunek` | 416 | poprawny (0 naruszeń, wszystkie 6 bazowych reguł miękkich aktywne) | ~21 s (limit 2 min) |
| `kierunek` + 4 tyg. choroby | 416 | poprawiony plan (0 zmian pobocznych gdy istnieje zastępca; faza miękka gdy wymagane przesunięcia) | ~0,4–6 s (limit 1 min) |
| `wydzial` | 655 | obecnie `unknown` w 5 min (etap 1 w ~0,5 s, etap 2 wymaga dalszego strojenia w #63) | — |
