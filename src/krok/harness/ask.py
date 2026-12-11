"""uv run krok-ask "Których zasobów brakuje na kierunku INF?"
   uv run krok-ask --db data/krok.db          (pytania z wejścia, po jednym w linii)"""

import argparse
import os
import sys
from pathlib import Path

from openai import OpenAIError

from krok.console import closed_pipe_safe, safe_output
from krok.db import db_path

from .agent import run_agent
from .registry import ASK_TOOLS

SYSTEM = """Jesteś doradcą planisty zajęć na Wydziale Informatyki Politechniki Opolskiej (budynki P1–P6).
Odpowiadasz na pytania o stan otoczenia (sale, prowadzący, budynki, czasy przejść), wykonalność planu,
jakość danych, zdarzenia w semestrze i zasady układania planu.

Zasady:
- Fakty bierz tylko z narzędzi. Nie zgaduj liczb, id ani nazw. Jeśli narzędzia nie dają odpowiedzi, powiedz to.
- Najpierw wywołaj narzędzie, które odpowiada na pytanie. Id zasobu sprawdź w podsumowaniu albo raporcie.
- Gdy narzędzie zwróci błąd z podpowiedzią id, popraw argument i spróbuj ponownie.
- Odpowiadaj krótko, po polsku, z liczbami i id z wyników narzędzi.
/no_think
"""


@closed_pipe_safe
def main(argv: list[str] | None = None) -> int:
  """Punkt wejścia `krok-ask`; zwraca 0, 1 gdy agent nie odpowiedział, 2 bez bazy."""
  safe_output()
  p = argparse.ArgumentParser(prog="krok-ask", description="Doradca: pytania o otoczenie, zdarzenia i reguły (K.R.O.K. #13)")
  p.add_argument("question", nargs="*", help="pytanie; bez niego pytania z wejścia, po jednym w linii")
  p.add_argument("--db", type=Path, help="baza po krok-db import/events (domyślnie $KROK_DB albo data/krok.db)")
  args = p.parse_args(argv)

  path = db_path(args.db)
  if not path.exists():
    print(f"Brak bazy {path}. Najpierw uruchom: krok-db import <katalog z danymi>", file=sys.stderr)
    return 2
  os.environ["KROK_DB"] = str(path)  # narzędzia łączą się z bazą przez connect() bez argumentu

  questions = [" ".join(args.question)] if args.question else (line.strip() for line in sys.stdin)
  code = 0
  for question in questions:
    if not question:
      continue
    try:
      print(run_agent(SYSTEM, question, tools=ASK_TOOLS), flush=True)
    except (RuntimeError, OpenAIError) as e:
      print(f"Agent nie odpowiedział: {e}", file=sys.stderr)
      code = 1
  return code


if __name__ == "__main__":
  sys.exit(main())
