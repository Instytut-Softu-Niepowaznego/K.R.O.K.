"""Atrapa klienta LLM: odtwarza zapisane odpowiedzi modelu i pamięta, co agent mu wysłał."""

import json
from types import SimpleNamespace

from openai.types.chat import ChatCompletionMessage
from openai.types.chat.chat_completion_message_function_tool_call import (
  ChatCompletionMessageFunctionToolCall as ToolCall,
  Function,
)


def text(content):
  """Odpowiedź modelu samym tekstem."""
  return ChatCompletionMessage(role="assistant", content=content)


def call(name, arguments):
  """Odpowiedź modelu z wywołaniem narzędzia; arguments to dict albo surowy tekst."""
  raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
  return ChatCompletionMessage(role="assistant", tool_calls=[
    ToolCall(id="call-1", type="function", function=Function(name=name, arguments=raw)),
  ])


class FakeClient:
  """Odtwarza zapisane odpowiedzi modelu i pamięć wysłanych wiadomości."""

  def __init__(self, replies):
    """Zapamiętuje kolejne odpowiedzi modelu."""
    self.replies = iter(replies)
    self.calls = 0
    self.messages = []
    self.tools = []
    self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

  def create(self, model, messages, tools, **_):  # **_: np. extra_body przy LLM_REASONING z .env
    """Zwraca następną odpowiedź i zapamiętuje wysłane wiadomości i narzędzia."""
    self.calls += 1
    self.messages = messages
    self.tools = tools
    return SimpleNamespace(choices=[SimpleNamespace(message=next(self.replies))])

  def tool_results(self):
    """Wyniki narzędzi wysłane do modelu w ostatnim wywołaniu."""
    return [json.loads(m["content"]) for m in self.messages if m["role"] == "tool"]

  def nudges(self):
    """Ponaglenia agenta, czyli wiadomości użytkownika po pierwszej."""
    return [m for m in self.messages if m["role"] == "user"][1:]
