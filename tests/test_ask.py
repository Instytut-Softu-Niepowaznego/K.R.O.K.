import json

from krok.db import apply_events, connect, import_dir, read_dataset
from krok.events import generate_events
from krok.generator import generate, load_preset, write
from krok.harness.ask import main
from krok.harness.registry import ASK_TOOLS
from krok.perception import analyze
from fake_llm import call, text

# Mały model lokalny ma krótki kontekst: wynik narzędzia na danych całego kierunku musi się w nim zmieścić.
MAX_RESULT_CHARS = 2500


def test_advisor_answers_from_database_after_events(tmp_path, monkeypatch, llm, capsys):
  """`krok-ask` daje modelowi tylko narzędzia doradcy, a ich krótkie wyniki zgadzają się z bazą po zdarzeniach."""
  preset = load_preset("kierunek")
  preset.noise.enabled = False
  result = generate(preset, 1)
  write(result, tmp_path / "src")
  stream = generate_events(result.dataset, preset, 1)
  monkeypatch.setenv("KROK_DB", "unused")  # main() ustawia KROK_DB, monkeypatch przywróci ją po teście
  engine = connect(tmp_path / "krok.db", create=True)
  try:
    import_dir(tmp_path / "src", engine)
    stats = apply_events(engine, stream.lines)
    ds = read_dataset(engine)
  finally:
    engine.dispose()
  soft = next(r for r in ds.config.rules if r.kind == "soft")
  lecturer, room = ds.lecturers[0], ds.rooms[0]

  client = llm(
    call("get_environment_state", {}),
    call("get_environment_state", {"lecturer_id": lecturer.id, "room_id": room.id, "from_building": "P1", "to_building": "P2"}),
    call("feasibility_report", {"limit": 3}),
    call("data_quality_report", {}),
    call("get_recent_events", {"status": "rejected"}),
    call("get_rules", {"rule_id": soft.id}),
    call("get_rules", {"rule_id": soft.id + "x"}),
    call("save_plan", {"lessons": []}),
    text("odpowiedź"),
  )
  assert main(["--db", str(tmp_path / "krok.db"), "co", "się", "zmieniło?"]) == 0
  assert capsys.readouterr().out.rstrip().endswith("odpowiedź")

  assert [t["function"]["name"] for t in client.tools] == list(ASK_TOOLS)
  results = client.tool_results()
  assert all(len(json.dumps(r, ensure_ascii=False)) <= MAX_RESULT_CHARS for r in results)
  summary, details, feasibility, quality, events, rule, typo, plan = results
  _, report = analyze(ds)

  assert summary["result"]["counts"] == report.counts
  assert details["result"]["lecturer"]["competences"] == lecturer.competences
  assert details["result"]["room"]["capacity"] == room.capacity and details["result"]["travelMinutes"] > 0
  assert (feasibility["result"]["verdict"], feasibility["result"]["errors"]) == (report.verdict, report.errors)
  assert quality["result"]["events"]["byStatus"] == {k: v for k, v in stats.items() if v}
  assert events["result"]["matching"] == stats["rejected"] > 0
  assert all(e["status"] == "rejected" and e["message"] for e in events["result"]["events"])
  assert rule["result"]["weight"] == soft.weight
  assert soft.id in typo["error"]  # literówka w id daje podpowiedź zamiast pustego wyniku
  assert plan == {"error": "Nieznane narzędzie: save_plan"}
