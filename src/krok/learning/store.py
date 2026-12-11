"""Gdzie uczenie (#38) czyta i zapisuje: wagi w konfiguracji (baza, opcjonalnie config.json) i historia ocen."""

import datetime as dt
import json
from pathlib import Path

from sqlalchemy.engine import Engine

from krok.db.schema import read_document, write_document
from krok.model import Config, RulesSnapshot, dump_json

from .model import Preference

FEEDBACK_FILE = "feedback.jsonl"


class StoreError(ValueError):
  """Konfiguracja albo plik nie pasują do uczenia."""


def soft_weights(config: Config | RulesSnapshot) -> dict[str, float]:
  """Wagi włączonych reguł miękkich, które uczenie może zmieniać."""
  return {r.id: r.weight for r in config.rules if r.kind == "soft" and r.enabled and r.weight is not None}


def read_config(engine: Engine) -> Config:
  with engine.connect() as conn:
    return Config.model_validate(read_document(conn, "config"))


def check_pool(config: Config, snapshot: RulesSnapshot) -> None:
  """Metryki puli zależą od parametrów reguł, ale nie od wag. Inne parametry albo zestaw reguł = pula nieaktualna."""
  def shape(rules):
    return {r.id: (r.kind, r.enabled, r.params, r.target) for r in rules if r.kind == "soft"}
  if shape(config.rules) != shape(snapshot.rules):
    raise StoreError("Reguły miękkie w bazie mają inne parametry niż w puli. Zbuduj pulę od nowa (krok-pool) "
                     "na danych z tą konfiguracją.")


def _round(w: float) -> float:
  return float(f"{w:.4g}")


def _set_weights(config: dict, weights: dict[str, float]) -> dict:
  for rule in config["rules"]:
    if rule["id"] in weights:
      rule["weight"] = _round(weights[rule["id"]])
  return config


def write_weights(engine: Engine, weights: dict[str, float]) -> None:
  """Zapisuje wagi do dokumentu `config` w bazie. Reszta konfiguracji zostaje bez zmian."""
  with engine.begin() as conn:
    config = _set_weights(read_document(conn, "config"), weights)
    Config.model_validate(config)
    write_document(conn, "config", config)


def write_config_file(path: Path, weights: dict[str, float]) -> None:
  """Zapisuje wagi do pliku config.json (np. źródła danych przed ponownym importem)."""
  try:
    config = json.loads(path.read_text(encoding="utf-8"))
    Config.model_validate(_set_weights(config, weights))
  except (OSError, ValueError, KeyError, TypeError) as e:
    raise StoreError(f"Nie można zaktualizować {path}: {e}") from e
  path.write_text(dump_json(config), encoding="utf-8")


def feedback_path(db: Path) -> Path:
  """Historia ocen leży obok bazy, a nie w niej: import danych (`write_dataset`) czyści całą bazę."""
  return db.with_name(FEEDBACK_FILE)


def append_feedback(path: Path, prefs: list[Preference], source: str, pool: str) -> None:
  """Dopisuje oceny do historii. Każda linia ma wektory metryk, więc nie zależy od pliku puli."""
  now = dt.datetime.now().isoformat(timespec="seconds")
  path.parent.mkdir(parents=True, exist_ok=True)
  with path.open("a", encoding="utf-8") as f:
    for p in prefs:
      f.write(json.dumps({"timestamp": now, "source": source, "pool": pool,
                          "better": {"planId": p.better_id, "metrics": p.better},
                          "worse": {"planId": p.worse_id, "metrics": p.worse}}, ensure_ascii=False) + "\n")


def read_feedback(path: Path) -> list[Preference]:
  """Cała historia ocen (pusta, gdy pliku nie ma)."""
  if not path.exists():
    return []
  out = []
  for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
    if not line.strip():
      continue
    try:
      d = json.loads(line)
      out.append(Preference(d["better"]["metrics"], d["worse"]["metrics"], d["better"]["planId"], d["worse"]["planId"]))
    except (ValueError, KeyError, TypeError) as e:
      raise StoreError(f"{path}, linia {n}: zła ocena ({e})") from e
  return out
