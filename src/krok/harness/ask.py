"""uv run krok-ask "Których zasobów brakuje na kierunku INF?"
   uv run krok-ask --db data/krok.db          (pytania z wejścia, po jednym w linii)"""

import argparse
import os
import sys
from pathlib import Path

from openai import OpenAIError
from sqlalchemy.exc import SQLAlchemyError

from krok.console import closed_pipe_safe, safe_output
from krok.db import connect, db_path, read_dataset

from .agent import run_agent
from .registry import ASK_TOOLS

SYSTEM = """Jesteś doradcą planisty zajęć na Wydziale Informatyki Politechniki Opolskiej (budynki P1–P6).
Odpowiadasz na pytania o stan otoczenia (sale, prowadzący, budynki, czasy przejść), wykonalność planu,
jakość danych, zdarzenia w semestrze i zasady układania planu.

Które narzędzie:
- braki zasobów, czy plan da się ułożyć, problemy kierunku lub grupy → feasibility_report (contains = np. INF albo id grupy; obejmuje też jej podgrupy i zajęcia),
- sala, prowadzący, czas przejścia, ogólny stan → get_environment_state,
- zmiany w semestrze, zdarzenia → get_recent_events,
- błędy i braki w danych wejściowych, ryzyka → data_quality_report,
- lista zasad i wag → get_rules bez argumentów,
- co oznacza reguła, jej waga i parametry → get_rules z rule_id = id reguły (np. czas-przejscia),
- przerwy, godziny zajęć → get_rules z rule_id = siatka-czasu; tygodnie A/B → tygodnie-ab.
Pytanie o kilka rzeczy: wywołaj narzędzie dla każdej z nich.

Zasady:
- Fakty bierz tylko z narzędzi. Nie zgaduj liczb, id ani nazw. Jeśli narzędzia nie dają odpowiedzi, powiedz to.
- Gdy narzędzie zwróci błąd z podpowiedzią argumentu, od razu wywołaj je ponownie z poprawką. Nie pytaj użytkownika.
- Gdy podanego id nie ma, napisz to wprost. Dane podobnego id możesz podać tylko z wyraźną informacją, którego id dotyczą.
- Nie proponuj dalszych kroków i nie zadawaj pytań, tylko odpowiedz.
- Odpowiadaj krótko, po polsku, z liczbami i id z wyników narzędzi.
/no_think
"""


@closed_pipe_safe
def main(argv: list[str] | None = None) -> int:
  """Punkt wejścia `krok-ask`; zwraca 0, 1 gdy agent nie odpowiedział, 2 bez poprawnej bazy."""
  safe_output()
  p = argparse.ArgumentParser(prog="krok-ask", description="Doradca: pytania o otoczenie, zdarzenia i reguły (K.R.O.K. #13)")
  p.add_argument("question", nargs="*", help="pytanie; bez niego pytania z wejścia, po jednym w linii")
  p.add_argument("--db", type=Path, help="baza po krok-db import/events (domyślnie $KROK_DB albo data/krok.db)")
  args = p.parse_args(argv)

  path = db_path(args.db)
  problem = _check_db(path)
  if problem:
    print(problem, file=sys.stderr)
    return 2

  previous = os.environ.get("KROK_DB")
  os.environ["KROK_DB"] = str(path)  # narzędzia łączą się z bazą przez connect() bez argumentu
  try:
    return _answer([" ".join(args.question)] if args.question else (line.strip() for line in sys.stdin))
  finally:
    if previous is None:
      os.environ.pop("KROK_DB", None)
    else:
      os.environ["KROK_DB"] = previous


def _check_db(path: Path) -> str | None:
  """Opis problemu z bazą albo None. Sprawdzane przed pytaniem modelu, żeby nie palić wywołań LLM na złej bazie."""
  if not path.is_file():
    return f"Brak bazy {path}. Najpierw uruchom: krok-db import <katalog z danymi>"
  engine = connect(path)
  try:
    read_dataset(engine)  # te same tabele i dokumenty, które czytają narzędzia
  except (SQLAlchemyError, ValueError) as e:  # ValueError: ValidationError i zepsuty JSON w dokumencie
    return f"{path} nie jest bazą K.R.O.K. po krok-db import: {type(e).__name__}"
  finally:
    engine.dispose()
  return None


def _answer(questions) -> int:
  code = 0
  for question in questions:
    if not question:
      continue
    try:
      answer = run_agent(SYSTEM, question, tools=ASK_TOOLS)
      if not answer.strip():
        raise RuntimeError("pusta odpowiedź modelu")
      print(answer, flush=True)
    except (RuntimeError, OpenAIError) as e:
      print(f"Agent nie odpowiedział: {e}", file=sys.stderr)
      code = 1
  return code

if __name__ == "__main__":
  sys.exit(main())
