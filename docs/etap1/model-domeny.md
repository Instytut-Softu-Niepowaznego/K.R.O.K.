# Model domeny oraz specyfikacja wejść i wyjść

> Szkic do #1. Wspólna definicja tego, czym operuje system: od niej zależą generator (#7), dane budynków (#6), baza (#9), percepcja (#10, #11) i kryteria (#3).

## Zakres

Modelujemy jeden wydział: Wydział Informatyki (WJ) Politechniki Opolskiej, budynki P1–P6 (P4 nie ma sal dydaktycznych). Najpierw test na jednym kierunku, potem pełne testy całego wydziału. Dane, których nie znamy, są generowane.

- Model zachowuje `facultyId` i `facultyIds`, żeby dało się później rozszerzyć go na kolejne wydziały. Cała uczelnia to opcjonalne rozszerzenie po Sprincie 3.
- Prowadzący spoza wydziału (np. matematyka, fizyka) to zwykli prowadzący z ograniczoną dostępnością.
- Zajętość zasobu przez kogoś z zewnątrz zapisujemy jako `resourceBlock` albo ograniczoną dostępność.
- P6 należy do ogólnouczelnianego centrum językowego, ale stoi na naszym wydziale. Jest w danych jak pozostałe budynki, zajętość przez inne wydziały to `resourceBlock`.
- Języki obce to zwykłe zajęcia. Termin zależy od dostępności prowadzącego, tak jak przy prowadzących spoza wydziału.

## Zasady ogólne

- Klucze JSON po angielsku w `camelCase`, opisy po polsku.
- Każda encja ma stabilne `id` (string). Odwołania tylko przez `id`.
- Długość zajęć podawana w **jednostkach** (45 min). Godziny startu i przerwy są w formacie `HH:MM` i w minutach.
- Wszystkie reguły, które mogą się zmienić (godziny, przerwy, dni, prędkość przejścia), siedzą w konfiguracji, nie w kodzie.
- Implementacja modelu to pydantic w `src/krok/model/` (pola w Pythonie w `snake_case`, w JSON w `camelCase`). Zmiana modelu = zmiana tego dokumentu i `src/krok/model/` w tym samym PR. `tests/test_model.py` sprawdza, że przykłady JSON z tego dokumentu przechodzą walidację.
- Walidator planu na tym modelu jest w `src/krok/validation/` ([opis](../etap3/walidator.md), #36). Prototyp agenta (`src/krok/harness/plan.py`, narzędzie `validate_plan`) nadal używa starego modelu, dopóki nowy walidator nie zostanie podpięty jako narzędzie agenta (#17). Ta specyfikacja obowiązuje dla nowego kodu.

## Zasady układania

Zasady to dane wejściowe, a nie stałe w kodzie. Cykl pracy jest prosty: wprowadzamy zasady, system układa plan, a gdy coś się nie podoba albo zmieni, zmieniamy zasady i układamy plan od nowa.

Do zasad należą godziny i przerwy (`timeGrid`) oraz lista reguł w `config.json`:

```json
{
  "rules": [
    { "id": "max-jednostek-dziennie", "enabled": true, "kind": "hard", "params": { "maxUnits": 10 } },
    { "id": "okienka-studentow", "enabled": true, "kind": "soft", "weight": 1, "params": { "toleranceMinutes": 20 } },
    { "id": "przejscia-miedzy-budynkami", "enabled": true, "kind": "soft", "weight": 15, "params": { "maxPerDay": 2 } }
  ]
}
```

- `kind`: `hard` = plan nie może jej złamać, `soft` = system minimalizuje naruszenia zgodnie z wagą `weight`.
- Włączenie, wyłączenie, zmiana parametrów i wagi nie wymagają zmian w kodzie. Nowy rodzaj reguły wymaga dopisania jego obsługi.
- Opcjonalny `target` to wartość docelowa reguły, którą walidator sprawdza automatycznie.
- Pełna lista reguł z parametrami, wagami, wartościami docelowymi i sposobem pomiaru jest w [kryteriach](kryteria.md) (#3).
- Każdy plan zapisuje kopię zasad, z którymi powstał (`rulesSnapshot`), żeby dało się porównywać wersje i odczytać stary plan po zmianie konfiguracji.

## Czas

### Czas zajęć

Nie ma sztywnej siatki slotów. Zajęcia mają dowolną godzinę startu, a przerwy wynikają z reguł w konfiguracji.

- Jednostka = 45 min (najkrótsze zajęcia). Zajęcia mają liczbę jednostek, a czas trwania jest z niej wyliczany.
- Przerwa w środku zajęć to `innerMinutes`. Przykład: 2 jednostki = 45 + 10 + 45 = 1 h 40 min, czyli 7:30–9:10.
- Przerwa między zajęciami to co najmniej `minBetweenClassesMinutes`. Przykład: 7:30–8:15, kolejne zajęcia od 8:20. Może być dłuższa, jeśli tak ułoży solver.
- Plan to jeden powtarzalny tydzień, opcjonalnie z tygodniami A/B.

Solver dostaje start każdych zajęć jako liczbę minut od początku dnia, a kolizje liczy z nakładania się przedziałów czasu. Zmiana przerw to tylko zmiana konfiguracji.

```json
{
  "timeGrid": {
    "days": ["Pn", "Wt", "Śr", "Cz", "Pt", "So", "Nd"],
    "daysByStudyMode": {
      "full-time": ["Pn", "Wt", "Śr", "Cz", "Pt"],
      "part-time": ["So", "Nd"]
    },
    "dayStart": "07:30",
    "dayEnd": "20:00",
    "unitMinutes": 45,
    "startStepMinutes": 5,
    "allowedStartTimes": null,
    "breaks": {
      "innerMinutes": 10,
      "minBetweenClassesMinutes": 5,
      "overrides": [
        { "from": "16:00", "to": "17:00", "innerMinutes": 5 }
      ]
    }
  }
}
```

- `daysByStudyMode`: studia dzienne (`full-time`) mają zajęcia pn–pt, zaoczne (`part-time`) so–nd. Tryb jest ustawiony w programie studiów.
- `startStepMinutes`: co ile minut mogą zaczynać się zajęcia. 5 min obejmuje i 7:30, i 8:20.
- `allowedStartTimes`: `null` = każda godzina zgodna z krokiem. Różne kierunki i grupy zaczynają o różnych porach, a godzinę startu wyznacza solver. Lista godzin (np. `["07:30", "08:20"]`) ogranicza starty, co też przyspiesza liczenie.
- `breaks.overrides`: inne przerwy w danych godzinach. Reguły można dodawać i zmieniać bez ruszania kodu. Wartości w przykładzie są orientacyjne, przerwy można ustawić dowolnie przed każdym układaniem.
- Grupa, prowadzący i sala muszą mieć między zajęciami co najmniej `minBetweenClassesMinutes`. Przy zmianie budynku przerwa musi też pokryć czas przejścia.

### Parzystość tygodnia

`parity`: `"every"` | `"A"` | `"B"`. Zajęcia `A` i `B` nie kolidują ze sobą. `every` koliduje z oboma.

### Kalendarz semestru i wyjątki

Tygodniowy plan jest rdzeniem. Kalendarz nakłada go na konkretne daty semestru i wprowadza wyjątki. Wyjątki są danymi w `calendar.json`: dodanie dnia wolnego to jeden wpis, bez zmian w kodzie ani w tygodniowym planie.

```json
{
  "calendar": {
    "semesterStart": "2026-10-01",
    "semesterEnd": "2027-01-29",
    "firstWeekParity": "A",
    "partTimeSessions": { "firstWeekend": "2026-10-03", "everyWeeks": 2 },
    "weekParityOverrides": [
      { "weekOf": "2026-12-28", "parity": null }
    ],
    "exceptions": [
      { "id": "swieto-niepodleglosci", "type": "holiday", "from": "2026-11-11", "to": "2026-11-11", "label": "Święto Niepodległości" },
      { "id": "przerwa-swiateczna",    "type": "holiday", "from": "2026-12-22", "to": "2027-01-06", "label": "Przerwa świąteczna" },
      { "id": "rektorskie-1",          "type": "rector",  "from": "2026-11-10", "to": "2026-11-10", "label": "Dzień rektorski" },
      { "id": "rektorskie-godz",       "type": "rector",  "from": "2026-11-18", "to": "2026-11-18", "fromTime": "12:00", "toTime": "20:00",
        "scope": { "facultyIds": ["WJ"] }, "label": "Godziny rektorskie (święto wydziału)" },
      { "id": "odpracowanie",          "type": "dayOverride", "date": "2026-12-15", "followsDay": "Pt", "followsParity": "B",
        "label": "Wtorek z zajęciami jak w piątek B" },
      { "id": "remont-p1-101",         "type": "resourceBlock", "from": "2026-11-02", "to": "2026-11-13",
        "scope": { "roomIds": ["P1-101"] }, "label": "Remont sali" }
    ]
  }
}
```

Typy wyjątków:

| `type` | Znaczenie |
|---|---|
| `holiday` | Dzień lub zakres dni bez zajęć (święta, przerwy). |
| `rector` | Dzień lub godziny rektorskie/dziekańskie. `fromTime`/`toTime` opcjonalne, brak = cały dzień. |
| `dayOverride` | W danym dniu obowiązuje plan innego dnia tygodnia (i opcjonalnie innej parzystości). |
| `resourceBlock` | Niedostępność konkretnej sali, prowadzącego lub grupy w danym okresie. |

- `fromTime`/`toTime` podaje się razem i `fromTime` musi być przed `toTime` (tak samo `from`–`to` w `breaks.overrides` i w zdarzeniach). Blokadę przez północ zapisuje się jako dwie.
- `scope` opcjonalne. Brak = wszystkie dane. Można zawęzić do `facultyIds`, `groupIds` (z potomkami), `roomIds`, `lecturerIds`.
- `partTimeSessions`: zjazdy studiów zaocznych, domyślnie co 2 tygodnie. Układamy jeden powtarzalny weekend, a kalendarz nakłada go na daty zjazdów. Różne zajęcia na różnych zjazdach na razie pomijamy.
- `weekParityOverrides`: ręczne ustawienie parzystości tygodnia albo `null`, żeby tydzień nie liczył się do naprzemienności A/B.
- `holiday` i `rector` nie zmieniają tygodniowego planu. Wpływają na wyliczenie konkretnych terminów i na raport: ile spotkań każde zajęcia faktycznie mają w semestrze i czy któremuś brakuje.
- Krótki `resourceBlock` też nie zmienia tygodniowego planu. Program nie odwołuje wtedy zajęć, a w terminarzu oznacza spotkania objęte blokadą jako `needsMove`.
- Długi `resourceBlock` trafia do solvera. Jeśli zachodzi na okres, na który układamy plan, zasób jest niedostępny przez cały ten okres. Blokada z godzinami wyłącza zasób tylko w tych godzinach.
- Granicę między krótką a długą zmianą ustawia pole `longChangeMinDays` w `config.json`. Domyślnie to 14 dni. Blokada jest długa, gdy trwa co najmniej tyle dni, licząc pierwszy i ostatni dzień. Liczy się długość samej blokady, a nie jej część wspólna z okresem planu. Pliki i bazy bez tego pola nadal się wczytują.
- Percepcja i walidator uwzględniają na razie tylko blokady na cały semestr. Zmieni to #56. Do tego czasu dłuższe blokady uwzględnia samo `solve_plan`.

Gdy wyjątki się nakładają, kolejność rozstrzygania dla każdej daty jest stała:

1. `dayOverride` określa, z którego dnia brać plan i opcjonalnie którą parzystość zastosować. Dwa takie wpisy na tę samą datę to błąd danych wejściowych.
2. Do każdego spotkania zbieramy wszystkie wyjątki, które obejmują je zakresem i czasem.
3. Status spotkania: `holiday` lub `rector` → `cancelled`, w przeciwnym razie `resourceBlock` → `needsMove`, w przeciwnym razie `held`.

Odpracowanie w dniu wolnym nie przywraca więc zajęć: spotkania są odwołane, a raport pokazuje to jako ostrzeżenie.

## Struktura studentów

Drzewo grup:

```
wydział → kierunek → stopień → rocznik/semestr → grupa wykładowa → grupa ćwiczeniowa → grupa laboratoryjna
```

- Stopnie: `inz` (3,5–4 lata), `lic` (3 lata), `mgr` (1,5–3 lata).
- **Reguła kolizji:** grupa koliduje z każdym swoim przodkiem i potomkiem. Lab podgrupy nie może się nakładać na wykład całego rocznika. Grupy rodzeństwa (L1 i L2) mogą mieć zajęcia równolegle.

```json
{
  "faculties": [{ "id": "WJ", "name": "Wydział Informatyki" }],
  "fields": [{ "id": "WJ-INF", "facultyId": "WJ", "name": "Informatyka" }],
  "programs": [{ "id": "WJ-INF-inz", "fieldId": "WJ-INF", "degree": "inz", "studyMode": "full-time", "semesters": 7 }],
  "groups": [
    { "id": "WJ-INF-inz-s3",      "programId": "WJ-INF-inz", "parentId": null,              "kind": "cohort",   "semester": 3, "size": 180 },
    { "id": "WJ-INF-inz-s3-W1",   "programId": "WJ-INF-inz", "parentId": "WJ-INF-inz-s3",    "kind": "lecture",  "size": 90 },
    { "id": "WJ-INF-inz-s3-C1",   "programId": "WJ-INF-inz", "parentId": "WJ-INF-inz-s3-W1", "kind": "exercise", "size": 30 },
    { "id": "WJ-INF-inz-s3-L1",   "programId": "WJ-INF-inz", "parentId": "WJ-INF-inz-s3-C1", "kind": "lab",      "size": 15 }
  ]
}
```

`kind`: `cohort` | `lecture` | `exercise` | `lab` | `project`.

## Zasoby

Budynki, sale i prowadzący mają pole `facultyIds`. Na razie zawiera jeden wydział, lista zostaje na potrzeby późniejszego rozszerzenia.

### Budynek

```json
{ "id": "P1", "name": "P1", "lat": 50.67, "lon": 17.92, "facultyIds": ["WJ"] }
```

Współrzędne i numery sal w przykładach są orientacyjne, prawdziwe wartości powstają w #6.

Czas przejścia między budynkami w minutach liczony ze współrzędnych: odległość w linii prostej w km × `routeFactor` / `walkingSpeedKmh` × 60. Obie wartości są w konfiguracji. `routeFactor` (np. 1.3) uwzględnia, że trasa piesza jest dłuższa niż linia prosta. Przejście musi zmieścić się w przerwie między zajęciami, inaczej jest to naruszenie.

### Sala

```json
{ "id": "P1-101", "buildingId": "P1", "number": "101", "type": "lab-it", "capacity": 16, "facultyIds": ["WJ"] }
```

- `id` = `buildingId` + `-` + `number` (unikalne globalnie), np. `P3-213`. Pierwsza cyfra `number` to kondygnacja.
- `type`: `lecture-hall` | `classroom` | `lab-it` | `lab-electronics` | … (słownik w konfiguracji).

### Prowadzący

```json
{
  "id": "P-0042",
  "name": "dr Jan Kowalski",
  "facultyIds": ["WJ"],
  "competences": ["programowanie", "bazy-danych"],
  "homeBuildingId": "P1",
  "availability": [
    { "day": "Pn", "from": "07:30", "to": "16:00" },
    { "day": "Śr", "from": "09:15", "to": "20:00" }
  ],
  "maxUnitsWeekly": 20
}
```

`availability` w godzinach. Zajęcia muszą się w całości zmieścić w zakresie. Brak wpisu dla dnia = niedostępny.

## Przedmioty i zajęcia do zaplanowania

### Przedmiot

```json
{
  "id": "BD",
  "name": "Bazy danych",
  "competence": "bazy-danych",
  "lecturerPools": {
    "W": ["P-0042"],
    "C": ["P-0042", "P-0051", "P-0077"],
    "L": ["P-0051", "P-0077", "P-0090"]
  }
}
```

- `lecturerPools` (opcjonalne): obsada przedmiotu, czyli lista prowadzących osobno dla każdej formy. Klucze to formy z `form` zajęć. Brak pola lub brak klucza dla formy = pula to wszyscy prowadzący z kompetencją `competence`.
- Każdy prowadzący z puli musi mieć kompetencję `competence`. Pusta lista albo prowadzący bez kompetencji w puli to błąd danych wejściowych.
- Pulę podajemy na poziomie przedmiotu, a nie zajęć: zmiana obsady to jedna edycja, niezależnie od liczby grup.

### Zajęcia (wymaganie)

Jedno wymaganie = jedna forma przedmiotu dla jednej grupy.

```json
{
  "id": "BD-L-WJ-INF-inz-s3-L1",
  "subjectId": "BD",
  "form": "L",
  "groupId": "WJ-INF-inz-s3-L1",
  "unitsPerWeek": 2,
  "unitsPerMeeting": 2,
  "parity": "every",
  "roomType": "lab-it",
  "lecturerId": null
}
```

- `form`: `W` | `C` | `L` | `P`.
- `unitsPerWeek` / `unitsPerMeeting` = liczba spotkań w tygodniu. Przykład: 4 / 2 = dwa spotkania po 1 h 40 min. Obie wartości to liczby całkowite ≥ 1, a `unitsPerWeek` musi być podzielne przez `unitsPerMeeting`. Inaczej to błąd danych wejściowych.
- `lecturerId`: podane `id` = przydział na sztywno. `null` = solver dobiera prowadzącego, kolejno:
  1. z `subject.lecturerPools[form]`, jeśli przedmiot ma pulę dla tej formy,
  2. w przeciwnym razie spośród wszystkich prowadzących z kompetencją `subject.competence`.
- Podany `lecturerId` musi należeć do puli formy, jeśli pula istnieje. Inaczej to błąd danych wejściowych.
- Wszystkie spotkania jednych zajęć prowadzi ta sama osoba. Przykład: ćwiczenia z BD dla grup C1, C2 i C3 to troje zajęć. Solver może przydzielić im różne osoby z puli, ale każda grupa ma jednego prowadzącego przez cały semestr.
- Sala musi mieć `type` równy `roomType` i `capacity` ≥ `size` grupy. To twarde ograniczenie. Jeśli żadna sala go nie spełnia, solver nie przydziela zajęć, a raport zgłasza naruszenie z `classIds` tych zajęć.

## Wejścia (podsumowanie)

| Plik | Zawartość | Źródło |
|---|---|---|
| `config.json` | `timeGrid`, słownik typów sal, `walkingSpeedKmh`, `routeFactor`, `longChangeMinDays`, reguły | ręcznie |
| `calendar.json` | semestr, parzystość tygodni, wyjątki | ręcznie lub generator |
| `faculties.json` | wydziały, kierunki, programy | generator |
| `groups.json` | drzewo grup | generator |
| `buildings.json` | budynki ze współrzędnymi | ręcznie (#6) |
| `rooms.json` | sale | ręcznie (#6), pojemność może być generowana |
| `lecturers.json` | prowadzący | generator (dostępność, limity) |
| `subjects.json` | przedmioty z pulami prowadzących | generator |
| `classes.json` | zajęcia do zaplanowania | generator |
| `events.jsonl` | zdarzenia z otoczenia w trakcie semestru ([format](../etap2/zdarzenia.md)) | generator zdarzeń (#8) |

`config.json` to obiekt `{timeGrid, roomTypes, walkingSpeedKmh, routeFactor, longChangeMinDays, rules}`, `calendar.json` to `{"calendar": {...}}`, `faculties.json` to `{faculties, fields, programs}`, a pozostałe pliki to tablice encji. Ręczne dane bazowe WJ (`config.json`, `buildings.json`, `rooms.json`) leżą w `src/krok/data/wj/`.

### Generator (#7)

Generator wypełnia wszystkie encje tego modelu, razem z kalendarzem, wyjątkami i studiami zaocznymi. Budynki i sale bierze z #6. Oprócz typowych danych generuje przypadki brzegowe, np.:

- grupa większa od każdej sali danego typu
- przedmiot bez prowadzącego z odpowiednią kompetencją
- pula prowadzących, w której nikt nie jest dostępny w godzinach zajęć albo której łączny limit godzin nie wystarcza na wszystkie grupy
- prowadzący bez dostępności albo z limitem niższym od przydzielonych zajęć
- zajęcia 1-jednostkowe, zajęcia A/B i prowadzący uczący na studiach dziennych i zaocznych
- zajęcia dłuższe niż najdłuższy ciągły zakres dostępności prowadzącego
- wyjątki nakładające się na siebie i odpracowanie wypadające w dniu wolnym

## Wyjścia

### Plan

Lista przydziałów. Jeden przydział = jedno spotkanie.

```json
{
  "planId": "plan-2026-11-01-01",
  "rulesSnapshot": { "timeGrid": { "...": "..." }, "rules": [], "walkingSpeedKmh": 5, "routeFactor": 1.3 },
  "assignments": [
    {
      "id": "BD-L-WJ-INF-inz-s3-L1#1",
      "classId": "BD-L-WJ-INF-inz-s3-L1",
      "groupId": "WJ-INF-inz-s3-L1",
      "lecturerId": "P-0042",
      "roomId": "P1-101",
      "day": "Pn",
      "start": "08:20",
      "units": 2,
      "parity": "every"
    }
  ]
}
```

- `id` przydziału = `classId` + `#` + numer spotkania w tygodniu, więc nie zmienia się po ponownym ułożeniu planu.
- `rulesSnapshot` to pełna kopia `timeGrid`, `rules`, `walkingSpeedKmh` i `routeFactor` z chwili układania, czyli wszystkiego, od czego zależą godziny i czasy przejść.
- Koniec zajęć jest wyliczany z `start`, `units` i przerw z `rulesSnapshot`, nie jest przechowywany.
- Implementacja: `Plan`, `Assignment` i `RulesSnapshot` w `src/krok/model/plan.py` (`RulesSnapshot.from_config` kopiuje zasady z `config.json`). Model nie odrzuca złego formatu ani powtórzeń `id` przydziału, bo zgłasza je walidator jako naruszenie `spojnosc-planu`.

### Wynik układania

Funkcja `solve_plan` z `krok.solver` zawsze zwraca obiekt `SolveResult` (`src/krok/model/solve.py`). Brak planu to zwykły wynik, a nie wyjątek. Wyjątek oznacza błąd w kodzie, na przykład `MODEL_INVALID` z CP-SAT albo okres, w którym data „od” jest po dacie „do”.

```json
{
  "status": "infeasible",
  "plan": null,
  "solveSeconds": 0.4,
  "optimalityGap": null,
  "reasons": [
    {
      "ruleId": "blokady-zasobow",
      "classIds": ["SO-W-WJ-INF-inz-s3-W1", "SO-L-WJ-INF-inz-s3-L1"],
      "message": "Od 2026-11-02 do 2026-11-29 nie da się ułożyć zajęć: Systemy operacyjne (liczba zajęć: 2). Długa niedostępność: prowadzący dr Jan Kowalski."
    }
  ]
}
```

| `status` | Znaczenie | Status CP-SAT |
|---|---|---|
| `optimal` | To najlepszy możliwy plan. | `OPTIMAL` |
| `feasible` | Plan jest poprawny, ale nie wiadomo, czy jest najlepszy. | `FEASIBLE` |
| `infeasible` | Planu nie da się ułożyć. | `INFEASIBLE` |
| `unknown` | Nie wiadomo, czy plan istnieje. Zwykle zabrakło czasu. | `UNKNOWN` |

- `plan` jest podany przy `optimal` i `feasible`, a przy pozostałych statusach jest pusty.
- `solveSeconds` to czas całego wywołania.
- `optimalityGap` to luka optymalności, czyli o ile plan może być gorszy od najlepszego. To ułamek liczony według wzoru z [kryteriów](kryteria.md), więc 0,03 oznacza 3%. Puste pole oznacza, że jej nie znamy. Przy `optimal` jest puste albo równe 0.
- `reasons` wypełniamy tylko przy `infeasible`. Każda przyczyna ma regułę, zajęcia i zdanie dla planisty. Pusta lista oznacza, że program udowodnił brak planu, ale nie umiał wskazać przyczyny.

Wywołanie przyjmuje dane, okres i limit czasu w sekundach:

```python
from krok.solver import solve_plan

result = solve_plan(ds, od, do, 60)
better = solve_plan(ds, od, do, 60, current_plan=result.plan, movable_assignment_ids={"SO-W-WJ-INF-inz-s3-W1#1"})
```

- `current_plan` i `movable_assignment_ids` podaje się przy poprawianiu planu. Drugi parametr to `id` przydziałów, które wolno przesuwać bez kary. Listę ustala wywołujący, bo solver nie zna zdarzeń.
- Solver pomija krótkie blokady także wtedy, gdy planista wybierze „popraw plan” przy krótkiej zmianie. Wywołujący podaje mu wtedy kopię danych, w której `longChangeMinDays` w konfiguracji ma wartość 1, a jako okres podaje dni tej zmiany. Zapisanej konfiguracji nie zmienia.
- Zajęcia, które są w danych, ale nie ma ich w obecnym planie (na przykład zajęcia nowej grupy), solver dokłada do planu. Nie trzeba ich wpisywać na listę. Tak samo układa od nowa przydziały, które nie pasują już do danych, na przykład gdy zniknęła ich sala albo zmieniła się długość zajęć.
- Każdy nowy plan dostaje nowe `planId`.

Do czasu ukończenia #53 działa funkcja na próbę dla zestawów `mini` i `mini-zastepstwa`. W `mini` długa choroba dowolnego prowadzącego daje `infeasible`, bo nikt nie może go zastąpić. Zastępstwa pokazuje `mini-zastepstwa`. Układa plan prostą metodą, więc nigdy nie zwraca `optimal`. Przy poprawianiu przenosi tylko podane zajęcia. Gdy bez ruszenia pozostałych nie umie ułożyć planu, po 20 próbach zwraca `unknown`, nawet jeśli zostało jeszcze trochę czasu.

### Zapisany plan

`SavedPlan` to plan razem z okresem, w którym ma obowiązywać, i zgodą planisty.

```json
{
  "plan": { "planId": "plan-2026-11-02-1a2b3c4d", "rulesSnapshot": { "...": "..." }, "assignments": [] },
  "from": "2026-11-02",
  "to": "2026-11-29",
  "status": "approved",
  "approvedAt": "2026-10-30T12:15:00"
}
```

- `status`: `proposal` (propozycja), `approved` (zatwierdzony) albo `rejected` (odrzucony).
- `approvedAt` to chwila zatwierdzenia w czasie lokalnym. Jest podana tylko przy planie zatwierdzonym.
- Jeśli na dany dzień przypada kilka zatwierdzonych planów, obowiązuje ten zatwierdzony najpóźniej. Po dacie `to` wraca więc poprzedni plan.

### Decyzja

`Decision` zapisuje, co program zrobił po zdarzeniu albo po poleceniu „Ułóż plan”. Trzy kroki uzasadnienia są osobnymi polami: co się stało, co z tego wynika i co proponujemy.

```json
{
  "id": "D-0001",
  "eventId": "E-0002",
  "from": "2026-11-02",
  "to": "2026-11-29",
  "whatHappened": "Dr Jana Kowalskiego nie będzie przez 4 tygodnie. Dotyczy to jednych zajęć.",
  "affectedAssignmentIds": ["BD-L-WJ-INF-inz-s3-L1#1"],
  "consequence": "Nieobecność jest długa, więc zajęcia potrzebują zastępcy albo innego terminu.",
  "reaction": "repairPlan",
  "reactionReason": "Proponujemy poprawić plan, bo zmiana trwa co najmniej 14 dni.",
  "uncertainties": ["Zabrakło czasu na lepszy plan."],
  "proposedPlanId": "plan-2026-11-02-1a2b3c4d",
  "status": "pending",
  "chosenBy": "program",
  "createdAt": "2026-10-30T12:00:00",
  "resolvedAt": null
}
```

| Krok | Pola |
|---|---|
| Co się stało | `whatHappened`, `affectedAssignmentIds` |
| Co z tego wynika | `consequence` |
| Co proponujemy | `reaction`, `reactionReason`, `proposedPlanId` |

- `reaction`: `keepPlan` (plan zostaje) albo `repairPlan` (popraw plan).
- Przy zwykłym „Ułóż plan” nie ma zdarzenia, więc `eventId` i `reaction` są puste, a `chosenBy` to `planner`. Pole `reactionReason` opisuje wtedy, co program proponuje.
- `status`: `pending` (czeka), `approved` (zatwierdzona) albo `rejected` (odrzucona). `resolvedAt` jest puste tylko wtedy, gdy decyzja czeka.
- `keepPlan` nic nie zmienia i nie wymaga zgody. Taka decyzja od razu ma status `approved`, a `resolvedAt` jest równe `createdAt`. Nie ma też proponowanego planu. Może dostać status `rejected`, gdy planista wybierze zamiast niej drugą reakcję.
- Decyzji `repairPlan` bez proponowanego planu, na przykład gdy planu nie da się ułożyć, nie można zatwierdzić.
- `chosenBy`: `program` albo `planner`. Gdy planista wybierze drugą reakcję, powstaje nowa decyzja z tym samym `eventId`.
- Zdania układa zwykły kod z szablonu, nie AI.

### Raport

Wartości metryk z [kryteriów](kryteria.md) (#3) (twarde naruszenia, okienka, przejścia itd.) plus lista naruszeń:

```json
{
  "ruleId": "pojemnosc-sali",
  "kind": "hard",
  "message": "Żadna sala typu lab-it nie mieści grupy",
  "assignmentIds": [],
  "classIds": ["BD-L-WJ-INF-inz-s3-L1"]
}
```

Definicje metryk, `ruleId` i pełny format raportu (metryki, wydajność) są w [kryteriach](kryteria.md#raport).

### Widoki

Ten sam plan filtrowany per grupa (razem z przodkami), per prowadzący, per sala.

### Terminarz

Plan rozwinięty na konkretne daty po zastosowaniu kalendarza. Jedna pozycja to `ScheduledMeeting` (`src/krok/model/schedule.py`). Rozwijanie planu na daty powstanie w #54.

```json
{ "planId": "plan-2026-11-02-1a2b3c4d", "assignmentId": "BD-L-WJ-INF-inz-s3-L1#1", "date": "2026-11-11", "status": "cancelled", "exceptionIds": ["swieto-niepodleglosci"] }
```

- `status`: `held` | `cancelled` | `needsMove`, zgodnie z kolejnością z sekcji o wyjątkach.
- `exceptionIds`: `id` wszystkich wyjątków obejmujących spotkanie, nie tylko tego, który zdecydował o statusie.
