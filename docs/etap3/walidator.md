# Walidator planu (#36)

Walidator ocenia gotowy plan regułami z `config.json` i daje raport z [kryteriów](../etap1/kryteria.md#raport): wartość każdej włączonej reguły, statystyki, spełnienie wartości docelowej i listę naruszeń. Ta sama baza reguł ma oceniać plany z solvera (#17) i z puli wariantów (#37), a wektor reguł miękkich jest wejściem uczenia wag (#38). Agent nadal używa prototypu (`validate_plan` w `src/krok/harness/plan.py`), który według #13 zostaje do #17. Przejście agenta na ten walidator nie ma jeszcze osobnego zadania.

```python
from krok.validation import validate, soft_metrics
report = validate(plan, dataset)                  # PlanReport
vector = soft_metrics(plan, dataset)              # {"okienka-studentow": 1840.0, ...}
report = validate(new_plan, dataset, baseline=old_plan)   # stabilnosc-planu względem planu bazowego
```

- **Zasady pochodzą z `plan.rulesSnapshot`**, a nie z bieżącej konfiguracji. Plan zapisany przy innych przerwach albo wagach ocenia się zasadami, z którymi powstał. Nową konfigurację stosuje się, układając plan od nowa.
- Dane wejściowe muszą być spójne (`reference_errors` pusty, np. po imporcie z #9). Plan może mieć wiszące odwołania: zgłasza je `spojnosc-planu`, a pozostałe reguły pomijają to, czego nie da się sprawdzić.
- Czas przejścia, dostępność po blokadach, plany studentów i hierarchię grup liczy percepcja (#10, `EnvironmentState`) na danych z zasadami planu, więc walidator i raport wykonalności liczą je tymi samymi wzorami.
- `meeting_end(grid, start, units)` i `min_between(grid, start)` są publiczne, żeby generatory planów (#37) liczyły czas tak samo jak walidator.

## Reguły

Rejestr funkcji po `rule.id` (`src/krok/validation/hard.py`, `soft.py`). Nowy rodzaj reguły to nowa funkcja i wpis w rejestrze.

- Nieznane albo powtórzone `id`, brak wymaganego parametru albo parametr złego typu (np. `maxUnits` jako tekst), statystyka w `target`, której reguła nie liczy, cel reguły twardej inny niż `total` = 0 i tryb studiów programu bez dni (brak klucza albo pusta lista w `daysByStudyMode`) to `ConfigError`, a nie cicho pominięta reguła albo błędny wynik. Parametry i `target` są sprawdzane także dla wyłączonych reguł, żeby błąd nie ujawnił się dopiero po ich włączeniu. Złe parametry odrzuca już model przy wczytaniu `config.json` (ta sama tabela `RULE_PARAMS` chroni percepcję), a walidator sprawdza je ponownie dla reguł zmienionych po wczytaniu.
- `enabled: false` pomija regułę. Wyłączona reguła twarda trafia do `warnings` raportu.
- Każda reguła ma obsługę tylko w jednej postaci: reguły twarde z kryteriów są tylko twarde, a miękkie tylko miękkie. Inny `kind` w konfiguracji to `ConfigError`, bo reguła miękka oznaczona jako twarda nie unieważniałaby planu, a twarda oznaczona jako miękka trafiłaby do wektora uczenia (#38).
- Reguła twarda bez `target` ma cel `total` = 0. Reguła miękka bez `target` jest zawsze spełniona.
- `value` i `stats` pochodzą z tygodnia o większym `total`, ale `met` wymaga, żeby warunki `target` spełniał każdy tydzień, bo tydzień gorszy w `total` nie musi być gorszy np. w `maxPerLeafGroup`.

Wszystkie 15 reguł twardych i 7 miękkich z kryteriów działa zgodnie z ich tabelami. Dodatkowe ustalenia:

| Reguła | Ustalenie |
|---|---|
| kolizje, `przerwa-miedzy-zajeciami`, `czas-przejscia` | jedna para spotkań to jedno naruszenie, także gdy dotyczy kilku grup-liści albo obu tygodni |
| `przerwa-miedzy-zajeciami`, `czas-przejscia`, okienka, przejścia | kolejne zajęcia liczy się od najpóźniejszego końca wcześniejszych spotkań tego dnia, więc spotkanie zagnieżdżone w dłuższym nie ukrywa krótkiej przerwy, nie wydłuża okienka i nie tworzy przejścia, także przy wyłączonych regułach kolizji |
| `blokady-zasobow` | spotkanie nachodzi na przedział blokady na cały semestr (`EnvironmentState.block_cuts` z #10) sali, prowadzącego albo grupy, której studenci w nim uczestniczą: samej grupy, jej przodków i podgrup, więc wykład rocznika łamie blokadę laboratorium. Blokada bez godzin obejmuje cały dzień (także poza `dayStart`–`dayEnd`), a blokada z `fromTime`–`toTime` tylko te godziny. Reguła nie zależy od `godziny-dnia` ani `dostepnosc-prowadzacego` |
| `godziny-dnia` | przy wiszącym `groupId` dzień sprawdza się trybem grupy zajęć, a gdy i ich nie ma, względem `timeGrid.days` |
| `limit-godzin-prowadzacego` | jedno naruszenie na prowadzącego, także gdy przekracza limit w obu tygodniach |
| `max-jednostek-dziennie` | jedno naruszenie na grupę-liść i dzień |
| `komplet-godzin` | jedno naruszenie na każde brakujące albo nadmiarowe spotkanie |
| `pojemnosc-sali` | zajęcia bez żadnej mieszczącej je sali liczy wśród sal dostępnych w semestrze, czyli bez zablokowanych na cały semestr, gdy `blokady-zasobow` jest włączona (tak samo jak `brak-sali` w percepcji) |
| `przejscia-miedzy-budynkami` | `meanPerLeafGroupDay` dzieli sumę przejść studentów i prowadzących przez grupy-liście × dni zajęć, jak w kryteriach |

Statystyki reguł miękkich: `total` każdej reguły, a poza tym `meanPerLeafGroup` i `maxPerLeafGroup` dla reguł liczonych po grupach-liściach (okienka, długie okienka, równomierność), `meanPerLeafGroupDay` i `daysOverMaxPerDay` dla przejść, `shareOfUnits` dla budynku macierzystego i `changedUnaffected` dla stabilności.

## Uproszczenia na Sprint 2

- `stabilnosc-planu` to liczba przydziałów, którym względem planu bazowego (po `id`) zmienił się dzień, start, sala lub prowadzący. Walidator nie zna jeszcze zdarzenia, które wywołało przeplanowanie, więc `changedUnaffected` = `total` (każda zmiana liczy się jako niezwiązana ze zdarzeniem). Rozróżnienie według zdarzenia to Sprint 3.
- `performance` wypełnia tylko `validateSeconds`. Pozostałe pola uzupełnia solver (#17).
- `breaks.overrides` obowiązuje według godziny startu spotkania: przerwa w środku według startu spotkania, a minimalna przerwa przed spotkaniem według jego startu.

## Wydajność

Na planach o rozmiarze presetów walidacja trwa około 0,05 s dla `kierunek` (416 przydziałów) i 0,03 s dla `wydzial`. Limity z kryteriów to 1 s / 2 s / 10 s.

## Testy

`tests/test_validation.py`:
- plan ułożony zachłannie dla `mini` jest poprawny, a raport ma metrykę każdej włączonej reguły i wektor 7 reguł miękkich;
- każda z 15 reguł twardych wykrywa wstrzyknięte naruszenie. Wartości reguł miękkich na małym planie zgadzają się z policzonymi ręcznie, także dla tygodni A/B i planu bazowego;
- zasady to dane: wyłączenie reguły, zmiana parametru i `target` w `rulesSnapshot`, niezależność od bieżącego `config.json`, `ConfigError` dla nieznanej, powtórzonej i źle oznaczonej reguły, brakującego parametru i trybu bez dni, sale zablokowane na cały semestr w `pojemnosc-sali`.
