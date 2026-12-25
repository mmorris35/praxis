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
# llm.cite_retry: 1 = when the citation check drops every sentence of a reply, ask once more (answer()); 0 (default) = never.
CITE_RETRY_VALUES = (0, 1)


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
    retry = cfg.get("cite_retry", 0)
    if isinstance(retry, bool) or not isinstance(retry, int) or retry not in CITE_RETRY_VALUES:
        raise ValueError(f"llm.cite_retry must be 0 or 1, not {retry!r}")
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


async def complete(user: str, system: str = None, max_tokens: int = None, history: list = None) -> str:
    """One request to the configured provider (llm.provider); returns the reply text.
    Every model call in Praxis -- answers, search-query rewrites (rewrite.py) and wiki pages -- goes through here.
    history: the earlier turns of the same conversation ({"role": "user" | "assistant", "content": ...}), sent
    before `user` as the model's conversation; None (the usual case) sends `user` alone."""
    privacy.check_local_only(_load_config())  # a local-only vertical's text never leaves this machine
    cfg = _load_config()["llm"]
    provider = check_config(cfg)
    client = _make_client(provider, cfg)
    max_tokens = max_tokens or cfg["max_tokens"]
    turns = [*(history or []), {"role": "user", "content": user}]

    if provider == "anthropic":
        kwargs = {}
        if system:
            kwargs["system"] = system
        resp = await client.messages.create(
            model=cfg["model"],
            max_tokens=max_tokens,
            temperature=cfg["temperature"],
            messages=turns,
            **kwargs,
        )
        return resp.content[0].text

    messages = [{"role": "system", "content": system}] if system else []
    messages.extend(turns)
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


async def answer(question: str, context: str, n_sources: int) -> tuple[str, int, bool, int]:
    """THE answer path: the model's full reply, then the citation check (cite.py). Every endpoint answers
    through here; returns (checked answer, sentences dropped from it, whether a retry ran, sentences dropped
    from the first reply).

    llm.cite_retry 1: when the check keeps nothing of a non-empty reply (every sentence dropped), the model is
    asked once more, in the same conversation, with the one instruction restated as the next user turn; the
    second reply's check is final. The retry is a model call through complete(), so local_only holds for it too.
    llm.cite_retry 0 (default): the first check is final."""
    from .cite import DEFAULT_NO_CITATION, check
    from .domain import get_domain
    no_citation = get_domain().get("no_citation_message", "")
    reply = await chat(question, context)   # the first ask: the one builder of the three-thing prompt
    checked, dropped = check(reply, n_sources, no_citation, context=context)
    dropped_first, retried = dropped, False
    kept_nothing = checked == (no_citation or DEFAULT_NO_CITATION)
    if _load_config()["llm"].get("cite_retry", 0) == 1 and kept_nothing and dropped >= 1:
        retried = True
        system = instruction()
        history = [{"role": "user", "content": user_message(question, context)}, {"role": "assistant", "content": reply}]
        reply = await complete(system, system=system, history=history)
        checked, dropped = check(reply, n_sources, no_citation, context=context)
    return checked, dropped, retried, dropped_first
