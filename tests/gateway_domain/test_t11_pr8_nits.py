"""T11: PR #8 follow-ups. `domain:` is required and refused by name at startup
(gateway and MCP server). The passages heading is fixed ("Sources") and a
profile that sets prompt text (system_prompt, context_header) is refused."""

import asyncio
import importlib
import sys

import pytest

from conftest import ROOT, FakeAnthropic


def test_t11_missing_domain_refused_by_name(configure):
    cfg = configure("default", provider="anthropic")
    del cfg["domain"]
    from gateway import domain
    with pytest.raises(ValueError, match="domain"):
        domain.get_domain()


def test_t11_gateway_refuses_without_domain(configure):
    cfg = configure("default", provider="anthropic")
    cfg["domain"] = None
    sys.modules.pop("gateway.main", None)
    try:
        with pytest.raises(ValueError, match="domain is not set"):
            importlib.import_module("gateway.main")
    finally:
        sys.modules.pop("gateway.main", None)


def test_t11_mcp_server_refuses_without_domain(monkeypatch):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from click.testing import CliRunner
    import core.gateway.domain as domain
    from core.mcp.cli import mcp

    monkeypatch.setattr(domain, "_config", {"rag": {"collection": "kb"}})
    monkeypatch.setattr(domain, "_active", None)
    result = CliRunner().invoke(mcp, ["stdio"])
    assert isinstance(result.exception, ValueError)
    assert "domain is not set" in str(result.exception)


@pytest.mark.parametrize("domain_id", ["default", "cmmc"])
def test_t11_passages_heading_is_fixed(configure, monkeypatch, domain_id):
    configure(domain_id, provider="anthropic")
    from gateway import llm
    fake = FakeAnthropic()
    monkeypatch.setattr(llm, "_make_client", lambda p, cfg: fake)
    asyncio.run(llm.chat("Q?", "[Source 1] doc"))
    assert fake.calls[0]["messages"][0]["content"] == "## Sources\n\n[Source 1] doc\n\n## Question\n\nQ?"


@pytest.mark.parametrize("field", ["system_prompt", "context_header"])
def test_t11_profile_prompt_text_refused_by_name(tmp_path, monkeypatch, field):
    import yaml
    import gateway.domain as domain

    base = yaml.safe_load((domain.DOMAINS_DIR / "default.yaml").read_text())
    (tmp_path / "chatty.yaml").write_text(yaml.safe_dump({**base, field: "You are an expert."}))
    monkeypatch.setattr(domain, "DOMAINS_DIR", tmp_path)
    with pytest.raises(ValueError, match=field):
        domain.load_domain("chatty")
