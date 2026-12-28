import argparse
import sys
from pathlib import Path

import uvicorn

from krok.console import safe_output
from krok.generator import PresetError, generate, load_preset

from .app import create_app

PAGES = Path(__file__).parents[3] / "web" / "dist"


def main(argv: list[str] | None = None) -> int:
  safe_output()
  p = argparse.ArgumentParser(prog="krok-web", description="Strona z planem zajęć")
  p.add_argument("--preset", default="mini", help="zestaw danych: mini albo mini-zastepstwa")
  p.add_argument("--port", type=int, default=8000)
  args = p.parse_args(argv)
  try:
    ds = generate(load_preset(args.preset)).dataset
  except PresetError as e:
    print(e, file=sys.stderr)
    return 2
  built = (PAGES / "index.html").is_file()
  if not built:
    print("Strona nie jest zbudowana, działa tylko API. Zbuduj ją: cd web && npm ci && npm run build", file=sys.stderr)
  uvicorn.run(create_app(ds, PAGES if built else None), host="127.0.0.1", port=args.port)
  return 0
