import math
import os

import requests
import yaml
from pathlib import Path

from . import privacy
from .domain import gateway_config_path, instruction

_config = None

PROVIDERS = ("anthropic", "openai", "openai_compat")
_DEFAULT_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}

# Token estimate for the context budget when the model's tokenizer isn't
# available: llm.chars_per_token, else this.
DEFAULT_CHARS_PER_TOKEN = 3


def _load_config():
    global _config
    if _config is None:
        with open(gateway_config_path()) as f:  # the one resolver (verticals or core), domain.py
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
    if cfg.get("tokenize_url") and provider != "openai_compat":
        raise ValueError(f"llm.tokenize_url is for provider 'openai_compat' only, not {provider!r}")
    cpt = cfg.get("chars_per_token", DEFAULT_CHARS_PER_TOKEN)
    if isinstance(cpt, bool) or not isinstance(cpt, (int, float)) or cpt <= 0:
        raise ValueError(f"llm.chars_per_token must be a positive number, not {cpt!r}")
    return provider


def count_tokens(text: str, cfg: dict = None) -> int:
    """Tokens in text, for the context budget.

    With provider openai_compat and llm.tokenize_url set (llama-server's
    /tokenize), the model's own tokenizer counts. Otherwise it is an estimate:
    len(text) / llm.chars_per_token (default 3), rounded up.
    """
    if cfg is None:
        cfg = _load_config()["llm"]
    url = cfg.get("tokenize_url")
    if url and cfg.get("provider") == "openai_compat":
        return _tokenizer_count(url, text)
    return math.ceil(len(text) / (cfg.get("chars_per_token") or DEFAULT_CHARS_PER_TOKEN))


def _tokenizer_count(url: str, text: str) -> int:
    try:
        resp = requests.post(url, json={"content": text}, timeout=10)
        resp.raise_for_status()
        return len(resp.json()["tokens"])
    except Exception as e:
        raise RuntimeError(f"llm.tokenize_url {url} failed: {type(e).__name__}: {e}") from None


def user_message(question: str, context: str) -> str:
    """The user turn: the retrieved passages, then the user's question verbatim.
    Nothing else goes in: no lessons, refinements, wiki pages or examples."""
    return f"## Sources\n\n{context}\n\n## Question\n\n{question}"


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


async def complete(user: str, system: str = None, max_tokens: int = None) -> str:
    """One request to the configured provider (llm.provider); returns the reply text.
    Every model call in Praxis -- answers and wiki pages -- goes through here."""
    privacy.check_local_only(_load_config())  # a local-only vertical's text never leaves this machine
    cfg = _load_config()["llm"]
    provider = check_config(cfg)
    client = _make_client(provider, cfg)
    max_tokens = max_tokens or cfg["max_tokens"]

    if provider == "anthropic":
        kwargs = {}
        if system:
            kwargs["system"] = system
        resp = await client.messages.create(
            model=cfg["model"],
            max_tokens=max_tokens,
            temperature=cfg["temperature"],
            messages=[{"role": "user", "content": user}],
            **kwargs,
        )
        return resp.content[0].text

    messages = [{"role": "system", "content": system}] if system else []
    messages.append({"role": "user", "content": user})
    resp = await client.chat.completions.create(
        model=cfg["model"],
        max_tokens=max_tokens,
        temperature=cfg["temperature"],
        messages=messages,
    )
    return resp.choices[0].message.content


async def chat(question: str, context: str) -> str:
    """Answer a question from the passages. The prompt is exactly three things:
    the fixed instruction (system), the passages, and the question."""
    return await complete(user_message(question, context), system=instruction())


async def answer(question: str, context: str, n_sources: int) -> tuple[str, int]:
    """THE answer path: the model's full reply, then the citation check (cite.py). Every endpoint answers
    through here; returns (checked answer, sentences dropped)."""
    from .cite import check
    from .domain import get_domain
    reply = await chat(question, context)
    return check(reply, n_sources, get_domain().get("no_citation_message", ""))
