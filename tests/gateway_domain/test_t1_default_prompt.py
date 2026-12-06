"""T1: the default domain's prompt carries no domain, and an answer request sends it."""

import asyncio

import pytest

from conftest import DEFAULT_PROMPT, FakeAnthropic, FakeOpenAI


@pytest.mark.parametrize("provider, fake_cls", [("anthropic", FakeAnthropic), ("openai", FakeOpenAI)])
def test_t1_default_prompt_sent(configure, monkeypatch, provider, fake_cls):
    configure("default", provider=provider)
    from gateway import domain, llm

    domain.get_domain()
    prompt = domain.instruction()
    for word in ("CMMC", "PowerShell", "curl"):
        assert word.lower() not in prompt.lower()
    assert prompt == DEFAULT_PROMPT

    fake = fake_cls()
    monkeypatch.setattr(llm, "_make_client", lambda p, cfg: fake)
    answer = asyncio.run(llm.chat("What does the policy say?", "[Source 1] doc — s1\n\ntext"))

    assert answer == "fake answer"
    assert len(fake.calls) == 1
    sent = fake.calls[0]
    if provider == "anthropic":
        assert sent["system"] == DEFAULT_PROMPT
    else:
        assert sent["messages"][0] == {"role": "system", "content": DEFAULT_PROMPT}
