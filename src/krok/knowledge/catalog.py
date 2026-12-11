"""Katalog semantyczny reguł i faktów domenowych. Wagi, parametry i `enabled` są tylko w `Config`."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RuleInfo:
  kind: str
  category: str
  name: str
  description: str
  if_then: str
  entities: tuple[str, ...]
  hint: str
  params: dict[str, str] = field(default_factory=dict)
  config_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class Fact:
  name: str
  text: str
  config_refs: tuple[str, ...] = ()


# --- reguły twarde ---

HARD = {
  "spojnosc-planu": RuleInfo(
    kind="hard", category="spójność danych", name="Spójność planu",
    description="Każdy przydział odwołuje się do istniejących danych i zgadza się z zajęciami, z których pochodzi.",
    if_then="JEŚLI przydział wskazuje nieistniejące zajęcia, grupę, prowadzącego lub salę, ma grupę, liczbę jednostek, "
            "parzystość lub prowadzącego innych niż zajęcia, albo jego id nie ma postaci classId#n lub się powtarza "
            "TO naruszenie",
    entities=("Assignment.id", "Assignment.classId", "Assignment.groupId", "Assignment.lecturerId", "Assignment.roomId",
              "Assignment.units", "Assignment.parity", "Class"),
    hint="Plan musi pasować do danych: każde spotkanie to istniejące zajęcia z tą samą grupą, jednostkami i parzystością."),
  "kolizja-grup": RuleInfo(
    kind="hard", category="kolizje", name="Kolizja grup",
    description="Grupa nie ma dwóch zajęć naraz. Grupa koliduje też ze swoimi przodkami i potomkami w drzewie grup.",
    if_then="JEŚLI dwa spotkania nakładają się w czasie tego samego dnia, w zgodnej parzystości, dla tej samej grupy "
            "albo grup w relacji przodek–potomek TO naruszenie",
    entities=("Group.parentId", "Assignment.groupId", "Assignment.day", "Assignment.start", "Assignment.parity"),
    hint="Lab podgrupy nie może nakładać się na wykład rocznika. Grupy rodzeństwa (L1, L2) mogą mieć zajęcia naraz."),
  "kolizja-prowadzacych": RuleInfo(
    kind="hard", category="kolizje", name="Kolizja prowadzących",
    description="Prowadzący nie ma dwóch zajęć naraz.",
    if_then="JEŚLI dwa spotkania tego samego prowadzącego nakładają się w czasie w zgodnej parzystości TO naruszenie",
    entities=("Assignment.lecturerId", "Assignment.day", "Assignment.start", "Assignment.parity"),
    hint="Zajęcia A i B nie kolidują ze sobą, every koliduje z oboma."),
  "kolizja-sal": RuleInfo(
    kind="hard", category="kolizje", name="Kolizja sal",
    description="W sali odbywają się jedne zajęcia naraz.",
    if_then="JEŚLI dwa spotkania w tej samej sali nakładają się w czasie w zgodnej parzystości TO naruszenie",
    entities=("Assignment.roomId", "Assignment.day", "Assignment.start", "Assignment.parity"),
    hint="Kolizje liczymy z nakładania się przedziałów czasu, nie ze slotów."),
  "przerwa-miedzy-zajeciami": RuleInfo(
    kind="hard", category="czas", name="Przerwa między zajęciami",
    description="Między kolejnymi zajęciami grupy (z hierarchią), prowadzącego i sali jest co najmniej minimalna przerwa.",
    if_then="JEŚLI kolejne zajęcia grupy, prowadzącego lub sali dzieli przerwa krótsza niż "
            "{minBetweenClassesMinutes} min TO naruszenie",
    entities=("Assignment.start", "Assignment.units", "Group.parentId"),
    config_refs=("timeGrid.breaks.minBetweenClassesMinutes", "timeGrid.breaks.overrides"),
    hint="Przerwa = start drugich zajęć minus koniec pierwszych. overrides zmieniają przerwy w podanych godzinach."),
  "czas-przejscia": RuleInfo(
    kind="hard", category="logistyka", name="Czas przejścia",
    description="Przy zmianie budynku przerwa pokrywa minimalną przerwę i czas przejścia pieszo.",
    if_then="JEŚLI kolejne zajęcia planu studenta lub prowadzącego są w różnych budynkach, a przerwa jest krótsza niż "
            "{minBetweenClassesMinutes} min + czas przejścia (odległość × {routeFactor} / {walkingSpeedKmh} km/h) "
            "TO naruszenie",
    entities=("Building.lat", "Building.lon", "Room.buildingId", "Assignment.roomId"),
    config_refs=("timeGrid.breaks.minBetweenClassesMinutes", "walkingSpeedKmh", "routeFactor"),
    hint="Czas przejścia liczymy z odległości w linii prostej między budynkami (macierz z percepcji)."),
  "typ-sali": RuleInfo(
    kind="hard", category="zasoby", name="Typ sali",
    description="Zajęcia odbywają się w sali wymaganego typu (np. laboratorium komputerowe).",
    if_then="JEŚLI typ sali spotkania jest inny niż roomType zajęć TO naruszenie",
    entities=("Room.type", "Class.roomType"),
    config_refs=("roomTypes",),
    hint="Typy sal są w konfiguracji (roomTypes)."),
  "pojemnosc-sali": RuleInfo(
    kind="hard", category="zasoby", name="Pojemność sali",
    description="Sala mieści całą grupę. Zajęcia, dla których żadna sala nie jest dość duża, też są naruszeniem.",
    if_then="JEŚLI pojemność sali spotkania jest mniejsza niż liczebność grupy albo żadna sala wymaganego typu "
            "nie mieści grupy TO naruszenie",
    entities=("Room.capacity", "Group.size", "Class.roomType"),
    hint="Gdy typ-sali jest wyłączona, liczą się wszystkie sale, a nie tylko wymaganego typu."),
  "kompetencja-prowadzacego": RuleInfo(
    kind="hard", category="prowadzący", name="Kompetencja prowadzącego",
    description="Prowadzący ma kompetencję z przedmiotu i należy do puli prowadzących danej formy zajęć.",
    if_then="JEŚLI prowadzący nie ma kompetencji przedmiotu w competences albo jest spoza lecturerPools przedmiotu dla formy "
            "zajęć TO naruszenie",
    entities=("Lecturer.competences", "Subject.competence", "Subject.lecturerPools", "Class.form"),
    hint="Pula prowadzących ogranicza, kto prowadzi wykład, ćwiczenia czy laboratorium z przedmiotu."),
  "dostepnosc-prowadzacego": RuleInfo(
    kind="hard", category="prowadzący", name="Dostępność prowadzącego",
    description="Prowadzący uczy tylko w godzinach, w których jest dostępny.",
    if_then="JEŚLI spotkanie nie mieści się w całości w jednym zakresie dostępności prowadzącego w tym dniu "
            "TO naruszenie",
    entities=("Lecturer.availability", "Assignment.day", "Assignment.start"),
    hint="Dotyczy też prowadzących spoza wydziału, którzy mają ograniczoną dostępność."),
  "blokady-zasobow": RuleInfo(
    kind="hard", category="zasoby", name="Blokady zasobów",
    description="Zajęcia omijają salę, prowadzącego i grupę zablokowanych na cały semestr.",
    if_then="JEŚLI spotkanie używa sali, prowadzącego lub grupy objętych resourceBlock na cały semestr TO naruszenie",
    entities=("ResourceBlock.scope", "Scope.roomIds", "Scope.lecturerIds", "Scope.groupIds"),
    hint="Krótsza blokada nie zmienia tygodniowego planu, tylko oznacza spotkania do przeniesienia."),
  "limit-godzin-prowadzacego": RuleInfo(
    kind="hard", category="obciążenie", name="Limit godzin prowadzącego",
    description="Prowadzący nie przekracza tygodniowego limitu jednostek.",
    if_then="JEŚLI suma jednostek prowadzącego w tygodniu A lub B przekracza maxUnitsWeekly TO naruszenie",
    entities=("Lecturer.maxUnitsWeekly", "Assignment.units", "Assignment.parity"),
    hint="Limit jest w danych prowadzącego, a nie w konfiguracji."),
  "komplet-godzin": RuleInfo(
    kind="hard", category="spójność danych", name="Komplet godzin",
    description="Każde zajęcia mają dokładnie tyle spotkań, ile wymaga program.",
    if_then="JEŚLI liczba przydziałów zajęć różni się od unitsPerWeek / unitsPerMeeting TO naruszenie za każde "
            "brakujące lub nadmiarowe spotkanie",
    entities=("Class.unitsPerWeek", "Class.unitsPerMeeting", "Assignment.classId"),
    hint="Plan częściowy jest niepoprawny przez tę regułę."),
  "godziny-dnia": RuleInfo(
    kind="hard", category="czas", name="Godziny dnia",
    description="Zajęcia są w dniach trybu studiów i w godzinach siatki czasu.",
    if_then="JEŚLI spotkanie jest w dniu spoza dni trybu studiów, zaczyna się przed {dayStart}, kończy po {dayEnd} "
            "albo start nie jest zgodny z krokiem {startStepMinutes} min lub allowedStartTimes TO naruszenie",
    entities=("Program.studyMode", "Assignment.day", "Assignment.start"),
    config_refs=("timeGrid.daysByStudyMode", "timeGrid.dayStart", "timeGrid.dayEnd", "timeGrid.startStepMinutes",
                 "timeGrid.allowedStartTimes"),
    hint="Studia dzienne mają zajęcia pn–pt, zaoczne so–nd."),
  "max-jednostek-dziennie": RuleInfo(
    kind="hard", category="obciążenie", name="Maksimum jednostek dziennie",
    description="Student nie ma za dużo zajęć jednego dnia.",
    if_then="JEŚLI plan studenta ma jednego dnia więcej niż {maxUnits} jednostek TO naruszenie",
    entities=("Assignment.units", "Group.parentId"),
    params={"maxUnits": "największa dzienna liczba jednostek w planie studenta"},
    hint="Plan studenta to zajęcia grupy-liścia i wszystkich jej przodków."),
}


# --- reguły miękkie ---

SOFT = {
  "okienka-studentow": RuleInfo(
    kind="soft", category="komfort studentów", name="Mało okienek",
    description="Studenci mają mało czasu bez zajęć między zajęciami w ciągu dnia.",
    if_then="JEŚLI przerwa między kolejnymi zajęciami planu studenta jest dłuższa niż {toleranceMinutes} min "
            "TO kara {weight} × minuty przerwy",
    entities=("Assignment.day", "Assignment.start", "Group.parentId"),
    params={"toleranceMinutes": "przerwy do tej długości nie są okienkiem"},
    hint="Suma okienek po grupach-liściach i dniach. Cel to średnia na grupę-liść w tygodniu."),
  "najdluzsze-okienko": RuleInfo(
    kind="soft", category="komfort studentów", name="Brak długich okienek",
    description="Studenci nie mają bardzo długich przerw w ciągu dnia.",
    if_then="JEŚLI przerwa między kolejnymi zajęciami planu studenta trwa co najmniej {maxGapMinutes} min "
            "TO kara {weight} za każde takie okienko",
    entities=("Assignment.day", "Assignment.start", "Group.parentId"),
    params={"maxGapMinutes": "od tej długości okienko jest długie"},
    hint="Liczy się dodatkowo do okienka-studentow: jedno długie okienko jest gorsze od kilku krótkich."),
  "przejscia-miedzy-budynkami": RuleInfo(
    kind="soft", category="logistyka", name="Mało przejść",
    description="Studenci i prowadzący rzadko zmieniają budynek między zajęciami.",
    if_then="JEŚLI kolejne zajęcia planu studenta lub prowadzącego są w innym budynku TO kara {weight} "
            "za każde przejście (cel: najwyżej {maxPerDay} dziennie)",
    entities=("Room.buildingId", "Assignment.roomId", "Assignment.lecturerId", "Group.parentId"),
    params={"maxPerDay": "dopuszczalna liczba przejść jednego dnia (statystyka daysOverMaxPerDay)"},
    hint="Twardy wymóg czasu na przejście to osobna reguła czas-przejscia."),
  "budynek-macierzysty": RuleInfo(
    kind="soft", category="logistyka", name="Prowadzący uczy u siebie",
    description="Prowadzący ma zajęcia w swoim budynku macierzystym.",
    if_then="JEŚLI spotkanie jest poza budynkiem macierzystym prowadzącego TO kara {weight} × jednostki spotkania",
    entities=("Lecturer.homeBuildingId", "Room.buildingId", "Assignment.units"),
    hint="Cel to udział jednostek poza budynkiem macierzystym (shareOfUnits)."),
  "rownomierny-rozklad": RuleInfo(
    kind="soft", category="komfort studentów", name="Zajęcia równo w tygodniu",
    description="Zajęcia studenta są rozłożone równo na dni zajęć.",
    if_then="JEŚLI dzienne liczby jednostek grupy-liścia różnią się TO kara {weight} × (największa − najmniejsza) "
            "dzienna liczba jednostek",
    entities=("Assignment.day", "Assignment.units", "Group.parentId"),
    hint="Dni bez zajęć w dniach trybu studiów liczą się jako 0 jednostek."),
  "pozne-zajecia": RuleInfo(
    kind="soft", category="komfort studentów", name="Brak późnych zajęć",
    description="Studenci wskazanych trybów nie mają zajęć późnym wieczorem.",
    if_then="JEŚLI spotkanie grupy z trybu {studyModes} trwa po {after} TO kara {weight} × minuty po {after}",
    entities=("Program.studyMode", "Assignment.start", "Assignment.units"),
    params={"after": "godzina, od której zajęcia są późne", "studyModes": "tryby studiów, których dotyczy reguła"},
    hint="Studia zaoczne domyślnie nie są objęte regułą."),
  "stabilnosc-planu": RuleInfo(
    kind="soft", category="stabilność", name="Przeplanowanie zmienia mało",
    description="Po zdarzeniu nowy plan zmienia jak najmniej przydziałów względem planu bazowego.",
    if_then="JEŚLI przydział ma inny dzień, start, salę lub prowadzącego niż w planie bazowym TO kara {weight} "
            "za każdy zmieniony przydział",
    entities=("Assignment.id", "Assignment.day", "Assignment.start", "Assignment.roomId", "Assignment.lecturerId"),
    hint="Przy pierwszym układaniu nie ma planu bazowego, więc wartość to 0."),
}

RULES: dict[str, RuleInfo] = {**HARD, **SOFT}


# --- fakty domenowe ---

FACTS = {
  "funkcja-celu": Fact(
    "Ocena planu",
    "Plan poprawny nie łamie żadnej włączonej reguły twardej. Jakość planu to suma weight × wartość po włączonych "
    "regułach miękkich: mniej znaczy lepiej."),
  "hierarchia-grup": Fact(
    "Hierarchia grup",
    "Grupy tworzą drzewo: rocznik → grupa wykładowa → ćwiczeniowa → laboratoryjna. Grupa koliduje z przodkami "
    "i potomkami, grupy rodzeństwa mogą mieć zajęcia naraz. Plan studenta to zajęcia grupy-liścia i jej przodków."),
  "siatka-czasu": Fact(
    "Siatka czasu",
    "Zajęcia od {dayStart} do {dayEnd}, start co {startStepMinutes} min. Jednostka trwa {unitMinutes} min, "
    "przerwa w środku zajęć {innerMinutes} min, między zajęciami co najmniej {minBetweenClassesMinutes} min.",
    ("timeGrid.dayStart", "timeGrid.dayEnd", "timeGrid.startStepMinutes", "timeGrid.unitMinutes",
     "timeGrid.breaks.innerMinutes", "timeGrid.breaks.minBetweenClassesMinutes")),
  "tygodnie-ab": Fact(
    "Tygodnie A i B",
    "Zajęcia A i B nie kolidują ze sobą, every koliduje z oboma. Metryki liczymy osobno dla tygodnia A i B, "
    "a ocenia się gorszy."),
  "wyjatki-kalendarza": Fact(
    "Wyjątki kalendarza",
    "Dla każdej daty najpierw dayOverride wybiera dzień planu. Potem holiday lub rector odwołuje spotkanie, "
    "w przeciwnym razie resourceBlock oznacza je do przeniesienia, a bez wyjątków spotkanie się odbywa."),
  "czas-przejscia": Fact(
    "Czas przejścia",
    "Czas przejścia w minutach = odległość budynków w linii prostej (km) × {routeFactor} / {walkingSpeedKmh} km/h × 60.",
    ("routeFactor", "walkingSpeedKmh")),
}
