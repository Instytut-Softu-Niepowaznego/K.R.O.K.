import os
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

client = OpenAI(
  base_url=os.getenv("LLM_BASE_URL", "http://localhost:11434/v1"),
  api_key=os.getenv("LLM_API_KEY", "local"),
)

MODEL = os.getenv("LLM_MODEL", "qwen3:8b")

# LLM_REASONING=1: model myśli przed odpowiedzią (OpenRouter: parametr `reasoning`). Na OpenRouter z qwen4-35b-a3b
# kosztuje to ok. 1 s na pytanie, a model sam dobiera dodatkowe wywołania narzędzi, gdy pytanie tego wymaga.
REASONING = os.getenv("LLM_REASONING", "").strip().lower() in ("1", "true", "on", "yes")
EXTRA = {"extra_body": {"reasoning": {"enabled": True}}} if REASONING else {}