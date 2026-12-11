# Reprezentacja wiedzy (#35)

K.R.O.K. układa plan zajęć z danych wydziału (budynki, sale, prowadzący, grupy, zajęcia), ale same dane nie wystarczą, żeby ocenić, czy plan jest dobry. Potrzebna jest wiedza o tym, co wolno, czego nie wolno i co jest lepsze. Ten dokument opisuje, jaką wiedzę domenową ma system, jak ją reprezentujemy i jak korzystają z niej pozostałe komponenty. Model jest spójny z [modelem domeny](../etap1/model-domeny.md) (#1) i [kryteriami](../etap1/kryteria.md) (#3).

## Wiedza domenowa

Wiedza to wszystko, czego nie ma w surowych rekordach danych, a co decyduje o poprawności i jakości planu.

| Obszar | Wiedza | Gdzie jest zapisana |
|---|---|---|
| Reguły twarde | 15 warunków, które musi spełnić każdy plan: spójność z danymi, kolizje grup, prowadzących i sal, przerwy, czas przejścia, typ i pojemność sali, kompetencje, dostępność, blokady, limit godzin, komplet godzin, godziny dnia, maksimum jednostek dziennie | `config.json` (`rules`, `kind: hard`) + katalog |
| Reguły miękkie | 7 kryteriów jakości z wagami: okienka, długie okienka, przejścia między budynkami, budynek macierzysty, równomierny rozkład, późne zajęcia, stabilność przy przeplanowaniu | `config.json` (`rules`, `kind: soft`, `weight`, `target`) + katalog |
| Hierarchia grup | grupy tworzą drzewo (rocznik → wykładowa → ćwiczeniowa → laboratoryjna). Grupa koliduje z każdym przodkiem i potomkiem, grupy rodzeństwa mogą mieć zajęcia naraz. Plan studenta to zajęcia grupy-liścia i wszystkich jej przodków | relacja `Group.parentId`, fakt `hierarchia-grup` |
| Siatka czasu i przerwy | godziny dnia, długość jednostki (45 min), przerwa w środku zajęć, minimalna przerwa między zajęciami, wyjątki przerw w wybranych godzinach, krok startu, dni dla trybu studiów | `config.json` (`timeGrid`), fakt `siatka-czasu` |
| Parzystość tygodni | zajęcia `A` i `B` nie kolidują ze sobą, `every` koliduje z oboma. Metryki liczymy osobno dla tygodnia A i B, ocenia się gorszy | `Class.parity`, fakt `tygodnie-ab` |
| Wyjątki kalendarza | stała kolejność rozstrzygania dla daty: `dayOverride` wybiera dzień planu, potem `holiday`/`rector` odwołuje spotkanie, w przeciwnym razie `resourceBlock` oznacza je do przeniesienia | `calendar.json`, fakt `wyjatki-kalendarza` |
| Czasy przejść | czas przejścia = odległość budynków w linii prostej × `routeFactor` / `walkingSpeedKmh` × 60 min | `config.json` + współrzędne budynków, fakt `czas-przejscia` |
| Ocena planu | plan poprawny = zero naruszeń włączonych reguł twardych, jakość = `sum(weight × wartość)` reguł miękkich (mniej = lepiej) | fakt `funkcja-celu` |

## Model pojęciowy

Najważniejsze pojęcia i zależności między nimi (pełne pola w [modelu domeny](../etap1/model-domeny.md)):

```
Wydział ─┬─ Kierunek ── Program (stopień, tryb studiów) ── Grupa ──(parentId)── Grupa
         │                                                   │
         └─ Budynek (współrzędne) ── Sala (typ, pojemność)   │
                                                              │
Przedmiot (kompetencja, pule prowadzących) ── Zajęcia (forma, grupa, jednostki/tydzień, parzystość, typ sali)
                                                  │
Prowadzący (kompetencje, dostępność, budynek macierzysty, limit) 
                                                  │
Plan (rulesSnapshot) ── Przydział (zajęcia, grupa, prowadzący, sala, dzień, start, jednostki, parzystość)
                                                  │
Raport walidacji ── Metryka reguły (wartość, statystyki, cel, spełnienie) ── Naruszenie (reguła, przydziały, zajęcia)
```

| Pojęcie | Rola w wiedzy |
|---|---|
| Zajęcia (`Class`) | wymaganie: co trzeba zaplanować. Jedno zajęcia = jedna forma przedmiotu dla jednej grupy |
| Przydział (`Assignment`) | decyzja: jedno spotkanie zajęć w konkretnym dniu, godzinie, sali, z prowadzącym |
| Reguła (`Rule`) | wiedza: warunek na przydziałach i danych. Twarda dzieli plany na poprawne i niepoprawne, miękka mierzy jakość |
| Zasady (`RulesSnapshot`) | stan wiedzy w chwili układania. Plan pamięta zasady, z którymi powstał |
| Stan otoczenia (`EnvironmentState`, #10) | wiedza wyprowadzona z danych: czasy przejść, dostępność po blokadach, plany studentów, przodkowie grup |
| Raport (`PlanReport`) | wynik zastosowania wiedzy do planu |

Stany planu: **niepoprawny** (co najmniej jedno naruszenie reguły twardej) → **poprawny** (zero naruszeń) → **lepszy/gorszy** (porównanie sumy kar reguł miękkich) → **bazowy** (po zdarzeniu z otoczenia nowy plan porównuje się z nim przez `stabilnosc-planu`).

## Sposób reprezentacji

Wiedzę reprezentujemy jako **deklaratywne reguły IF–THEN z parametrami i wagami trzymanymi jako dane**, w dwóch warstwach:

1. **Konfiguracja (`config.json`, dokument `config` w bazie):** dla każdej reguły `id`, `kind`, `enabled`, `params`, `weight`, `target`. To jedyne miejsce wartości, które mogą się zmieniać. Zmiana wagi, parametru albo wyłączenie reguły nie wymaga zmian w kodzie.
2. **Katalog semantyczny (`src/krok/knowledge/`):** stałe znaczenie każdej reguły: nazwa, kategoria, opis w języku naturalnym, postać IF–THEN, powiązane encje i pola, odwołania do wartości z konfiguracji, wskazówka dla LLM. Katalog nie przechowuje żadnej wagi ani parametru, tylko szablony z miejscami na nie.

Przykład: reguła `okienka-studentow` w konfiguracji to

```json
{ "id": "okienka-studentow", "enabled": true, "kind": "soft", "weight": 1, "params": { "toleranceMinutes": 20 },
  "target": [{ "stat": "meanPerLeafGroup", "max": 120 }] }
```

a w katalogu ma szablon `JEŚLI przerwa między kolejnymi zajęciami planu studenta jest dłuższa niż {toleranceMinutes} min TO kara {weight} × minuty przerwy`. Po połączeniu z konfiguracją agent dostaje: „JEŚLI przerwa … dłuższa niż 20 min TO kara 1 × minuty przerwy”. Gdy uczenie wag (#38) zmieni wagę na 3, ten sam opis pokaże „kara 3 ×” bez zmian w kodzie.

Uzasadnienie wyboru:

| Alternatywa | Dlaczego nie |
|---|---|
| Reguły zaszyte w kodzie walidatora i solvera | każda zmiana zasad wymaga programisty, a zasada projektu to „zasady są danymi” (`CLAUDE.md`). Agent LLM nie miałby z czego odczytać znaczenia reguł |
| Ontologia (OWL) / graf wiedzy | dobra do wnioskowania o klasach pojęć, ale nasza wiedza to głównie warunki liczbowe na czasie, odległościach i pojemnościach. Reasoner OWL ich nie policzy, więc i tak potrzebny byłby kod, a dochodzi nowa zależność i format |
| Sam opis tekstowy dla LLM | mały lokalny model nie gwarantuje poprawnego zastosowania reguł, a ocena planu musi być deterministyczna i powtarzalna |
| **Reguły IF–THEN + katalog (wybrane)** | jedna lista reguł zasila walidator, solver, uczenie i agenta. Warunki liczy deterministyczny kod (rejestr funkcji po `id`), wagi i parametry są danymi, a znaczenie jest czytelne dla człowieka i LLM. Wagi reguł miękkich wprost tworzą funkcję celu solvera i wektor uczenia |

Model pojęciowy daje słownik (encje i relacje), reguły IF–THEN opisują zależności na tym słowniku, a hierarchia grup działa jak prosta taksonomia (relacja przodek–potomek wykorzystywana przez reguły kolizji, przerw i planów studentów).

## Implementacja

```python
from krok.knowledge import RULES, FACTS, rules_knowledge, domain_facts

rules_knowledge(config)                       # zwięzła lista: id, kind, enabled, weight, name
rules_knowledge(config, "czas-przejscia")     # jedna reguła: IF–THEN z aktualnymi wartościami, opis, encje,
                                              # parametry ze znaczeniem, wartości z konfiguracji, cel, jednostka
domain_facts(config)                          # fakty domenowe z wartościami z konfiguracji
```

- `catalog.py`: `RULES` (15 twardych + 7 miękkich, `RuleInfo`) i `FACTS` (6 faktów domenowych). Pola `RuleInfo`: `kind`, `category`, `name`, `description`, `if_then`, `entities`, `hint`, `params` (znaczenie parametrów), `config_refs` (ścieżki wartości w `config.json`, np. `timeGrid.breaks.minBetweenClassesMinutes`).
- `bind.py`: łączy katalog z aktualnym `Config`. Szablony wypełnia parametrami i wagą reguły oraz wartościami spod `config_refs`. Lista wszystkich reguł jest krótka (ok. 2,3 tys. znaków), żeby zmieściła się w kontekście małego lokalnego modelu, a szczegóły dostaje się po `rule_id`.
- Jednostka reguły miękkiej pochodzi z rejestru walidatora (`krok.validation.soft.SOFT`), żeby nie trzymać jej w dwóch miejscach.

Test `tests/test_knowledge.py` pilnuje zgodności:

- katalog ma dokładnie te same reguły w tej samej kolejności co `src/krok/data/wj/config.json` i ten sam `kind`, a walidator ma obsługę każdej z nich,
- znaczenie jest opisane dla każdego parametru reguły i tylko dla nich,
- każda ścieżka `config_refs` istnieje w konfiguracji, a każde miejsce w szablonie IF–THEN da się wypełnić; tylko reguły miękkie mają w nim wagę,
- każda encja i pole z `entities` istnieje w modelu domeny (`src/krok/model/`),
- opis podąża za konfiguracją: po zmianie wagi, parametru, `enabled` i prędkości marszu wynik `rules_knowledge` i `domain_facts` pokazuje nowe wartości.

Dodanie reguły wymaga więc trzech kroków, które test wymusza: wpis w `config.json`, funkcja w rejestrze walidatora, wpis w katalogu.

## Wykorzystanie wiedzy

| Komponent | Jak korzysta z wiedzy |
|---|---|
| Walidator planu (#36, `src/krok/validation/`) | dla każdej włączonej reguły z `rulesSnapshot` wywołuje funkcję z rejestru po `id`, z parametrami z konfiguracji. Daje raport z wartościami, celami i naruszeniami oraz wektor metryk reguł miękkich |
| Pula wariantów (#37) | generator sprawdza każdy plan walidatorem, a wektor metryk zapisuje do puli |
| Uczenie wag (#38, Etap 4) | uczy wagi reguł miękkich z ocen planisty i zapisuje je z powrotem do `config.json`. Wiedza się adaptuje, a struktura reguł zostaje |
| Agent LLM (#13, narzędzie `get_rules`) | dostaje z `rules_knowledge` listę reguł z aktualnymi wagami, a po `rule_id` znaczenie reguły w języku naturalnym i postać IF–THEN z aktualnymi wartościami. Dzięki temu odpowiada na pytania typu „co oznacza reguła czas-przejscia i jaką ma wagę?” bez zgadywania |
| Solver CP-SAT (#17, Sprint 3) | reguły twarde staną się ograniczeniami modelu, a funkcja celu to `sum(weight × wartość)` reguł miękkich z tej samej konfiguracji. Plan z solvera oceni ten sam walidator |
| Raport i wyjaśnienia (#18, #19) | naruszenia w raporcie mają `ruleId`, więc interfejs i agent mogą wyjaśnić je opisem z katalogu |

Przepływ: dane wydziału + `config.json` → stan otoczenia (#10) → solver lub pula (#17, #37) → walidator (#36) → raport i wektor metryk → uczenie wag (#38) → nowe wagi w `config.json` → kolejne układanie. Agent czyta tę samą konfigurację przez katalog wiedzy w każdym miejscu tej pętli.
