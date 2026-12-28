# Strona z planem (#55)

Planista ogląda plan w przeglądarce jako kalendarz tygodnia. Wybiera jedną grupę, jednego prowadzącego albo jedną salę. Kolor oznacza rodzaj zajęć, a kliknięcie w zajęcia otwiera szczegóły. Pasek nad kalendarzem mówi, czy plan łamie reguły i których celów wygody nie spełnia.

## Uruchomienie

Potrzebny jest Node.js 22 lub nowszy. Stronę buduje się raz i po każdej zmianie w `web/`:

```bash
cd web && npm ci && npm run build && cd ..
uv run krok-web --preset mini-zastepstwa
```

Strona działa pod adresem http://127.0.0.1:8000. Pierwsze otwarcie układa plan, następne pokazują ten sam plan do wyłączenia programu.

Przy pracy nad wyglądem wygodniej uruchomić `uv run krok-web` i w drugim terminalu `cd web && npm run dev`. Strona odświeża się wtedy po każdej zmianie kodu, a dane pobiera z programu na porcie 8000.

## Co widać

- Plan grupy zawiera też zajęcia grup nadrzędnych, bo student chodzi również na wykład i ćwiczenia.
- Gdy plan ma zajęcia co dwa tygodnie, pojawia się przełącznik tygodnia A i B.
- Gdy planu nie da się ułożyć, zamiast kalendarza widać powody.

## Budowa

- `src/krok/api/` udostępnia `GET /api/plan`: wynik układania, wynik sprawdzenia reguł oraz zajęcia, grupy, prowadzących i sale gotowe do pokazania. Godzinę końca zajęć liczy program, a nie strona.
- `web/` to strona w React z biblioteką Mantine. Kalendarz to gotowy `WeekView` z `@mantine/schedule`.

Na razie plan układa próbny program z #52, który radzi sobie tylko z zestawami `mini` i `mini-zastepstwa`. Właściwy program z #53 ma ten sam interfejs, więc strona się nie zmieni.
