"""T5: an unknown provider, or openai_compat without base_url, refuses at startup
and names the problem -- even when hosted-provider API keys are in the environment."""

import importlib
import sys

import pytest

from conftest import BASE_LLM


@pytest.fixture(autouse=True)
def keys_present(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-dummy")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy")


@pytest.mark.parametrize("llm_cfg, names", [
    ({"provider": "llama"}, ["llm.provider", "'llama'"]),
    ({}, ["llm.provider", "None"]),
    ({"provider": "openai_compat"}, ["openai_compat", "base_url"]),
    ({"provider": "openai_compat", "base_url": ""}, ["openai_compat", "base_url"]),
])
def test_t5_check_config_refuses_by_name(llm_cfg, names):
    from gateway import llm
    with pytest.raises(ValueError) as err:
        llm.check_config({**BASE_LLM, **llm_cfg})
    for name in names:
        assert name in str(err.value)


@pytest.mark.parametrize("llm_cfg, name", [
    ({"provider": "llama"}, "llama"),
    ({"provider": "openai_compat"}, "base_url"),
])
def test_t5_gateway_refuses_at_startup(configure, llm_cfg, name):
    configure("default", **llm_cfg)
    sys.modules.pop("gateway.main", None)
    try:
        with pytest.raises(ValueError, match=name):
            importlib.import_module("gateway.main")
    finally:
        sys.modules.pop("gateway.main", None)


def test_t5_valid_providers_pass():
    from gateway import llm
    assert llm.check_config({**BASE_LLM, "provider": "anthropic"}) == "anthropic"
    assert llm.check_config({**BASE_LLM, "provider": "openai"}) == "openai"
    assert llm.check_config({**BASE_LLM, "provider": "openai_compat",
                             "base_url": "http://127.0.0.1:8080/v1"}) == "openai_compat"
