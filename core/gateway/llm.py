import os
import yaml
from pathlib import Path

from .domain import get_domain

_config = None

PROVIDERS = ("anthropic", "openai", "openai_compat")
_DEFAULT_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}

# Rough, conservative token estimate for the context budget (no tokenizer needed).
CHARS_PER_TOKEN = 3


def _load_config():
    global _config
    if _config is None:
        cfg_path = Path(__file__).parent.parent / "config" / "gateway.yaml"
        with open(cfg_path) as f:
            _config = yaml.safe_load(f)
    return _config


def check_config(cfg: dict = None) -> str:
    """Validate the llm section; return the provider. Raises ValueError naming the problem."""
    if cfg is None:
        cfg = _load_config()["llm"]
    provider = cfg.get("provider")
    if provider not in PROVIDERS:
        raise ValueError(f"llm.provider {provider!r} is not supported; use one of: {', '.join(PROVIDERS)}")
    if provider == "openai_compat" and not cfg.get("base_url"):
        raise ValueError("llm.provider 'openai_compat' needs llm.base_url (e.g. http://127.0.0.1:8080/v1)")
    return provider


def estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


def user_message(question: str, context: str) -> str:
    return f"## Guideline Excerpts\n\n{context}\n\n## Question\n\n{question}"


def _api_key(provider: str, cfg: dict) -> str:
    env = cfg.get("api_key_env") or _DEFAULT_KEY_ENV.get(provider)
    key = os.environ.get(env) if env else None
    if key:
        return key
    if provider == "openai_compat":
        # Local servers often need no key. Pass a placeholder so the client
        # never falls back to OPENAI_API_KEY and sends it to base_url.
        return "no-key"
    raise RuntimeError(f"llm.provider {provider!r} needs an API key in ${env}")


def _make_client(provider: str, cfg: dict):
    key = _api_key(provider, cfg)
    if provider == "anthropic":
        import anthropic
        return anthropic.AsyncAnthropic(api_key=key)
    from openai import AsyncOpenAI
    return AsyncOpenAI(api_key=key, base_url=cfg.get("base_url"))


async def chat(question: str, context: str) -> str:
    cfg = _load_config()["llm"]
    provider = check_config(cfg)
    system_prompt = get_domain()["system_prompt"]
    message = user_message(question, context)
    client = _make_client(provider, cfg)

    if provider == "anthropic":
        resp = await client.messages.create(
            model=cfg["model"],
            max_tokens=cfg["max_tokens"],
            temperature=cfg["temperature"],
            system=system_prompt,
            messages=[{"role": "user", "content": message}],
        )
        return resp.content[0].text

    resp = await client.chat.completions.create(
        model=cfg["model"],
        max_tokens=cfg["max_tokens"],
        temperature=cfg["temperature"],
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": message},
        ],
    )
    return resp.choices[0].message.content
