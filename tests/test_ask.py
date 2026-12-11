import json

from krok.db import apply_events, connect, import_dir, read_dataset
from krok.events import generate_events
from krok.generator import generate, load_preset, write
from krok.harness.ask import main
from krok.harness.registry import ASK_TOOLS
from krok.model import ResourceBlock
from krok.perception import analyze
from fake_llm import call, text

# Mały model lokalny ma krótki kontekst: wynik narzędzia na danych całego kierunku musi się w nim zmieścić.
MAX_RESULT_CHARS = 2500


def test_advisor_answers_from_database_after_events(tmp_path, llm, capsys):
  """`krok-ask` daje modelowi tylko narzędzia doradcy, a ich krótkie wyniki zgadzają się z bazą po zdarzeniach,
  także na danych z szumem i przy największych limitach."""
  preset = load_preset("kierunek")
  preset.noise.enabled = True
  result = generate(preset, 1)
  write(result, tmp_path / "src")
  stream = generate_events(result.dataset, preset, 1)
  engine = connect(tmp_path / "krok.db", create=True)
  try:
    import_dir(tmp_path / "src", engine)
    stats = apply_events(engine, stream.lines)
    ds = read_dataset(engine)
  finally:
    engine.dispose()
  # Katalog i plik, który nie jest bazą K.R.O.K., kończą się kodem 2, zanim agent zapyta model (atrapa no_llm by to wykryła).
  (tmp_path / "zla.db").write_bytes(b"nie baza")
  for wrong in (tmp_path, tmp_path / "zla.db"):
    assert main(["--db", str(wrong), "pytanie"]) == 2
  soft = next(r for r in ds.config.rules if r.kind == "soft")
  lecturer = ds.lecturers[0]
  # Sala z blokadą krótszą niż semestr (np. remont ze zdarzenia): tygodniowa dostępność jej nie pokazuje, blokady tak.
  room = next(r for r in ds.rooms for e in ds.calendar.exceptions
              if isinstance(e, ResourceBlock) and e.scope.room_ids and r.id in e.scope.room_ids)

  client = llm(
    call("get_environment_state", {}),
    call("get_environment_state", {"lecturer_id": lecturer.id, "room_id": room.id.lower(), "from_building": "P1",
                                   "to_building": "P2"}),
    call("get_environment_state", {"room": room.id}),
    call("feasibility_report", {"limit": 20}),
    call("feasibility_report", {"contains": "INF"}),
    call("data_quality_report", {}),
    call("get_recent_events", {"status": "rejected", "limit": 6}),
    call("get_rules", {}),
    call("get_rules", {"rule_id": soft.id}),
    call("get_rules", {"rule_id": soft.id + "x"}),
    call("get_rules", {"rule_id": "siatka-czasu"}),
    call("save_plan", {"lessons": []}),
    text("odpowiedź"),
  )
  assert main(["--db", str(tmp_path / "krok.db"), "co", "się", "zmieniło?"]) == 0
  assert capsys.readouterr().out == "odpowiedź\n"  # postęp agenta idzie na stderr

  assert [t["function"]["name"] for t in client.tools] == list(ASK_TOOLS)
  results = client.tool_results()
  assert all(len(json.dumps(r, ensure_ascii=False)) <= MAX_RESULT_CHARS for r in results)
  summary, details, wrong_arg, feasibility, by_field, quality, events, rules, rule, typo, fact, plan = results
  _, report = analyze(ds)

  assert summary["result"]["counts"] == report.counts
  assert details["result"]["lecturer"]["competences"] == lecturer.competences
  assert details["result"]["room"]["capacity"] == room.capacity and details["result"]["travelMinutes"] > 0
  assert details["result"]["room"]["blocks"]["total"] > 0
  assert "room" in wrong_arg["error"]  # nieznany argument to błąd, a nie cicho zwrócone podsumowanie
  assert (feasibility["result"]["verdict"], feasibility["result"]["errors"]) == (report.verdict, report.errors)
  inf = [p for p in report.problems if "inf" in " ".join([p.message, *p.class_ids, *p.ids]).lower()]
  assert by_field["result"]["matching"] == len(inf) > 0
  assert all("inf" in (p["message"] + " ".join(p.get("matchedIds", []))).lower() for p in by_field["result"]["problems"])
  assert quality["result"]["events"]["byStatus"] == {k: v for k, v in stats.items() if v}
  assert quality["result"]["import"]["issues"] > 0
  assert events["result"]["matching"] == stats["rejected"] > len(events["result"]["events"]) == 6
  assert all(e["status"] == "rejected" and e["message"] for e in events["result"]["events"])
  # Opis z bazy wiedzy (#35) z wartościami z bazy, nie z pliku: waga i parametry w postaci JEŚLI–TO.
  assert rule["result"]["weight"] == soft.weight and rule["result"]["description"]
  assert rule["result"]["ifThen"].startswith("JEŚLI") and f"kara {soft.weight:g} ×" in rule["result"]["ifThen"]
  assert ds.config.time_grid.day_start in fact["result"]["fact"]
  assert fact["result"]["breaks"] == ds.config.time_grid.breaks.model_dump(mode="json", by_alias=True, exclude_none=True)
  assert {r["id"]: r["weight"] for r in rules["result"]["soft"]} == {r.id: r.weight for r in ds.config.rules if r.kind == "soft"}
  assert soft.id in typo["error"]  # literówka w id daje podpowiedź zamiast pustego wyniku
  assert plan == {"error": "Nieznane narzędzie: save_plan"}
