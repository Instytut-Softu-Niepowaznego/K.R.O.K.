"""Gdzie uczenie (#38) czyta i zapisuje: wagi w konfiguracji (baza, opcjonalnie config.json) i historia ocen."""

import datetime as dt
import json
import os
from pathlib import Path

from sqlalchemy.engine import Connection, Engine

from krok.db.schema import read_document, write_document
from krok.model import Config, RulesSnapshot, dump_json

from .model import Preference

FEEDBACK_SUFFIX = ".feedback.jsonl"


class StoreError(ValueError):
  """Konfiguracja albo plik nie pasują do uczenia."""


def soft_weights(config: Config | RulesSnapshot) -> dict[str, float]:
  """Wagi włączonych reguł miękkich, które uczenie może zmieniać."""
  return {r.id: r.weight for r in config.rules if r.kind == "soft" and r.enabled and r.weight is not None}


def read_config(engine: Engine) -> Config:
  with engine.connect() as conn:
    return Config.model_validate(read_document(conn, "config"))


def _without_weights(snapshot: RulesSnapshot) -> dict:
  """Zasady bez wag i wartości docelowych: od reszty (siatka czasu, przerwy, parametry reguł, prędkość marszu)
  zależą metryki planów, od wag i `target` nie."""
  data = snapshot.model_dump(mode="json")
  for rule in data["rules"]:
    rule.pop("weight", None)
    rule.pop("target", None)
  return data


def check_pool(config: Config, snapshot: RulesSnapshot) -> None:
  """Pula z innymi zasadami niż w bazie ma nieaktualne metryki: uczenie na niej dałoby złe wagi."""
  if _without_weights(RulesSnapshot.from_config(config)) != _without_weights(snapshot):
    raise StoreError("Zasady w bazie (siatka czasu, przerwy, reguły albo ich parametry) są inne niż w puli. "
                     "Zbuduj pulę od nowa (krok-pool) na danych z tą konfiguracją.")


def _round(w: float) -> float:
  return float(f"{w:.4g}")


def _set_weights(config: dict, weights: dict[str, float]) -> dict:
  """Zaokrągla tylko zmienione wagi: wagi reguł pominiętych w uczeniu zostają dokładnie takie jak były."""
  for rule in config["rules"]:
    if rule["id"] in weights and weights[rule["id"]] != rule.get("weight"):
      rule["weight"] = _round(weights[rule["id"]])
  return config


def write_weights(conn: Connection, weights: dict[str, float]) -> None:
  """Zapisuje wagi do dokumentu `config` w bazie (w transakcji wywołującego). Reszta konfiguracji bez zmian."""
  config = _set_weights(read_document(conn, "config"), weights)
  Config.model_validate(config)
  write_document(conn, "config", config)


def prepare_config_file(path: Path, weights: dict[str, float]) -> str:
  """Nowa treść pliku config.json z wagami. Sprawdza plik przed zapisem czegokolwiek, żeby zły plik nie zostawił
  wag zmienionych tylko w bazie. Plik musi mieć każdą uczoną regułę jako włączoną regułę miękką."""
  try:
    config = json.loads(path.read_text(encoding="utf-8"))
    missing = set(weights) - set(soft_weights(Config.model_validate(config)))
    Config.model_validate(_set_weights(config, weights))
  except (OSError, ValueError, KeyError, TypeError) as e:  # UnicodeDecodeError i ValidationError to ValueError
    raise StoreError(f"Nie można zaktualizować {path}: {e}") from e
  if missing:
    raise StoreError(f"{path} nie ma włączonych reguł miękkich: {', '.join(sorted(missing))}. Podaj config.json "
                     "danych zaimportowanych do tej bazy.")
  return dump_json(config)


def replace_file(path: Path, text: str) -> None:
  """Zapis przez plik tymczasowy: przerwany zapis nie zostawia uciętego config.json."""
  tmp = path.with_name(path.name + ".tmp")
  try:
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
  except OSError as e:
    tmp.unlink(missing_ok=True)
    raise StoreError(f"Nie można zapisać {path}: {e}") from e



def feedback_path(db: Path) -> Path:
  """Historia ocen leży obok bazy (`krok.db` → `krok.feedback.jsonl`), a nie w niej: import danych
  (`write_dataset`) czyści całą bazę. Każda baza ma własną historię."""
  return db.with_suffix(FEEDBACK_SUFFIX)


def feedback_lines(prefs: list[Preference], source: str, pool: str) -> str:
  """Oceny jako linie historii. Każda linia ma wektory metryk, więc nie zależy od pliku puli."""
  now = dt.datetime.now().isoformat(timespec="seconds")
  return "".join(json.dumps({"timestamp": now, "source": source, "pool": pool,
                             "better": {"planId": p.better_id, "metrics": p.better},
                             "worse": {"planId": p.worse_id, "metrics": p.worse}}, ensure_ascii=False) + "\n"
                 for p in prefs)


def separator(path: Path) -> str:
  """Nowa linia przed dopisaniem, gdy historia (np. edytowana ręcznie) nie kończy się znakiem nowej linii."""
  if not path.exists() or not path.stat().st_size:
    return ""
  with path.open("rb") as f:
    f.seek(-1, os.SEEK_END)
    return "" if f.read(1) == b"\n" else "\n"


def append_feedback(path: Path, prefs: list[Preference], source: str, pool: str) -> None:
  """Dopisuje oceny do historii."""
  try:
    text = separator(path) + feedback_lines(prefs, source, pool)
    with path.open("a", encoding="utf-8") as f:
      f.write(text)
  except OSError as e:
    raise StoreError(f"Nie można dopisać ocen do {path}: {e}") from e


def read_feedback(path: Path) -> list[Preference]:
  """Cała historia ocen (pusta, gdy pliku nie ma)."""
  if not path.exists():
    return []
  try:
    text = path.read_text(encoding="utf-8")
  except (OSError, UnicodeDecodeError) as e:
    raise StoreError(f"Nie można odczytać historii ocen {path}: {e}") from e
  out = []
  for n, line in enumerate(text.splitlines(), 1):
    if not line.strip():
      continue
    try:
      d = json.loads(line)
      out.append(Preference(d["better"]["metrics"], d["worse"]["metrics"], d["better"]["planId"], d["worse"]["planId"]))
    except (ValueError, KeyError, TypeError) as e:
      raise StoreError(f"{path}, linia {n}: zła ocena ({e})") from e
  return out
