"""T10: one model path. The wiki generator calls the gateway's llm provider code
(llm.provider from config), never a vendor SDK directly, and nothing in core/
outside gateway/llm.py constructs an Anthropic client or names an Ollama URL."""

import subprocess
import sys

import pytest

from conftest import BASE_LLM, ROOT, FakeAnthropic, FakeOpenAI


@pytest.fixture
def core_llm():
    """Configure the core.gateway.* modules (the import root the wiki uses)."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import core.gateway.domain as domain
    import core.gateway.llm as llm
    saved = (domain._config, domain._active, llm._config)

    def _set(**llm_cfg):
        cfg = {"domain": "default", "llm": {**BASE_LLM, **llm_cfg}}
        domain._config, domain._active, llm._config = cfg, None, cfg
        return llm

    yield _set
    domain._config, domain._active, llm._config = saved


@pytest.mark.parametrize("provider, fake_cls, extra", [
    ("anthropic", FakeAnthropic, {}),
    ("openai_compat", FakeOpenAI, {"base_url": "http://127.0.0.1:9/v1"}),
])
def test_t10_wiki_page_uses_configured_provider(core_llm, monkeypatch, provider, fake_cls, extra):
    llm = core_llm(provider=provider, **extra)
    fake = fake_cls(text="# Page\n\nDistilled.")
    seen = []
    monkeypatch.setattr(llm, "_make_client", lambda p, cfg: seen.append(p) or fake)

    from core.wiki.generator import WikiGenerator
    from core.wiki.models import ConceptCluster, WikiConfig

    cluster = ConceptCluster(concept_name="Access Control", slug="access-control", chunk_ids=["c1"],
                             chunks=[{"id": "c1", "text": "MFA is required.", "source": "s1"}],
                             layer_sources=["foundation"])
    page = WikiGenerator(WikiConfig(chroma_path="/nonexistent")).generate_page(cluster)

    assert page.content == "# Page\n\nDistilled."
    assert seen == [provider] and len(fake.calls) == 1
    sent = fake.calls[0]
    assert sent["model"] == BASE_LLM["model"]
    user = sent["messages"][-1]
    assert user["role"] == "user" and "MFA is required." in user["content"]


def test_t10_no_direct_vendor_client_in_core():
    out = subprocess.run(
        ["grep", "-rn", "--exclude-dir=__pycache__", r"anthropic.Anthropic\|AsyncAnthropic\|ollama_url", "core/"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert out.returncode in (0, 1), out.stderr
    files = {line.split(":", 1)[0].replace("core//", "core/") for line in out.stdout.splitlines()}
    assert files == {"core/gateway/llm.py"}
