"""Fixtures for the gateway domain/provider tests.

The gateway imports itself as `gateway.*` (run from core/), so core/ goes on
sys.path. No test may reach the network: only loopback connections are allowed.
"""

import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
if str(CORE) not in sys.path:
    sys.path.insert(0, str(CORE))

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
BASE_LLM = {"model": "test-model", "temperature": 0.1, "max_tokens": 200}
DEFAULT_PROMPT = ("Answer only from the passages given. End every sentence with the number of the passage it "
                  "comes from, in square brackets, for example [2]. If the passages don't contain the answer, say so.")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    real_getaddrinfo = socket.getaddrinfo
    real_connect = socket.socket.connect

    def guarded_getaddrinfo(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        if name not in LOOPBACK:
            raise OSError(f"network blocked in tests: {name}")
        return real_getaddrinfo(host, *args, **kwargs)

    def guarded_connect(self, address):
        if isinstance(address, tuple) and address[0] not in LOOPBACK:
            raise OSError(f"network blocked in tests: {address[0]}")
        return real_connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("AMP_AGENT", raising=False)
    monkeypatch.delenv("PRAXIS_VERTICAL", raising=False)  # a developer's shell must not pick the vertical


def _reset(cfg):
    import gateway.domain as domain
    import gateway.llm as llm
    domain._config, domain._active, llm._config = cfg, None, cfg
    rag = sys.modules.get("gateway.rag")
    if rag is not None:
        rag._config = cfg


@pytest.fixture
def configure():
    """configure(domain, **llm_overrides) -> the gateway config now in effect."""
    def _set(domain="default", **llm):
        cfg = {
            "domain": domain,
            "rag": {"collection": "kb", "top_k": 12, "chroma_path": "./data/chroma"},
            "llm": {**BASE_LLM, **llm},
        }
        _reset(cfg)
        return cfg
    yield _set
    _reset(None)


class FakeAnthropic:
    """Stands in for anthropic.AsyncAnthropic; records each messages.create call.
    replies: the texts of successive calls, in order; `text` answers every call after they run out."""
    def __init__(self, text="fake answer", replies=None):
        self.calls = []
        self.replies = list(replies or [])
        outer = self

        class _Messages:
            async def create(self, **kwargs):
                outer.calls.append(kwargs)
                reply = outer.replies.pop(0) if outer.replies else text
                return type("R", (), {"content": [type("B", (), {"text": reply})()]})()

        self.messages = _Messages()


class FakeOpenAI:
    """Stands in for openai.AsyncOpenAI; records each chat.completions.create call. replies: as FakeAnthropic."""
    def __init__(self, text="fake answer", replies=None):
        self.calls = []
        self.replies = list(replies or [])
        outer = self

        class _Completions:
            async def create(self, **kwargs):
                outer.calls.append(kwargs)
                msg = type("M", (), {"content": outer.replies.pop(0) if outer.replies else text})()
                return type("R", (), {"choices": [type("C", (), {"message": msg})()]})()

        self.chat = type("Chat", (), {"completions": _Completions()})()
