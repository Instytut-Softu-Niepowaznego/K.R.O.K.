# Uczenie wag reguł miękkich z ocen planisty (#38)

Planista porównuje dwa plany i wskazuje lepszy. Z takich ocen system uczy wag `weight` reguł miękkich w konfiguracji, bez zmian w kodzie. Funkcja celu z [kryteriów](../etap1/kryteria.md) zostaje ta sama: koszt planu = `sum(weight * value)`, mniejszy = lepszy. Zmieniają się tylko liczby w `config.json`, więc solver (#17) i walidator (#36) od razu oceniają plany nowymi wagami.

```bash
uv run krok-pool --preset mini                                        # pula planów z #37
uv run krok-learn simulate --pool data/generated/pool-mini.json --profile malo-okienek --pairs 40   # tylko raport
uv run krok-learn simulate --pool data/generated/pool-mini.json --profile malo-okienek --apply      # zapis wag
uv run krok-learn prefer mini-007 mini-031 --pool data/generated/pool-mini.json                     # jedna ocena
uv run krok-learn --config data/generated/mini/config.json prefer …   # także do pliku config.json
```

`--db` (domyślnie `$KROK_DB` albo `data/krok.db`) wskazuje bazę, z której pochodzą wagi startowe i do której trafiają nowe. Pula musi mieć te same reguły miękkie i parametry co baza: metryki zależą od parametrów (`toleranceMinutes`, `after`…), a nie od wag. Inaczej `krok-learn` kończy się kodem 2 z prośbą o nową pulę.

```python
from krok.learning import Preference, fit, scales, ONLINE_L2
spread = scales([p.metrics for p in pool.plans])
weights = fit(prefs, weights, spread)                    # wiele ocen naraz
weights = fit([new_pref], weights, spread, l2=ONLINE_L2)  # adaptacja po jednej nowej ocenie
```

## Metoda

Model Bradley–Terry, czyli regresja logistyczna na różnicach wektorów metryk, w czystym Pythonie (bez `numpy`):

- P(A lepszy od B) = σ(koszt(B) − koszt(A)).
- **Normalizacja.** Metryki mają skale różniące się o trzy rzędy wielkości: minuty okienek do 5720, a długie okienka do 19. Każdą regułę dzielimy przez jej odchylenie standardowe w puli `s_j`. Model uczy współczynników θ_j przy cechach `v_j / s_j`, a waga w jednostkach surowych to `w_j = θ_j / s_j` (odskalowanie).
- **Logarytmy wag.** Uczymy `log θ_j`. Wagi zostają dodatnie bez sztucznego progu, bo reguła miękka nie może zacząć nagradzać złej cechy. Kara L2 liczy względną zmianę wagi, więc reguła z małą wagą nie spada do zera po jednej ocenie. Pierwsza wersja uczyła θ wprost i jedna ocena zbiła wagę `najdluzsze-okienko` z 60 do 0,07.
- **Wagi startowe jako rozkład a priori.** Kara `l2 · Σ(log θ − log θ_start)²` ciągnie wynik w stronę bieżących wag. Mało ocen zmienia wagi trochę, dużo ocen bardziej.
- **Skala.** Ocena „A lepszy od B” nie mówi nic o skali wag: wagi pomnożone przez stałą dają te same rankingi. Po uczeniu skalujemy więc wagi tak, żeby suma `w_j · s_j` była taka jak przed uczeniem. Dzięki temu waga reguły, której nie uczymy, zachowuje swój sens względem pozostałych.
- **Reguły bez zmienności** w puli zachowują wagę z konfiguracji, bo dane nic o nich nie mówią. W puli z #37 dotyczy to `stabilnosc-planu`, która bez planu bazowego jest zawsze 0. Kod nie wymienia tej reguły z nazwy, tylko sprawdza rozrzut.
- **Optymalizacja:** spadek gradientu z cofaniem kroku, zbieżny bez strojenia długości kroku. 80 ocen uczy się w ułamku sekundy.

## Adaptacja przyrostowa

`krok-learn prefer A B` traktuje bieżące wagi jako podsumowanie wszystkich wcześniejszych ocen. Robi `fit` z samą nową oceną i silniejszą karą `ONLINE_L2 = 1.0`, a potem zapisuje wynik. Każda ocena przesuwa wagi o krok, a kilka ocen tej samej pary odwraca kolejność planów (test). `BATCH_L2 = 0.01` jest dla wielu ocen naraz (`simulate`). Obie wartości wybrano pomiarem na puli `mini` (3 profile, 300 par testowych): przy 40 ocenach `BATCH_L2` z 0,1, 0,03, 0,01 i 0,003 daje najlepszą trafność przy 0,01–0,003. Przy adaptacji po jednej ocenie `ONLINE_L2` z 0,1, 0,3, 1,0 i 3,0 daje najlepszy kompromis przy 1,0: trafność 0,88–0,97 po 40 ocenach.

## Gdzie co jest

- **Wagi:** dokument `config` w bazie. Opcjonalnie `--config plik` zapisuje je też do `config.json`, np. danych źródłowych, żeby przetrwały ponowny `krok-db import`. Plik zmienia się na miejscu, a reszta konfiguracji zostaje bez zmian. Wagi są zaokrąglane do 4 cyfr znaczących.
- **Historia ocen:** `feedback.jsonl` obok bazy, a nie w bazie, bo `write_dataset` przy imporcie czyści całą bazę. Każda linia ma czas, źródło (`cli` albo `sim:<profil>`), ścieżkę puli i pełne wektory metryk obu planów, więc nie zależy od pliku puli.
- **Profile symulowanych planistów:** `src/krok/learning/profiles.toml`. To ukryte wagi w jednostkach surowych i szum `noise`: omylny planista wybiera tańszy plan z prawdopodobieństwem σ(Δkoszt / (noise × rozrzut kosztów)). Profile to dane eksperymentów (#39), a nie zasady układania.

## Wyniki (pula `mini`, seed 42, `krok-learn simulate --seed 1`)

Trafność = część z 300 par testowych (rozłącznych z uczącymi), w których wagi wskazują ten sam plan co planista z szumem 0,05. Kendall tau = zgodność rankingu wszystkich 80 planów z rankingiem według ukrytych wag profilu.

| Profil | Ocen | Trafność przed → po | Kendall tau przed → po |
|---|---|---|---|
| `malo-okienek` | 10 | 0,890 → 0,967 | 0,864 → 0,959 |
| | 40 | 0,890 → 0,953 | 0,864 → 0,947 |
| `budynki-i-wieczory` | 10 | 0,697 → 0,743 | 0,393 → 0,561 |
| | 40 | 0,697 → 0,910 | 0,393 → 0,811 |
| `zrownowazony` | 10 | 0,783 → 0,870 | 0,512 → 0,714 |
| | 40 | 0,783 → 0,930 | 0,512 → 0,852 |

Im dalej profil od wag domyślnych, tym więcej ocen potrzeba. Profil `malo-okienek` jest bliski konfiguracji, a `budynki-i-wieczory` daleki od niej. To jedno ziarno, więc wyniki dla kolejnych liczb ocen nie rosną równo. Krzywe uczenia uśrednione po ziarnach, podział train/test i porównanie planów wybranych przed i po uczeniu to #39.

## Testy

`tests/test_learning.py` działa na bazie `mini` i puli 60 planów z losowymi wektorami w zakresach puli z #37:

- Po 40 ocenach symulowanego planisty zgodność rankingu z jego ukrytymi wagami rośnie z poniżej 0,5 do powyżej 0,8. Wagi trafiają do bazy i `config.json`, wszystkie są dodatnie, `stabilnosc-planu` się nie zmienia, a historia ma 40 ocen.
- Powtarzana ocena `prefer` dla pary, którą wagi domyślne układają odwrotnie, przesuwa wagi krokami (więcej niż jedna ocena), aż wskazany plan stanie się tańszy. Każda ocena trafia do historii.
