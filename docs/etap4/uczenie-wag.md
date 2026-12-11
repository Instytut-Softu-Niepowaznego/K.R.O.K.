# Uczenie wag reguł miękkich z ocen planisty (#38)

Planista porównuje dwa plany i wskazuje lepszy. Z takich ocen system uczy wag `weight` reguł miękkich w konfiguracji, bez zmian w kodzie. Funkcja celu z [kryteriów](../etap1/kryteria.md) zostaje ta sama: koszt planu = `sum(weight * value)`, mniejszy = lepszy. Zmieniają się tylko liczby w `config.json`, więc solver (#17) i walidator (#36) od razu oceniają plany nowymi wagami.

```bash
uv run krok-gen --preset mini                                         # dane → data/generated/mini
uv run krok-db import data/generated/mini                             # baza data/krok.db z wagami startowymi
uv run krok-pool --data data/generated/mini                           # pula planów z #37 → data/generated/pool-mini.json
uv run krok-learn simulate --pool data/generated/pool-mini.json --profile malo-okienek --pairs 40   # tylko raport
uv run krok-learn simulate --pool data/generated/pool-mini.json --profile malo-okienek --apply      # zapis wag
uv run krok-learn prefer mini-007 mini-031 --pool data/generated/pool-mini.json                     # jedna ocena
uv run krok-learn --config data/generated/mini/config.json prefer …   # także do pliku config.json
```

`--db` (domyślnie `$KROK_DB` albo `data/krok.db`) wskazuje bazę, z której pochodzą wagi startowe i do której trafiają nowe. Pula musi mieć te same zasady co baza, poza wagami i wartościami docelowymi: siatkę czasu, przerwy, reguły i ich parametry, prędkość marszu. Od nich zależą metryki planów. Inaczej `krok-learn` kończy się kodem 2 z prośbą o nową pulę.

```python
from krok.learning import ONLINE_L2, Preference, fit, scales
spread = scales([p.metrics for p in pool.plans])
weights = fit(prefs, weights, spread)                    # wiele ocen naraz
weights = fit([new_pref], weights, spread, l2=ONLINE_L2)  # adaptacja po jednej nowej ocenie
```

## Metoda

Model Bradley–Terry, czyli regresja logistyczna na różnicach wektorów metryk, w czystym Pythonie (bez `numpy`):

- P(A lepszy od B) = σ(koszt(B) − koszt(A)).
- **Normalizacja.** Metryki mają skale różniące się o trzy rzędy wielkości: minuty okienek do 5720, a długie okienka do 19. Każdą regułę dzielimy przez jej odchylenie standardowe w puli `s_j`. Model uczy współczynników θ_j przy cechach `v_j / s_j`, a waga w jednostkach surowych to `w_j = θ_j / s_j` (odskalowanie).
- **Logarytmy wag.** Uczymy `log θ_j`. Wagi zostają dodatnie bez sztucznego progu, bo reguła miękka nie może zacząć nagradzać złej cechy. Kara L2 liczy względną zmianę wagi, więc reguła z małą wagą nie spada do zera po jednej ocenie. Pierwsza wersja uczyła θ wprost i jedna ocena zbiła wagę `najdluzsze-okienko` z 60 do 0,07.
- **Wagi startowe jako rozkład a priori.** Kara `l2 · Σ(log θ − log θ_start)²` ciągnie wynik w stronę bieżących wag. Strata to suma po ocenach, a kara jest stała, więc mało ocen zmienia wagi trochę, a dużo ocen bardziej. W pierwszej wersji strata była średnią, przez co 100 kopii tej samej oceny zmieniało wagi tak samo jak jedna.
- **Skala.** Ocena „A lepszy od B” nie mówi nic o skali wag: wagi pomnożone przez stałą dają te same rankingi. Po uczeniu skalujemy więc wagi tak, żeby suma `w_j · s_j` była taka jak przed uczeniem. Dzięki temu waga reguły, której nie uczymy, zachowuje swój sens względem pozostałych.
- **Reguły bez zmienności** w puli zachowują wagę z konfiguracji, bo dane nic o nich nie mówią. W puli z #37 dotyczy to `stabilnosc-planu`, która bez planu bazowego jest zawsze 0. Kod nie wymienia tej reguły z nazwy, tylko sprawdza rozrzut.
- **Waga 0** w konfiguracji oznacza regułę wyłączoną przez planistę. Uczenie jej nie włącza i zostawia 0.
- **Optymalizacja:** spadek gradientu z cofaniem kroku, zbieżny bez strojenia długości kroku. Krok, który nie zmniejsza straty albo wychodzi poza |log θ| ≤ 50, jest odrzucany, więc skrajne pary nie przepełniają `exp`. 80 ocen uczy się w ułamku sekundy.

## Adaptacja przyrostowa

`krok-learn prefer A B` traktuje bieżące wagi jako podsumowanie wcześniejszych ocen. Robi `fit` z samą nową oceną i silniejszą karą `ONLINE_L2 = 1.0`, a potem zapisuje wynik. Każda ocena przesuwa wagi o krok: nawet dla pary skrajnie źle ułożonej przez bieżące wagi jedna ocena zmienia każdą wagę najwyżej kilkukrotnie. Kilka ocen tej samej pary odwraca kolejność planów (test). Dla wielu ocen naraz (`simulate`) jest `L2 = 0.3`.

Obie wartości wybrano pomiarem na puli `mini` (3 profile, 300 par testowych, planista z szumem 0,05):

- `L2` z 3,0, 1,0 i 0,3 przy 40 ocenach naraz: najlepsza trafność przy 0,3 (0,94–0,97). Przy 1,0 prior był za silny (0,88–0,94).
- `ONLINE_L2` z 0,1, 0,3, 1,0 i 3,0 przy 40 ocenach podawanych po jednej: najlepszy kompromis przy 1,0, z trafnością 0,88–0,97. Przy 0,1–0,3 jedna ocena mnożyła wagę nawet 7-krotnie, a trafność na profilu `zrownowazony` spadała do 0,81–0,85.

Ograniczenia:

- `prefer` nie czyta historii: bieżące wagi muszą być aktualne. Po ponownym `krok-db import` bez wcześniejszego `--config` nauczone wagi wracają do tych z danych źródłowych. Historia zostaje i można ją przeliczyć (`fit(read_feedback(...), wagi_startowe, spread)`), ale polecenia do tego jeszcze nie ma.
- Dwa równoległe `prefer` na tej samej bazie liczą od tych samych wag, więc drugi zapis nadpisuje pierwszy (obie oceny są w historii). `krok-learn` jest narzędziem jednego planisty.
- `simulate --apply` uruchomione dwa razy uczy się od już nauczonych wag i dopisuje do historii drugi komplet ocen symulowanych.

## Gdzie co jest

- **Wagi:** dokument `config` w bazie. Opcjonalnie `--config plik` zapisuje je też do `config.json`, np. danych źródłowych, żeby przetrwały ponowny `krok-db import`. Plik musi mieć wszystkie uczone reguły jako włączone reguły miękkie. Zmienia się na miejscu przez plik tymczasowy, a reszta konfiguracji zostaje bez zmian. Zmienione wagi są zaokrąglane do 4 cyfr znaczących, a wagi reguł pominiętych w uczeniu zostają dokładnie takie jak były.
- **Historia ocen:** `<baza>.feedback.jsonl` obok bazy (dla `data/krok.db` to `data/krok.feedback.jsonl`), a nie w bazie, bo `write_dataset` przy imporcie czyści całą bazę. Każda baza ma własną historię. Każda linia ma czas, źródło (`cli` albo `sim:<profil>`), ścieżkę puli i pełne wektory metryk obu planów, więc nie zależy od pliku puli. Historia bez nowej linii na końcu (np. po ręcznej edycji) dostaje ją przed nowymi ocenami.
- **Kolejność zapisu:** najpierw sprawdzane jest wszystko, co może się nie udać: pula, `--config` i historia. Potem w jednej transakcji bazy zapisywane są `config.json` i historia, a baza zatwierdza się na końcu. Błąd na którymkolwiek etapie kończy się kodem 2: baza się wycofuje, a `config.json` i historia wracają do stanu sprzed zapisu.
- **Profile symulowanych planistów:** `src/krok/learning/profiles.toml`. To ukryte wagi w jednostkach surowych i szum `noise`: omylny planista wybiera tańszy plan z prawdopodobieństwem σ(Δkoszt / (noise × rozrzut kosztów)). Profile to dane eksperymentów (#39), a nie zasady układania.

## Wyniki (pula `mini`, seed 42, `krok-learn simulate --seed 1`)

Trafność = część z 300 par testowych (rozłącznych z uczącymi), w których wagi wskazują ten sam plan co planista z szumem 0,05. Kendall τ_b = zgodność rankingu wszystkich 80 planów z rankingiem według ukrytych wag profilu (remisy obniżają wynik).

| Profil | Ocen | Trafność przed → po | Kendall tau przed → po |
|---|---|---|---|
| `malo-okienek` | 10 | 0,890 → 0,933 | 0,864 → 0,913 |
| | 40 | 0,890 → 0,957 | 0,864 → 0,952 |
| `budynki-i-wieczory` | 10 | 0,697 → 0,877 | 0,393 → 0,766 |
| | 40 | 0,697 → 0,910 | 0,393 → 0,823 |
| `zrownowazony` | 10 | 0,783 → 0,853 | 0,512 → 0,699 |
| | 40 | 0,783 → 0,947 | 0,512 → 0,879 |

Im dalej profil od wag domyślnych, tym więcej ocen potrzeba. Profil `malo-okienek` jest bliski konfiguracji, a `budynki-i-wieczory` daleki od niej. To jedno ziarno, więc wyniki dla kolejnych liczb ocen nie rosną równo. Krzywe uczenia uśrednione po ziarnach, podział train/test i porównanie planów wybranych przed i po uczeniu są w [ewaluacji uczenia](uczenie-i-adaptacja.md) (#39, `krok-eval`).

## Testy

`tests/test_learning.py` działa na bazie `mini` i puli 60 planów z losowymi wektorami w zakresach puli z #37:

- **Uczenie na ocenach symulowanego planisty.** Po 40 ocenach zgodność rankingu z jego ukrytymi wagami rośnie z poniżej 0,5 do powyżej 0,8. Wagi trafiają do bazy i `config.json` i wszystkie są dodatnie. `stabilnosc-planu` się nie zmienia, suma waga × rozrzut zostaje ta sama, a historia ma 40 ocen.
- **Adaptacja po pojedynczych ocenach.** Powtarzana ocena `prefer` dla pary, którą wagi domyślne układają odwrotnie, przesuwa wagi krokami: każda zmienia się w jednym kroku najwyżej 4-krotnie. Kroki trwają, aż wskazany plan stanie się tańszy, a każda ocena trafia do historii.
- **Złe dane wejściowe.** Pula z inną siatką czasu niż baza i `config.json` bez uczonych reguł kończą się kodem 2 i nie zmieniają wag ani historii.
