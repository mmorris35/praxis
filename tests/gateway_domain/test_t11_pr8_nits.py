"""T11: PR #8 follow-ups. `domain:` is required and refused by name at startup
(gateway and MCP server); the passages heading in the user message comes from
the profile's context_header (default "Sources")."""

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


@pytest.mark.parametrize("domain_id, header", [("default", "Sources"), ("cmmc", "Guideline Excerpts")])
def test_t11_context_header_from_profile(configure, monkeypatch, domain_id, header):
    configure(domain_id, provider="anthropic")
    from gateway import llm
    fake = FakeAnthropic()
    monkeypatch.setattr(llm, "_make_client", lambda p, cfg: fake)
    asyncio.run(llm.chat("Q?", "[Source 1] doc"))
    assert fake.calls[0]["messages"][0]["content"] == f"## {header}\n\n[Source 1] doc\n\n## Question\n\nQ?"


def test_t11_context_header_defaults_to_sources(tmp_path, monkeypatch):
    import yaml
    import gateway.domain as domain

    base = yaml.safe_load((domain.DOMAINS_DIR / "default.yaml").read_text())
    base.pop("context_header", None)
    (tmp_path / "plain.yaml").write_text(yaml.safe_dump(base))
    monkeypatch.setattr(domain, "DOMAINS_DIR", tmp_path)
    assert domain.load_domain("plain")["context_header"] == "Sources"
