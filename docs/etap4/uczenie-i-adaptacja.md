# Uczenie się i adaptacja (#39)

Etap 4 dodaje do K.R.O.K. uczenie z informacji zwrotnej planisty. Ten dokument opisuje cel, metodę, dane, ocenę i adaptację. Szczegóły implementacji modelu są w [opisie uczenia wag](uczenie-wag.md) (#38), a pula planów w [opisie puli wariantów](pula-wariantow.md) (#37).

## Cel uczenia

Jakość planu to suma `weight × wartość` po regułach miękkich z [kryteriów](../etap1/kryteria.md) (#3), np. minuty okienek, liczba przejść między budynkami, minuty zajęć po 18:00. Wagi startowe w `config.json` ustaliliśmy ręcznie, ale różni planiści cenią co innego: jeden woli plan bez okienek, inny plan bez przejść i późnych zajęć. Ręczne dobieranie liczb typu „ile minut okienek jest warte jedno przejście” jest trudne.

System uczy się więc **wektora wag 6 reguł miękkich** z ocen planisty. Planista nie podaje liczb, tylko porównuje dwa poprawne plany i wskazuje lepszy. Siódma reguła, `stabilnosc-planu`, przy pierwszym układaniu zawsze ma wartość 0 (brak planu bazowego), więc dane nic o niej nie mówią i zachowuje wagę z konfiguracji.

## Wybór metody

**Uczenie nadzorowane z preferencji par: model Bradley–Terry**, czyli regresja logistyczna na różnicach znormalizowanych wektorów metryk. Model zakłada P(A lepszy od B) = σ(koszt(B) − koszt(A)), gdzie koszt = `sum(weight × wartość)`.

| Alternatywa | Dlaczego nie |
|---|---|
| Regresja ocen punktowych (planista daje planowi np. 1–10) | ludzie oceniają niespójnie w skali bezwzględnej, porównanie dwóch planów jest łatwiejsze i pewniejsze |
| Uczenie ze wzmocnieniem | nie ma środowiska z nagrodą, każda ocena kosztuje czas planisty, a potrzeba tysięcy epizodów |
| Uczenie nienadzorowane (np. klasteryzacja planów) | nie mówi, który plan jest lepszy, a tego właśnie potrzebujemy |
| Sieć neuronowa / gotowy model | kilkadziesiąt ocen to za mało, a wynik nie byłby wagą w `config.json`, którą rozumie solver i człowiek |
| **Bradley–Terry (wybrane)** | uczy się dokładnie tych parametrów, których używa funkcja celu (wagi), wystarcza kilkadziesiąt ocen, wynik jest interpretowalny, obsługuje adaptację przyrostową, działa w czystym Pythonie bez nowych zależności |

Model nie zmienia struktury wiedzy z [Etapu 3](../etap3/reprezentacja-wiedzy.md): reguły, ich parametry i cele zostają, zmieniają się tylko liczby `weight`.

## Dane i konfiguracja

- **Dane uczące.** Pula 80 poprawnych, zróżnicowanych planów dla presetu `mini` (#37, `krok-pool --preset mini`, seed 42), każdy z wektorem metryk reguł miękkich policzonym przez walidator (#36). Pula zastępuje solver CP-SAT (#17, Sprint 3), więc uczenie nie czeka na Sprint 3.
- **Normalizacja.** Skale reguł różnią się o trzy rzędy wielkości (okienka do 5720 min, długie okienka do 19). Cechy dzielimy przez odchylenie standardowe reguły w puli, a po uczeniu wagi odskalowujemy do jednostek surowych.
- **Ograniczenia modelu.** Uczymy logarytmów wag, więc wagi zostają dodatnie. Kara L2 ciągnie wynik w stronę bieżących wag (wagi startowe jako rozkład a priori). Wagi po uczeniu skalujemy tak, żeby suma `waga × rozrzut` była taka jak przed uczeniem, bo z porównań par nie da się wyznaczyć skali.
- **Hiperparametry.** `L2 = 0,3` dla wielu ocen naraz i `ONLINE_L2 = 1,0` dla adaptacji po jednej ocenie, wybrane pomiarem na puli `mini` (#38).
- **Symulowani planiści.** Do eksperymentów zamiast ludzi oceniają profile z `src/krok/learning/profiles.toml`: ukryte wagi w jednostkach surowych, koszt `sum(weight × value)` jak w #3, planista omylny z szumem 0,05 (wybiera plan tańszy z prawdopodobieństwem σ(Δkoszt / (0,05 × rozrzut kosztów))).

| Profil | Priorytet planisty | Odległość od wag domyślnych |
|---|---|---|
| `malo-okienek` | mało okienek i brak długich okienek | mała (wagi domyślne już mocno karzą okienka) |
| `budynki-i-wieczory` | mało przejść między budynkami i brak późnych zajęć | duża |
| `zrownowazony` | wszystkie reguły mniej więcej tak samo ważne | średnia |

## Ocena

### Protokół

Dla każdego profilu i każdego z 20 ziaren:

1. Losujemy 300 par testowych i planista je ocenia.
2. Losujemy 40 par uczących **rozłącznych z testowymi** i planista je ocenia.
3. Uczymy wagi na pierwszych 5, 10, 20 i 40 ocenach (wszystkie naraz, `L2`), a osobno podajemy te same 40 ocen po jednej (adaptacja przyrostowa, `ONLINE_L2`).
4. Mierzymy wagi przed uczeniem (0 ocen) i po każdej liczbie ocen.

Metryki:

- **Trafność par** (pairwise accuracy): część par testowych, w których wagi wskazują ten sam plan co planista. Remis liczy się jako pół.
- **Kendall τ_b** i **Spearman ρ**: zgodność rankingu wszystkich 80 planów według wag z rankingiem według ukrytych wag profilu (1 = ten sam porządek).
- **Plan wybrany**: najtańszy plan puli według wag domyślnych i według wag po 40 ocenach, oceniony kosztem profilu (pozycja w puli, strata względem najlepszego planu) oraz część wspólna 10 najtańszych planów według wag i według profilu.

Wyniki są w pełni odtwarzalne:

```bash
uv run krok-pool --preset mini                                    # pula, seed 42
uv run krok-eval --pool data/generated/pool-mini.json --seeds 20 --out wyniki.md --json wyniki.json
```

`krok-eval` (`src/krok/learning/evaluate.py`) nie potrzebuje bazy: wagi startowe bierze z `rulesSnapshot` puli. Liczy wszystko w ok. 15 s. Dla tego samego ziarna para testowa i 40 ocen uczących są te same co w `krok-learn simulate --seed S --pairs 40`.

### Krzywa uczenia: wszystkie oceny naraz

Średnia ± odchylenie standardowe po 20 ziarnach.

| Profil | Ocen | Trafność par | Kendall τ_b | Spearman ρ |
|---|---|---|---|---|
| `malo-okienek` | 0 | 0,925 ± 0,013 | 0,864 ± 0,000 | 0,968 ± 0,000 |
| | 5 | 0,946 ± 0,023 | 0,909 ± 0,034 | 0,983 ± 0,011 |
| | 10 | 0,950 ± 0,021 | 0,920 ± 0,035 | 0,986 ± 0,011 |
| | 20 | 0,956 ± 0,024 | 0,938 ± 0,044 | 0,990 ± 0,018 |
| | 40 | **0,963 ± 0,013** | **0,961 ± 0,019** | **0,996 ± 0,003** |
| `budynki-i-wieczory` | 0 | 0,698 ± 0,019 | 0,393 ± 0,000 | 0,554 ± 0,000 |
| | 5 | 0,820 ± 0,062 | 0,640 ± 0,119 | 0,806 ± 0,112 |
| | 10 | 0,864 ± 0,065 | 0,731 ± 0,139 | 0,876 ± 0,118 |
| | 20 | 0,927 ± 0,032 | 0,878 ± 0,052 | 0,972 ± 0,022 |
| | 40 | **0,949 ± 0,022** | **0,920 ± 0,044** | **0,986 ± 0,014** |
| `zrownowazony` | 0 | 0,760 ± 0,021 | 0,512 ± 0,000 | 0,690 ± 0,000 |
| | 5 | 0,797 ± 0,046 | 0,588 ± 0,085 | 0,758 ± 0,082 |
| | 10 | 0,845 ± 0,061 | 0,679 ± 0,127 | 0,833 ± 0,103 |
| | 20 | 0,877 ± 0,060 | 0,753 ± 0,122 | 0,890 ± 0,097 |
| | 40 | **0,936 ± 0,021** | **0,876 ± 0,045** | **0,970 ± 0,019** |

Punktem odniesienia jest trafność samych ukrytych wag profilu na tych samych parach: 0,974 (`malo-okienek`), 0,976 (`budynki-i-wieczory`) i 0,978 (`zrownowazony`). Planista jest omylny, więc ukryte wagi też mylą się na części par. To nie jest twarda granica: inne wagi mogą przypadkiem trafić w zaszumione oceny lepiej. Po 40 ocenach system odrabia 78–90% różnicy między wagami domyślnymi a tym punktem odniesienia.

### Krzywa uczenia: adaptacja po jednej ocenie

Te same 40 ocen podawane po jednej, każda ocena poprawia bieżące wagi (tak działa `krok-learn prefer`).

| Profil | Ocen | Trafność par | Kendall τ_b | Spearman ρ |
|---|---|---|---|---|
| `malo-okienek` | 0 | 0,925 ± 0,013 | 0,864 ± 0,000 | 0,968 ± 0,000 |
| | 10 | 0,943 ± 0,021 | 0,909 ± 0,025 | 0,983 ± 0,008 |
| | 40 | 0,963 ± 0,013 | 0,962 ± 0,011 | 0,997 ± 0,002 |
| `budynki-i-wieczory` | 0 | 0,698 ± 0,019 | 0,393 ± 0,000 | 0,554 ± 0,000 |
| | 10 | 0,842 ± 0,070 | 0,681 ± 0,146 | 0,836 ± 0,132 |
| | 40 | 0,934 ± 0,029 | 0,877 ± 0,061 | 0,972 ± 0,027 |
| `zrownowazony` | 0 | 0,760 ± 0,021 | 0,512 ± 0,000 | 0,690 ± 0,000 |
| | 10 | 0,815 ± 0,044 | 0,629 ± 0,088 | 0,795 ± 0,076 |
| | 40 | 0,906 ± 0,032 | 0,801 ± 0,066 | 0,930 ± 0,041 |

Pełne wartości dla 5 i 20 ocen daje `krok-eval`. Adaptacja przyrostowa jest trochę wolniejsza od uczenia na wszystkich ocenach naraz, bo silniejsza kara `ONLINE_L2` celowo ogranicza zmianę wag po jednej ocenie (jedna przypadkowa ocena nie może przewrócić konfiguracji). Średnie po ziarnach rosną z każdą porcją ocen. Dla pojedynczego ziarna tak być nie musi: przy omylnym planiście kolejna porcja ocen może chwilowo pogorszyć wynik.

### Plan wybrany przed i po uczeniu (40 ocen)

| Profil | Pozycja planu: wagi domyślne | Pozycja planu: po uczeniu | Strata: domyślne | Strata: po uczeniu | Wspólne top 10: domyślne | Wspólne top 10: po uczeniu |
|---|---|---|---|---|---|---|
| `malo-okienek` | 1 | 1,0 ± 0,0 | 0 | 0,000 | 1,0 | 0,95 ± 0,05 |
| `budynki-i-wieczory` | 1 | 1,1 ± 0,7 | 0 | 0,001 ± 0,004 | 0,8 | 0,94 ± 0,06 |
| `zrownowazony` | 3 | 1,6 ± 0,9 | 0,008 | 0,003 ± 0,004 | 0,7 | 0,96 ± 0,05 |

Pozycja 1 to plan najlepszy dla planisty, a strata 0 to plan najlepszy, 1 najgorszy w puli. W puli `mini` jest plan (`mini-061`) dobry według prawie każdych wag: 0 min okienek, 0 min po 18:00, 2 przejścia. Dlatego już wagi domyślne wybierają plan najlepszy dla dwóch profili, a różnicę widać dopiero na kilku najlepszych planach: po uczeniu 94–96% z 10 najtańszych planów to plany najlepsze dla planisty, wobec 70–80% przy wagach domyślnych dla profili dalekich od konfiguracji. Dla `malo-okienek` wagi domyślne już trafiały w top 10, a uczenie na omylnych ocenach daje 0,95.

Metryki z #3 planu wybranego dla profilu `zrownowazony` (ziarno 1):

| Reguła | Wagi domyślne: `mini-061` | Po uczeniu: `mini-055` | Najlepszy dla profilu: `mini-055` |
|---|---|---|---|
| `okienka-studentow` (min) | 0 | 80 | 80 |
| `najdluzsze-okienko` | 0 | 0 | 0 |
| `przejscia-miedzy-budynkami` | 2 | 6 | 6 |
| `budynek-macierzysty` (jedn.) | 9 | 6 | 6 |
| `rownomierny-rozklad` (jedn.) | 18 | 16 | 16 |
| `pozne-zajecia` (min) | 0 | 0 | 0 |
| koszt według profilu | 760 | 736 | 736 |

Po uczeniu system akceptuje trochę okienek i przejść w zamian za równiejszy rozkład zajęć i więcej zajęć prowadzących w ich budynkach, czyli dokładnie kompromis, którego chciał ten planista.

### Wagi po uczeniu (40 ocen, średnia po 20 ziarnach)

W nawiasie ukryte wagi profilu w skali wag systemu (ta sama suma `waga × rozrzut` co wagi domyślne).

| Reguła | Domyślne | `malo-okienek` | `budynki-i-wieczory` | `zrownowazony` |
|---|---|---|---|---|
| `okienka-studentow` | 1 | 1,42 (1,43) | 0,249 (0,225) | 0,38 (0,263) |
| `najdluzsze-okienko` | 60 | 49,2 (71,7) | 20,9 (7,51) | 37,2 (52,7) |
| `przejscia-miedzy-budynkami` | 15 | 6,03 (2,39) | 44,2 (45,1) | 25 (26,3) |
| `budynek-macierzysty` | 5 | 2,19 (0,956) | 8,11 (11,3) | 27,5 (26,3) |
| `rownomierny-rozklad` | 10 | 4,58 (2,39) | 6,96 (3,76) | 31,4 (39,5) |
| `pozne-zajecia` | 2 | 0,632 (0,478) | 5,75 (6,01) | 2,62 (2,63) |
| `stabilnosc-planu` | 30 | 30 | 30 | 30 |

Wagi przesuwają się w stronę ukrytych wag każdego profilu: `budynki-i-wieczory` dostaje 3× większą wagę przejść i prawie 3× większą wagę późnych zajęć, a `zrownowazony` ponad 5× większą wagę budynku macierzystego. Nie każda waga zbliża się do ukrytej: dla `malo-okienek` waga `najdluzsze-okienko` spada z 60 do 49,2, choć ukryta wynosi 71,7. Ta reguła jest słabo widoczna w puli (0 w 33 z 80 planów) i koreluje z `okienka-studentow`, więc model przenosi część kary na okienka (1,42 przy ukrytej 1,43). Dlatego porównujemy rankingi planów, a nie pojedyncze wagi. Ranking planów, a więc decyzje systemu, jest jednak już prawie zgodny z profilem (ρ ≥ 0,97).

### Wnioski

- Uczenie działa: dla wszystkich trzech profili średnie trafność, τ i ρ rosną z każdą porcją ocen, a po 40 ocenach trafność jest 0,94–0,96 przy 0,97–0,98 dla ukrytych wag profilu.
- Im dalej preferencje planisty od wag domyślnych, tym większy zysk: dla `budynki-i-wieczory` τ rośnie z 0,39 do 0,92, dla `malo-okienek` z 0,86 do 0,96.
- Już 10–20 porównań daje większość poprawy. Kilkanaście kliknięć planisty wystarcza, żeby system zaczął wybierać plany zgodne z jego preferencjami.
- Ograniczenia: wyniki pochodzą od symulowanych planistów o liniowej funkcji kosztu (takiej samej postaci jak model), więc prawdziwy planista może dawać gorsze dopasowanie. Pula `mini` ma tylko 80 planów i plan dominujący większość innych, więc porównanie najlepszego planu jest mało czułe. Testy z ludźmi i plany z solvera to Sprint 3.

## Adaptacja

Jak system wykorzystuje nowe dane i informację zwrotną:

1. Planista porównuje dwa warianty: `krok-learn prefer <lepszy> <gorszy> --pool …` (w Sprincie 3 wybór w interfejsie, #19).
2. Ocena trafia do historii `<baza>.feedback.jsonl` z pełnymi wektorami metryk obu planów.
3. Model robi jeden krok uczenia od bieżących wag (`ONLINE_L2`), więc każda ocena przesuwa wagi o krok, bez przeuczenia na pojedynczej ocenie.
4. Nowe wagi trafiają do dokumentu `config` w bazie, a z `--config` także do `config.json`. Bez `--config` ponowny `krok-db import` przywraca wagi z pliku. Nie zmienia się żaden kod.
5. Nowe plany zapisują nowe wagi w `rulesSnapshot`. Plany ułożone wcześniej zachowują wagi, z którymi powstały.

Krzywe uczenia z adaptacją przyrostową pokazują, że ta pętla zbliża wagi do preferencji planisty. `krok-learn simulate --apply` nie przelicza historii planisty: uczy się na nowych ocenach symulowanych i zapisuje je razem z wagami, więc służy tylko do eksperymentów. Przeliczenie wag z zapisanej historii ocen da się na razie zrobić tylko z Pythona (`fit(read_feedback(feedback_path(baza)), wagi_startowe, scales(...))`). Polecenia CLI do tego jeszcze nie ma.

## Wykorzystanie wag przez system

| Komponent | Wykorzystanie |
|---|---|
| Walidator (#36) | liczy wartości reguł miękkich (wektor metryk), z którego powstaje koszt `sum(weight × wartość)`. Sam walidator wag nie używa, a plan zapisuje wagi, z którymi powstał, w `rulesSnapshot` |
| Solver CP-SAT (#17, Sprint 3, jeszcze go nie ma) | funkcja celu będzie `sum(weight × wartość)` reguł miękkich z tej samej konfiguracji, więc wyuczone wagi zmienią, który plan solver uzna za optymalny |
| Interfejs i decyzje (#18, #19, Sprint 3) | planista wybiera lepszy z dwóch wariantów, co jest kolejną oceną dla uczenia. Model decyzyjny może rozstrzygać między poprawnymi wariantami według wyuczonych wag |
| Agent LLM (#13) | narzędzie `get_rules` pokazuje aktualne wagi, więc agent wyjaśnia planiście, co system teraz ceni bardziej |
| Uczenie przy przeplanowaniu | po zdarzeniu z otoczenia pula wariantów zmienia się, a historia ocen zostaje, więc wagi można przeliczyć na nowych planach |

Schemat w [architekturze](../architektura.html) ma moduł uczenia wag w zasadach i pętlę: plan → ocena planisty → nowe wagi → nowy plan.
