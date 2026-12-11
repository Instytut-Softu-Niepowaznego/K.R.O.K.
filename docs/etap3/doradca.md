# Doradca: stan otoczenia i wiedza jako narzędzia agenta (#13)

Agent LLM odpowiada na pytania planisty o otoczenie, zdarzenia w semestrze i zasady układania. Fakty bierze tylko z narzędzi, które czytają bazę (#9) i liczą percepcję (#10, #11) przy każdym wywołaniu, więc odpowiedź zawsze uwzględnia zastosowane zdarzenia.

```bash
uv run krok-db import data/generated/kierunek && uv run krok-db events data/generated/kierunek/events.jsonl
uv run krok-ask "Których zasobów brakuje na kierunku INF?"
uv run krok-ask --db data/krok.db < pytania.txt     # pytania z wejścia, po jednym w linii
```

Kod wyjścia: `0` = odpowiedzi na wszystkie pytania, `1` = agent nie odpowiedział (limit kroków, błąd LLM), `2` = brak bazy. Model i adres serwera ustawia `.env` (`LLM_MODEL`, `LLM_BASE_URL`), jak w prototypie planowania.

## Narzędzia

| Narzędzie | Argumenty | Wynik |
|---|---|---|
| `get_environment_state` | brak | podsumowanie: liczby zasobów, budynki, siatka czasu, sale wg typu z największą pojemnością, najdłuższe przejście, blokady na cały semestr, werdykt wykonalności |
| | `from_building`, `to_building` | czas przejścia w minutach |
| | `lecturer_id` / `room_id` | kompetencje, budynek macierzysty, limit i dostępność prowadzącego / budynek, typ, pojemność i dostępność sali (po blokadach) |
| `feasibility_report` | `code`, `contains`, `limit` | werdykt, liczby problemów wg kodu, pierwsze problemy (filtr po kodzie albo tekście, np. `INF`), najbardziej obciążone sale i kompetencje, najciaśniejsza grupa |
| `data_quality_report` | brak | problemy z importu i odrzucone zdarzenia wg kategorii z przykładem, przyczyny niewykonalności, ryzyka z ograniczeń percepcji |
| `get_recent_events` | `limit`, `status`, `type` | liczby zdarzeń wg statusu i typu, ostatnie zdarzenia z dziennika z treścią i powodem odrzucenia |
| `get_rules` | brak / `rule_id` | reguły twarde, miękkie z wagami, przerwy, prędkość marszu / jedna reguła z parametrami i wartością docelową |

Wyniki są zagregowane i skrócone (lista do `limit`, długie teksty ucięte), bo lokalny model ma mały kontekst. Każdy wynik na danych kierunku mieści się w 2500 znakach. Zamiast osobnych narzędzi do czasu przejść, dostępności i wyjaśniania reguł są opcjonalne filtry, więc model ma do wyboru tylko 5 opisów. Złe id daje błąd z podpowiedzią najbliższych id, żeby model mógł poprawić wywołanie.

`get_rules` czyta reguły z konfiguracji w bazie, czyli z danych, a nie ze stałych w kodzie. Opisy semantyczne reguł (IF–THEN, wyjaśnienie dla LLM) dojdą z katalogu wiedzy w #35.

## Zestawy narzędzi

`run_agent(..., tools=...)` dostaje nazwy narzędzi z rejestru widocznych dla modelu. Wywołanie spoza zestawu wraca do modelu jako `Nieznane narzędzie`. Doradca (`ASK_TOOLS`) nie ma `save_plan` ani `validate_plan`, więc nie zmieni planu. Prototyp planowania (`krok`, `PLAN_TOOLS`) zostaje na `get_data`, `validate_plan` i `save_plan` z widokiem `legacy_view` do #17.
