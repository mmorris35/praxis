import os
import yaml
from pathlib import Path

_config = None

# The one instruction every Praxis domain sends (core/config/instruction.txt).
# The prompt is exactly: this instruction, the passages, the user's question.
INSTRUCTION_FILE = Path(__file__).resolve().parents[3] / "core" / "config" / "instruction.txt"
SYSTEM_PROMPT = INSTRUCTION_FILE.read_text(encoding="utf-8").strip()


def user_message(question: str, context: str) -> str:
    """The user turn: the retrieved passages, then the user's question verbatim."""
    return f"## Sources\n\n{context}\n\n## Question\n\n{question}"

def _load_config():
    global _config
    if _config is None:
        cfg_path = Path(__file__).parent.parent / "config" / "gateway.yaml"
        with open(cfg_path) as f:
            _config = yaml.safe_load(f)
    return _config

async def chat(question: str, context: str) -> str:
    cfg = _load_config()["llm"]
    user = user_message(question, context)

    anthropic_key = os.environ.get("ANTHROPIC_API_KEY")
    openai_key = os.environ.get("OPENAI_API_KEY")

    if anthropic_key:
        try:
            import anthropic
            client = anthropic.AsyncAnthropic(api_key=anthropic_key)
            resp = await client.messages.create(
                model=cfg["model"],
                max_tokens=cfg["max_tokens"],
                temperature=cfg["temperature"],
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user}],
            )
            return resp.content[0].text
        except ImportError:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=anthropic_key, base_url="https://api.anthropic.com/v1/")
            resp = await client.chat.completions.create(
                model=cfg["model"],
                max_tokens=cfg["max_tokens"],
                temperature=cfg["temperature"],
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user},
                ],
            )
            return resp.choices[0].message.content
    elif openai_key:
        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=openai_key)
        resp = await client.chat.completions.create(
            model=cfg.get("openai_model", "gpt-4o"),
            max_tokens=cfg["max_tokens"],
            temperature=cfg["temperature"],
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user},
            ],
        )
        return resp.choices[0].message.content
    else:
        raise RuntimeError("No API key found. Set ANTHROPIC_API_KEY or OPENAI_API_KEY.")
