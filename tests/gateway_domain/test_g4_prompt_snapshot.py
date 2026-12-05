"""G4: prompt snapshot. For every domain profile, the full prompt sent to the
model for a fixed question equals fixtures/prompt_snapshot.txt: the fixed
instruction, then the passages (each with its recorded source and URL), then
the question verbatim. Any new text in the prompt shows up as a diff here.

To accept an intended change, regenerate the snapshot with
    PRAXIS_UPDATE_SNAPSHOT=1 python -m pytest tests/gateway_domain/test_g4_prompt_snapshot.py
and review the diff."""

import asyncio
import importlib
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import DEFAULT_PROMPT, FakeAnthropic, FakeOpenAI

SNAPSHOT = Path(__file__).parent / "fixtures" / "prompt_snapshot.txt"
DOMAINS = sorted(p.stem for p in (Path(__file__).resolve().parents[2] / "core" / "config" / "domains").glob("*.yaml"))
QUESTION = "Which accounts must be limited, and how do I list them?"
CHUNKS = [
    {"id": "800-171_3.1.1", "text": "Limit system access to authorized users, processes acting on behalf of "
     "authorized users, and devices (including other systems).", "source": "800-171", "section": "3.1.1",
     "control_id": "3.1.1", "control_title": "Account Management",
     "source_url": "https://github.com/example/praxis/blob/0123abc/examples/cmmc-buddy/data/structured/800-171-rev3.json"},
    {"id": "azure-cli_list_0", "text": "az ad user list --query \"[].userPrincipalName\"", "source": "azure-cli",
     "section": "", "control_id": "", "control_title": "", "file": "docs-ref-conceptual/list-users.md",
     "source_url": "https://github.com/MicrosoftDocs/azure-docs-cli/blob/4567def/docs-ref-conceptual/list-users.md"},
]


def render(system, user):
    return f"[system]\n{system}\n[user]\n{user}\n"


@pytest.mark.parametrize("domain_id", DOMAINS)
@pytest.mark.parametrize("provider, fake_cls", [("anthropic", FakeAnthropic), ("openai", FakeOpenAI)])
def test_g4_prompt_snapshot(configure, monkeypatch, domain_id, provider, fake_cls):
    import gateway.rag  # noqa: F401  (loaded first, so configure() reaches its config)
    configure(domain_id, provider=provider)
    sys.modules.pop("gateway.main", None)
    main = importlib.import_module("gateway.main")
    from gateway import llm
    from gateway.rag import format_context

    fake = fake_cls()
    monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)
    monkeypatch.setattr(main, "retrieve", lambda q: [dict(c) for c in CHUNKS])
    req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    try:
        asyncio.run(main.api_chat(main.ChatRequest(message=QUESTION), req))
    finally:
        sys.modules.pop("gateway.main", None)

    sent = fake.calls[0]
    if provider == "anthropic":
        system, messages = sent["system"], sent["messages"]
    else:
        (sys_msg, *messages) = sent["messages"]
        assert sys_msg["role"] == "system"
        system = sys_msg["content"]
    assert len(messages) == 1 and messages[0]["role"] == "user"
    user = messages[0]["content"]

    # Exactly three things: the instruction, the passages, the question.
    assert system == DEFAULT_PROMPT
    assert user == f"## Sources\n\n{format_context(CHUNKS)}\n\n## Question\n\n{QUESTION}"
    for c in CHUNKS:
        assert c["source_url"] in user

    rendered = render(system, user)
    if os.environ.get("PRAXIS_UPDATE_SNAPSHOT"):
        SNAPSHOT.write_text(rendered, encoding="utf-8")
    assert rendered == SNAPSHOT.read_text(encoding="utf-8")
