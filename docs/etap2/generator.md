# Generator danych wydziału (#7)

Generator buduje realistyczny wydział, wzorowany na Wydziale Informatyki (WJ) Politechniki Opolskiej, w formacie z `docs/etap1/model-domeny.md`. Skalę reguluje preset: od kilku grup do całego wydziału.

```bash
uv run krok-gen --list                                  # dostępne presety
uv run krok-gen --preset wydzial --seed 42 --out data/generated/wydzial
uv run krok-gen --preset kierunek --noise               # dane z szumem do testów percepcji
uv run krok-gen --preset mini --rooms moje/rooms.json   # inne sale
```

Ten sam preset i ten sam `--seed` dają identyczne pliki. Każdy etap (struktura, program, prowadzący, kalendarz, szum) ma własny strumień losowy, więc włączenie szumu nie zmienia czystych danych.

## Wyjście

Pliki z tabeli „Wejścia” w modelu domeny: `config.json`, `calendar.json`, `faculties.json`, `groups.json`, `buildings.json`, `rooms.json`, `lecturers.json`, `subjects.json`, `classes.json`. Dochodzą do nich:

- `_meta.json`: preset, seed, liczności i lista wstrzykniętych przypadków brzegowych z `id` encji, których dotyczą;
- `_noise.json` (tylko z `--noise`): każda zmiana wprowadzona przez szum (`file`, `id`, `kind`, `field`, `before`, `after`).

Format plików definiują modele pydantic w `src/krok/model/`, które są jedynym źródłem prawdy. Generator buduje obiekty tych modeli i zapisuje je przez `model_dump`, więc zmiana modelu od razu zmienia wyjście. `tests/test_model.py` sprawdza, że przykłady JSON z `model-domeny.md` przechodzą walidację modeli.

## Presety

| Preset | Zawartość |
|---|---|
| `mini` | Informatyka inż. dzienne, tylko 3. semestr: 1 grupa wykładowa, 2 ćwiczeniowe, 4 laboratoryjne |
| `mini-zastepstwa` | Te same grupy i zajęcia co w `mini`, ale 9 prowadzących zamiast 5 i żadnych pul. Po długiej chorobie każdego prowadzącego poza lektorem angielskiego da się znaleźć zastępstwo |
| `kierunek` | Informatyka: inż. i mgr, dzienne i zaoczne, wszystkie roczniki semestru zimowego |
| `wydzial` | Informatyka, Automatyka i robotyka, Elektronika i telekomunikacja (lista orientacyjna) |
| `edge-cases` | Informatyka dzienne i zaoczne (3. semestr) z przypadkami brzegowymi |

Presety to pliki TOML w `src/krok/generator/presets/`. Można podać własny plik: `--preset moj.toml`. Wpis `extends = "mini"` dziedziczy preset i nadpisuje wybrane pola. Pełna lista pól jest w `src/krok/generator/settings.py` (`Preset`).

Przedmioty i kompetencje pochodzą z katalogu `presets/katalog-wj.toml`. Dla każdego przedmiotu katalog podaje stopień, zakres semestrów, kierunki, jednostki na formę (W/C/L/P) i typ sali laboratoryjnej. Kompetencja z `external = true` oznacza prowadzących spoza wydziału (matematyka, fizyka, języki), którzy mają mniej dni dostępności.

## Jak powstają dane

1. **Grupy:** rocznik na 1. semestrze ma rozmiar `cohort_size` i maleje o `attrition_per_year` z każdym rokiem. Dzieli się na grupy wykładowe (≤ `lecture_max`), ćwiczeniowe (≤ `exercise`) i laboratoryjne (≤ `lab`). Domyślnie aktywne są semestry nieparzyste (semestr zimowy).
2. **Zajęcia:** dla każdego rocznika losowane są przedmioty pasujące do kierunku, stopnia i semestru, każdy najwyżej raz w programie. Formy przypisane są do grup: W → wykładowe, C → ćwiczeniowe, L i P → laboratoryjne. Studia zaoczne mają `part_time_units_factor` jednostek. Część laboratoriów (`ab_share`) odbywa się co dwa tygodnie, grupy rodzeństwa na zmianę A i B.
3. **Prowadzący:** liczba wynika z zapotrzebowania (jednostki w gorszym tygodniu A/B × `slack` / średni limit), osobno dla studiów dziennych i zaocznych. Limit prowadzącego sprawdza się osobno dla każdego tygodnia, więc średnia z obu tygodni byłaby za mała. Liczba z szacunku to tylko start: generator dodaje prowadzących, dopóki **rzeczywiście wylosowane** limity prowadzących dostępnych w danym trybie (i łącznie w obu trybach) nie pokryją zapotrzebowania × `slack`. Prowadzący, który wylosuje zero dni dostępności, nie zatrzymuje dobierania. Jeśli preset w ogóle nie pozwala nikomu dodać czasu ani limitu, generator zgłasza błąd, zamiast kręcić się w pętli. Jeśli łączna dostępność prowadzących z kompetencją nie pokrywa czasu zajęć × `slack` (w gorszym tygodniu A/B), generator dodaje kolejnych. Bez tego prowadzący spoza wydziału, którzy mają 1–2 dni dostępności, nie wyrabiali się z matematyką i fizyką, co wykrył raport wykonalności (#10). Część zaocznych (`cross_mode_share`) prowadzi kadra dzienna z dodaną dostępnością w weekend. Dostępność jest w godzinach i powstaje według wzorców (`pelny`, `rano`, `popoludnie`, `czesciowy`). Prowadzący dostają też losowe dodatkowe kompetencje i budynek macierzysty zgodny z kompetencją.
4. **Obsada (`lecturerPools`):** część przedmiotów (`lecturers.pool_share`, domyślnie 60%) dostaje pule prowadzących per forma. Pula zawiera tylko osoby z kompetencją przedmiotu, którym spotkanie formy mieści się w oknie dostępności, ma taką osobę w każdym trybie studiów formy (dzienne, zaoczne), a jej łączny limit pokrywa zapotrzebowanie formy w gorszym tygodniu A/B × `slack`. W każdym trybie osobno limit i dostępność osób, które zmieszczą spotkanie w tym trybie, pokrywają zapotrzebowanie tego trybu × `slack`, bo zajęć zaocznych nie poprowadzi ktoś dostępny tylko w dni robocze. Jedna osoba dostępna w obu trybach może je obsłużyć obie. Pule dzielą ludzi, więc każda przyjęta pula rezerwuje część limitu i czasu swoich członków, a kolejne pule liczą tylko na to, co zostało. Dzięki temu kilka pul z tymi samymi osobami razem też mieści się w ich limitach. Gdy tego nie da się spełnić, forma zostaje bez puli i solver wybiera spośród wszystkich prowadzących z kompetencją. Na koniec generator sprawdza, czy zajęcia, które może poprowadzić tylko zbiór osób S (pula albo wszyscy z kompetencją, jeśli forma nie ma puli), mieszczą się w sumie limitów S. Rezerwacje liczą tylko pule, więc pula z jedną osobą razem z przedmiotem, którego kompetencję ma tylko ta osoba, mogła przekroczyć jej limit (np. `mini` z domyślnym ziarnem). Wtedy forma z największym zapotrzebowaniem traci pulę. Dane bez takiego przekroczenia się nie zmieniają.
5. **Kalendarz:** semestr, polskie święta (z Wielkanocą i Bożym Ciałem dla semestru letniego), przerwy, dni i godziny rektorskie, odpracowanie (`dayOverride`), blokady sal, zjazdy zaoczne co `part_time_every_weeks` tygodni oraz tygodnie bez parzystości (cały tydzień wolny).
6. **Sale i budynki:** wczytywane z `src/krok/data/wj/` (#6). To dane **testowe**: układ sal jest prawdziwy, a typy i pojemności wymyślone. Brakująca `capacity` jest losowana z `room_capacity`.

Na końcu całość przechodzi walidację modelu i sprawdzenie referencji (`krok.model.reference_errors`). Podsumowanie w CLI pokazuje zgrubny bilans sal i prowadzących. Dokładny bilans i raport wykonalności liczy `krok-env` (#10, [stan-otoczenia.md](stan-otoczenia.md)).

## Przypadki brzegowe (`edge-cases`)

| `case` | Co jest w danych |
|---|---|
| `grupa-wieksza-od-sal` | grupa laboratoryjna większa od każdej sali swojego typu |
| `przedmiot-bez-prowadzacego` | przedmiot z kompetencją, której nie ma żaden prowadzący |
| `prowadzacy-bez-dostepnosci` | prowadzący z pustą dostępnością i przypisanymi zajęciami |
| `limit-ponizej-obciazenia` | prowadzący z limitem 2 jednostek i przypisanymi zajęciami na więcej w gorszym tygodniu A/B |
| `zajecia-1-jednostkowe` | zajęcia trwające 45 min |
| `zajecia-ab` | laboratoria grup rodzeństwa w tygodniach A i B |
| `prowadzacy-dzienne-i-zaoczne` | prowadzący przypisany do zajęć dziennych i zaocznych |
| `zajecia-dluzsze-niz-dostepnosc` | zajęcia 2-jednostkowe u prowadzącego z 60 min ciągłej dostępności |
| `pula-niedostepna` | pula formy złożona z jednej osoby dostępnej tylko w sobotę, przy zajęciach dziennych |
| `pula-za-maly-limit` | pula formy z łącznym limitem 2 jednostek, mniejszym niż zapotrzebowanie w gorszym tygodniu A/B |
| `nakladajace-sie-wyjatki` | dzień rektorski w przerwie świątecznej, blokada sali obejmująca święto |
| `odpracowanie-w-dniu-wolnym` | `dayOverride` w dniu ustawowo wolnym |

Przypadki można też włączyć dla dowolnego presetu: `--edge-cases`.

## Szum (`--noise`)

Szum jest nakładany na gotowe pliki, więc dane z szumem celowo nie przechodzą walidacji modelu. Służy do testowania importu (#9) i raportu jakości (#11). Rodzaje zmian i ich częstość ustawia się w presecie (`[noise]`):

- `missingField`: usunięte pole;
- `keyTypo`: literówka w nazwie pola (np. `kind` → `kid`);
- `badReference`: odwołanie do nieistniejącego `id`;
- `outlier`: wartość odstająca (0, ujemna, ×10, współrzędne przesunięte o 5°);
- `exactDuplicate` / `nearDuplicate`: ten sam rekord albo jego kopia z innym `id`.

Każda zmiana trafia do `_noise.json`, więc #11 może policzyć, ile z nich wykryła percepcja.

Zdarzenia w trakcie semestru do tych samych danych generuje `krok-events` (#8), opis w [zdarzenia.md](zdarzenia.md).
