import json
import sys
import time
from collections.abc import Iterable
from .llm import client, EXTRA, MODEL, REASONING
from .registry import definitions, run_tool

MAX_STEPS = 20

def run_agent(system: str, user_prompt: str, finish_tool: str | None = None, max_nudges: int = 3,
              tools: Iterable[str] | None = None) -> str:
  """Pętla agenta. Jeśli podano finish_tool, agent nie może skończyć, dopóki to narzędzie nie zadziała bez błędu.
  `tools` to nazwy narzędzi z rejestru widocznych dla modelu (domyślnie wszystkie); inne kończą się błędem."""
  if REASONING:  # /no_think w prompcie wyłączałby myślenie w modelach Qwen
    system = system.replace("/no_think", "").rstrip() + "\n"
  messages = [
    {"role": "system", "content": system},
    {"role": "user", "content": user_prompt}
  ]

  tools = tuple(tools) if tools is not None else None
  schemas = definitions(tools)
  finished = finish_tool is None
  nudges = 0

  for step in range(MAX_STEPS):
    print(f"[{step}] model myśli...", file=sys.stderr, flush=True)
    t = time.time()
    response = client.chat.completions.create(model=MODEL, messages=messages, tools=schemas, **EXTRA)
    print(f"[{step}] odpowiedź po {time.time() - t:.0f}s", file=sys.stderr, flush=True)
    msg = response.choices[0].message
    messages.append(msg.model_dump(exclude_none=True))

    if not msg.tool_calls:
      if finished:
        return msg.content or ""
      if nudges >= max_nudges:
        raise RuntimeError(f"Agent skończył bez {finish_tool} mimo {max_nudges} ponagleń. Ostatnia odpowiedź: {msg.content}")
      nudges += 1
      print(f"[{step}] model skończył bez {finish_tool}, ponaglam ({nudges}/{max_nudges})", file=sys.stderr, flush=True)
      messages.append({"role": "user", "content":
        f"Zadanie nie jest skończone: {finish_tool} nie zadziałało jeszcze bez błędu. "
        "Nie zadawaj pytań. Popraw wszystkie błędy z walidacji i kontynuuj."})
      continue

    for call in msg.tool_calls:
      name = call.function.name

      try: 
        args = json.loads(call.function.arguments or "{}")
        result = run_tool(name, args, tools)
      except json.JSONDecodeError as e:
        result = {"error": f"Argumenty to nie jest poprawny JSON: {e}"}

      if name == finish_tool and "error" not in result:
        finished = True

      print(f"[{step}] {name}({call.function.arguments[:80]}...) -> {str(result)[:300]}", file=sys.stderr, flush=True)
      messages.append({
        "role": "tool",
        "tool_call_id": call.id,
        "content": json.dumps(result, ensure_ascii=False), 
      })

  raise RuntimeError(f"Agent nie skończył w {MAX_STEPS} krokach")