# Sprawozdanie: Sprint 2, Etapy 3 i 4 (#40)

K.R.O.K. układa plan zajęć Wydziału Informatyki Politechniki Opolskiej (budynki P1–P6). Sprint 1 dał opis problemu, architekturę i kryteria (Etap 1) oraz percepcję: dane, bazę, zdarzenia i raport stanu (Etap 2). Sprint 2 (10.11–14.12) dodaje **wiedzę**, czyli co wolno i co jest lepsze (Etap 3), oraz **uczenie**, czyli dopasowanie wag kryteriów do preferencji planisty (Etap 4).

Sprawozdanie zbiera gotowe dokumenty. Szczegóły są w linkach, a tutaj tylko odpowiedzi na wymagania etapów i najważniejsze liczby. Odtwarzalne demo: [demo.md](demo.md). Slajdy z notatkami: artefakt „K.R.O.K. Sprint 2” (link w #40).

## Etap 3: reprezentacja wiedzy (#15)

| Wymaganie | Odpowiedź | Dokument |
|---|---|---|
| Jaką wiedzę ma system | 15 reguł twardych (poprawność planu), 7 reguł miękkich z wagami (jakość), 6 faktów domenowych: hierarchia grup, siatka czasu i przerwy, tygodnie A/B, wyjątki kalendarza, czasy przejść, funkcja celu | [reprezentacja wiedzy](../etap3/reprezentacja-wiedzy.md#wiedza-domenowa) |
| Model pojęciowy | encje z modelu domeny (Zajęcia → Przydział → Plan → Raport) i stany planu: niepoprawny → poprawny → lepszy/gorszy → bazowy | [model pojęciowy](../etap3/reprezentacja-wiedzy.md#model-poj%C4%99ciowy) |
| Sposób reprezentacji i uzasadnienie | deklaratywne reguły JEŚLI–TO: wartości (parametry, wagi, cele) w `config.json`, znaczenie w katalogu `src/krok/knowledge/`. Odrzucone: reguły w kodzie, ontologia OWL, sam tekst dla LLM | [sposób reprezentacji](../etap3/reprezentacja-wiedzy.md#spos%C3%B3b-reprezentacji) |
| Implementacja | `krok.knowledge` (`rules_knowledge`, `domain_facts`), walidator `krok.validation` z rejestrem funkcji po `id` reguły. Test pilnuje, że konfiguracja, katalog, walidator i model domeny mają te same reguły | [implementacja](../etap3/reprezentacja-wiedzy.md#implementacja), [walidator](../etap3/walidator.md) (#36) |
| Wykorzystanie wiedzy | walidator ocenia plan zasadami z `rulesSnapshot`, pula i uczenie korzystają z wektora metryk, doradca LLM odpowiada narzędziem `get_rules` | [wykorzystanie](../etap3/reprezentacja-wiedzy.md#wykorzystanie-wiedzy), [doradca](../etap3/doradca.md) (#13) |

Wyniki:

- Każda z 15 reguł twardych wykrywa wstrzyknięte naruszenie (`tests/test_validation.py`). Walidacja planu kierunku (416 przydziałów) trwa ok. 0,05 s przy limicie 1 s z kryteriów.
- Zmiana wagi albo parametru w bazie od razu zmienia opis reguły dla agenta, także w postaci JEŚLI–TO, bez zmian w kodzie.
- Doradca `krok-ask` ma 5 narzędzi (stan otoczenia, wykonalność, jakość danych, zdarzenia, reguły) i nie może zmienić planu. Każdy wynik narzędzia mieści się w 2500 znakach, bo lokalny model ma mały kontekst.

## Etap 4: uczenie się i adaptacja (#16)

| Wymaganie | Odpowiedź | Dokument |
|---|---|---|
| Cel uczenia | wektor wag 6 reguł miękkich, czyli funkcja celu `sum(weight × wartość)`, dopasowany do preferencji planisty | [cel](../etap4/uczenie-i-adaptacja.md#cel-uczenia) |
| Metoda i uzasadnienie | uczenie nadzorowane z porównań par, model Bradley–Terry (regresja logistyczna na różnicach metryk), logarytmy wag, prior L2 na bieżących wagach. Odrzucone: oceny punktowe, RL, klasteryzacja, sieć neuronowa | [metoda](../etap4/uczenie-i-adaptacja.md#wyb%C3%B3r-metody), [uczenie wag](../etap4/uczenie-wag.md) (#38) |
| Dane | pula 80 poprawnych, różnych planów dla presetu `mini` z wektorami metryk (zamiast solvera do Sprintu 3), symulowani planiści z 3 profilami i szumem | [pula](../etap4/pula-wariantow.md) (#37), [dane](../etap4/uczenie-i-adaptacja.md#dane-i-konfiguracja) |
| Ocena | 20 ziaren, 300 par testowych rozłącznych z uczącymi, trafność par, Kendall τ, Spearman ρ, plan wybrany przed i po | [ocena](../etap4/uczenie-i-adaptacja.md#ocena) (#39, `krok-eval`) |
| Adaptacja | `krok-learn prefer`: jedna ocena → jeden krok uczenia od bieżących wag → nowe wagi w bazie i `config.json` → nowe plany zapisują je w `rulesSnapshot` | [adaptacja](../etap4/uczenie-i-adaptacja.md#adaptacja) |

Wyniki po 40 ocenach (średnia z 20 ziaren):

| Profil planisty | Trafność par: przed → po | Kendall τ: przed → po | Wspólne top 10 z profilem: przed → po |
|---|---|---|---|
| `malo-okienek` | 0,925 → 0,963 | 0,864 → 0,961 | 1,0 → 0,95 |
| `budynki-i-wieczory` | 0,698 → 0,949 | 0,393 → 0,920 | 0,8 → 0,94 |
| `zrownowazony` | 0,760 → 0,936 | 0,512 → 0,876 | 0,7 → 0,96 |

Ukryte wagi profilu dają trafność 0,974–0,978 (planista jest omylny), więc po 40 ocenach system odrabia 78–90% różnicy między wagami domyślnymi a tym poziomem. Większość poprawy daje już 10–20 porównań.

## Ograniczenia i Sprint 3

- Planiści są symulowani i mają liniową funkcję kosztu, tej samej postaci co model. Prawdziwy planista może dawać gorsze dopasowanie. Testy z ludźmi są w Sprincie 3 (#19).
- Plany pochodzą z puli wariantów, nie z solvera, więc są poprawne, ale nie optymalne. Solver CP-SAT (#17) użyje tej samej funkcji celu, więc wyuczone wagi od razu zmienią plan optymalny.
- `stabilnosc-planu` nie jest uczona, bo w puli zawsze ma wartość 0. Rozróżnienie zmian według zdarzenia to Sprint 3.
- Prototyp agenta planującego (`krok`) używa jeszcze starego `validate_plan` do #17.

## Mapa zadań

| Etap | Zadania |
|---|---|
| 3 | #35 model wiedzy i baza reguł, #36 walidator, #13 doradca z narzędziami stanu i wiedzy |
| 4 | #37 pula wariantów, #38 uczenie wag i adaptacja konfiguracji, #39 ewaluacja i dokumentacja |
| Raport | #40 sprawozdanie, demo, slajdy |
