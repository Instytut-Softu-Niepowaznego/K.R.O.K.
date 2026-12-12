# Doradca: stan otoczenia i wiedza jako narzędzia agenta (#13)

Agent LLM odpowiada na pytania planisty o otoczenie, zdarzenia w semestrze i zasady układania. Fakty bierze tylko z narzędzi, które czytają bazę (#9) i liczą percepcję (#10, #11) przy każdym wywołaniu, więc odpowiedź zawsze uwzględnia zastosowane zdarzenia.

```bash
uv run krok-db import data/generated/kierunek && uv run krok-db events data/generated/kierunek/events.jsonl
uv run krok-ask "Których zasobów brakuje na kierunku INF?"
uv run krok-ask --db data/krok.db < pytania.txt     # pytania z wejścia, po jednym w linii
```

Odpowiedzi idą na stdout, postęp agenta (kroki, wywołania narzędzi) na stderr. Kod wyjścia: `0` = odpowiedzi na wszystkie pytania, `1` = agent nie odpowiedział (limit kroków, błąd LLM, pusta odpowiedź), `2` = brak bazy albo plik, który nie jest bazą po `krok-db import`, np. bez tabeli albo z zepsutym dokumentem (sprawdzane przed pierwszym pytaniem do modelu). Model i adres serwera ustawia `.env` (`LLM_MODEL`, `LLM_BASE_URL`, `LLM_API_KEY`), jak w prototypie planowania. `LLM_REASONING=1` włącza myślenie modelu przed odpowiedzią (OpenRouter, parametr `reasoning`).

Do demo: `qwen/qwen4-35b-a3b` przez OpenRouter odpowiada poprawnie na pytania z demo w 4–6 s, także z myśleniem, za ułamek centa na pytanie. Lokalny `qwen3:4b` na GTX 970 odpowiada poprawnie, ale 4–6 min na pytanie.

## Narzędzia

| Narzędzie | Argumenty | Wynik |
|---|---|---|
| `get_environment_state` | brak | podsumowanie: liczby zasobów, budynki, siatka czasu, sale wg typu z największą pojemnością, najdłuższe przejście, liczba sal i prowadzących bez żadnego okna w tygodniu, werdykt wykonalności |
| | `from_building`, `to_building` | czas przejścia w minutach |
| | `lecturer_id` / `room_id` | kompetencje, budynek macierzysty i limit prowadzącego / budynek, typ i pojemność sali; tygodniowa dostępność po blokadach na cały semestr (`unavailableWholeSemester`, gdy nie zostało żadne okno) i lista blokad z datami, godzinami i powodem (remont, delegacja), także krótszych niż semestr |
| `feasibility_report` | `code`, `contains`, `limit` | werdykt, liczby problemów wg kodu, pierwsze problemy (filtr po kodzie albo tekście, np. `INF`; id grupy obejmuje też jej podgrupy i zajęcia; gdy tekst pasuje tylko do id spoza opisu, problem ma `matchedIds`), najbardziej obciążone typy sal (typ bez żadnej sali na górze) i kompetencje, najciaśniejsza grupa (grupa bez żadnego czasu na górze) |
| `data_quality_report` | brak | problemy z importu i problematyczne linie strumienia (odrzucone, duplikaty, spóźnione) wg kategorii z przykładem, przyczyny niewykonalności, ryzyka z ograniczeń percepcji L1–L6 |
| `get_recent_events` | `limit`, `status`, `type` | liczby zdarzeń wg statusu, zastosowane zdarzenia wg typu, ostatnie zdarzenia z dziennika z treścią i powodem odrzucenia |
| `get_rules` | brak / `rule_id` | włączone i wyłączone reguły twarde z nazwami, miękkie z wagami, funkcja celu, lista faktów domenowych / jedna reguła: opis, postać JEŚLI–TO z aktualnymi wartościami, waga, parametry ze znaczeniem i wartość docelowa, albo treść faktu (np. `siatka-czasu` z przerwami i ich wyjątkami, np. krótszą przerwą po 16:00) |

Wyniki są zagregowane i skrócone, bo lokalny model ma mały kontekst: `limit` ma górną granicę (20 problemów, 6 zdarzeń, a lista problemów także łączny limit znaków), a długie komunikaty i treści zdarzeń są ucinane. Każdy wynik na danych kierunku z szumem, także przy największym `limit`, mieści się w 2500 znakach (pilnuje tego test). Zamiast osobnych narzędzi do czasu przejść, dostępności i wyjaśniania reguł są opcjonalne filtry, więc model ma do wyboru tylko 5 opisów. Id nie rozróżnia wielkości liter (`p1` = `P1`). Złe id daje błąd z podpowiedzią najbliższych id, a nieznany argument (np. `room` zamiast `room_id`) błąd z jego nazwą, żeby model poprawił wywołanie, zamiast dostać cicho inną odpowiedź. Opis sali i prowadzącego zawiera id, a prompt każe napisać wprost, gdy podanego id nie ma, więc odpowiedź o podobnej sali nie udaje odpowiedzi o tej, o którą pytano.

`get_rules` czyta reguły z konfiguracji w bazie, czyli z danych, a nie ze stałych w kodzie, i łączy je z katalogiem wiedzy z #35 (`krok.knowledge`, [reprezentacja wiedzy](reprezentacja-wiedzy.md)). Katalog ma tylko stałe opisy, więc po zmianie wagi albo parametru w bazie odpowiedź od razu pokazuje nową wartość, także w postaci JEŚLI–TO.

## Zestawy narzędzi

`run_agent(..., tools=...)` dostaje nazwy narzędzi z rejestru widocznych dla modelu. Wywołanie spoza zestawu wraca do modelu jako `Nieznane narzędzie`. Doradca (`ASK_TOOLS`) nie ma `save_plan` ani `validate_plan`, więc nie zmieni planu. Prototyp planowania (`krok`, `PLAN_TOOLS`) zostaje na `get_data`, `validate_plan` i `save_plan` z widokiem `legacy_view` do #17.
