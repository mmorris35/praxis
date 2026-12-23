"""M8: one cite retry. When the citation check drops every sentence of a non-empty reply, llm.answer asks the model
once more, in the same conversation, with the one instruction restated; the second reply's check is final. Configured
per vertical as llm.cite_retry (0 or 1, default 0), OFF in every committed vertical. One answer path (llm.answer), one
instruction (no new prompt text), one model-call function (complete), so local_only holds for the retry too."""

import asyncio
import importlib
import logging
import sys
import uuid

import pytest
import yaml

from conftest import BASE_LLM, DEFAULT_PROMPT, ROOT, FakeAnthropic, FakeOpenAI, _reset
from test_p2_citation import REQ, OnePassage

UNCITED = "Accounts lock after five failed sign-ins. Sessions time out after fifteen idle minutes."
CITED = "Accounts lock after five failed sign-ins [1]."
QUESTION = "When do accounts lock?"
NO_CITE = "Not in the library."


def _answer(configure, monkeypatch, replies, fake_cls=FakeAnthropic, **llm_cfg):
    """llm.answer on the default domain with a scripted model; returns (result tuple, fake)."""
    from gateway import llm
    configure("default", provider="openai" if fake_cls is FakeOpenAI else "anthropic", **llm_cfg)
    fake = fake_cls(replies=replies)
    monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)
    monkeypatch.setattr(llm, "instruction", lambda: DEFAULT_PROMPT)
    return asyncio.run(llm.answer(QUESTION, "[Source 1] policy", 1)), fake


def _main(configure, monkeypatch, replies, **llm_cfg):
    """gateway.main fresh on the default domain, one retrieved passage, a scripted anthropic model."""
    import gateway.rag  # noqa: F401
    configure("default", provider="anthropic", **llm_cfg)
    sys.modules.pop("gateway.main", None)
    main = importlib.import_module("gateway.main")
    import gateway.rag as rag
    from gateway import llm
    fake = FakeAnthropic(replies=replies)
    monkeypatch.setattr(rag, "_get_collection", lambda name=None: OnePassage())
    monkeypatch.setattr(rag, "_rerank", lambda q, chunks, k: chunks[:k])
    monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)
    main._fake = fake
    return main


@pytest.fixture
def cleanup():
    yield
    sys.modules.pop("gateway.main", None)
    _reset(None)


# --- 1: one answer path; both endpoints get the retry ---

def test_m8_both_endpoints_return_the_retried_answer(configure, monkeypatch, cleanup):
    main = _main(configure, monkeypatch, [UNCITED, CITED, UNCITED, CITED], cite_retry=1)
    out = asyncio.run(main.api_chat(main.ChatRequest(message=QUESTION), REQ))
    assert out["response"] == CITED and out["cite_retried"] is True
    req = main.CompletionRequest(messages=[main.CompletionMessage(role="user", content=QUESTION)])
    out2 = asyncio.run(main.openai_compat(req, REQ))
    assert out2["choices"][0]["message"]["content"] == CITED
    assert len(main._fake.calls) == 4  # two calls per endpoint, through the one answer path


# --- 2: the trigger is exact ---

def test_m8_retry_only_when_nothing_kept_and_something_dropped(configure, monkeypatch):
    # all dropped: exactly 2 calls, the second reply's check is the answer
    (text, dropped, retried, dropped_first), fake = _answer(configure, monkeypatch, [UNCITED, CITED], cite_retry=1)
    assert (text, dropped, retried, dropped_first) == (CITED, 0, True, 2) and len(fake.calls) == 2
    # one kept of three: no retry, 1 call
    partly = f"{CITED} Sessions time out when idle. Logs are kept a year. Review access quarterly."
    (text, dropped, retried, dropped_first), fake = _answer(configure, monkeypatch, [partly, CITED], cite_retry=1)
    assert (text, dropped, retried, dropped_first) == (CITED, 3, False, 3) and len(fake.calls) == 1
    # an empty reply: nothing kept, nothing dropped, no retry, 1 call
    (text, dropped, retried, dropped_first), fake = _answer(configure, monkeypatch, ["", CITED], cite_retry=1)
    assert (dropped, retried, dropped_first) == (0, False, 0) and len(fake.calls) == 1
    # headings and blank lines only: nothing dropped either, no retry
    (text, dropped, retried, _), fake = _answer(configure, monkeypatch, ["## Answer\n\n", CITED], cite_retry=1)
    assert (dropped, retried) == (0, False) and len(fake.calls) == 1


# --- 3: at most one retry ---

def test_m8_a_model_that_never_cites_is_asked_exactly_twice(configure, monkeypatch):
    from gateway.cite import DEFAULT_NO_CITATION
    (text, dropped, retried, dropped_first), fake = _answer(configure, monkeypatch, [UNCITED, "Lockout is five."],
                                                            cite_retry=1)
    assert (text, dropped, retried, dropped_first) == (DEFAULT_NO_CITATION, 1, True, 2) and len(fake.calls) == 2


# --- 4: no new prompt text; the first call is unchanged ---

@pytest.mark.parametrize("fake_cls", [FakeAnthropic, FakeOpenAI])
def test_m8_retry_conversation_is_the_same_instruction_restated(configure, monkeypatch, fake_cls):
    from gateway.llm import user_message
    _, fake = _answer(configure, monkeypatch, [UNCITED, CITED], fake_cls=fake_cls, cite_retry=1)
    first, second = fake.calls
    user = user_message(QUESTION, "[Source 1] policy")
    if fake_cls is FakeAnthropic:
        assert first["system"] == DEFAULT_PROMPT and first["messages"] == [{"role": "user", "content": user}]
        assert second["system"] == DEFAULT_PROMPT
        turns = second["messages"]
    else:
        assert first["messages"] == [{"role": "system", "content": DEFAULT_PROMPT}, {"role": "user", "content": user}]
        assert second["messages"][0] == {"role": "system", "content": DEFAULT_PROMPT}
        turns = second["messages"][1:]
    assert turns == [{"role": "user", "content": user},
                     {"role": "assistant", "content": UNCITED},
                     {"role": "user", "content": DEFAULT_PROMPT}]
    # the same model, temperature and max_tokens both times; the first call's shape is the G4 snapshot's
    assert {k: first[k] for k in ("model", "temperature", "max_tokens")} == \
           {k: second[k] for k in ("model", "temperature", "max_tokens")}


# --- 5: config is data ---

def test_m8_cite_retry_absent_means_no_retry(configure, monkeypatch):
    from gateway.cite import DEFAULT_NO_CITATION
    (text, dropped, retried, dropped_first), fake = _answer(configure, monkeypatch, [UNCITED, CITED])
    assert (text, dropped, retried, dropped_first) == (DEFAULT_NO_CITATION, 2, False, 2) and len(fake.calls) == 1
    (text, dropped, retried, _), fake = _answer(configure, monkeypatch, [UNCITED, CITED], cite_retry=0)
    assert (text, retried) == (DEFAULT_NO_CITATION, False) and len(fake.calls) == 1


@pytest.mark.parametrize("value", [2, -1, True, False, "1", 1.0, None, [1]])
def test_m8_cite_retry_values_other_than_0_and_1_are_refused_by_name(value):
    from gateway import llm
    with pytest.raises(ValueError, match="llm.cite_retry must be 0 or 1") as err:
        llm.check_config({**BASE_LLM, "provider": "anthropic", "cite_retry": value})
    assert repr(value) in str(err.value)
    assert llm.check_config({**BASE_LLM, "provider": "anthropic", "cite_retry": 1}) == "anthropic"
    assert llm.check_config({**BASE_LLM, "provider": "anthropic", "cite_retry": 0}) == "anthropic"


def test_m8_bad_cite_retry_stops_the_gateway_at_startup(configure):
    configure("default", provider="anthropic", cite_retry=2)
    sys.modules.pop("gateway.main", None)
    try:
        with pytest.raises(ValueError, match="llm.cite_retry"):
            importlib.import_module("gateway.main")
    finally:
        sys.modules.pop("gateway.main", None)


def test_m8_no_committed_vertical_turns_the_retry_on():
    """Data: every vertical's gateway.yaml lacks llm.cite_retry or sets 0, so behaviour is unchanged everywhere
    until a separate data change turns it on."""
    files = sorted((ROOT / "verticals").glob("*/gateway.yaml"))
    assert len(files) >= 3
    for gw in files:
        assert yaml.safe_load(gw.read_text())["llm"].get("cite_retry", 0) == 0, gw


# --- 6: local_only holds on the retry call ---

def test_m8_local_only_is_checked_on_the_retry_call(monkeypatch):
    from gateway import llm
    from gateway.privacy import PrivacyError
    from test_m5_med_private import med_cfg
    cfg = med_cfg()
    cfg["llm"]["cite_retry"] = 1
    _reset(cfg)
    fake = FakeOpenAI(replies=[UNCITED, CITED])
    real_create = fake.chat.completions.create

    async def create_then_move_the_model(**kwargs):
        cfg["llm"]["base_url"] = "http://100.64.0.1:8080/v1"  # between the calls: the model is no longer local
        return await real_create(**kwargs)

    monkeypatch.setattr(fake.chat.completions, "create", create_then_move_the_model)
    monkeypatch.setattr(llm, "_make_client", lambda p, c: fake)
    try:
        with pytest.raises(PrivacyError, match="llm.base_url must be http"):
            asyncio.run(llm.answer(QUESTION, "[Source 1] policy", 1))
    finally:
        _reset(None)
    assert len(fake.calls) == 1  # the first call ran; the retry was refused before it reached the model


# --- 7: logging, counts only ---

def test_m8_cite_log_counts_only_on_a_retried_ask(configure, monkeypatch, caplog, cleanup):
    marker = f"MARK{uuid.uuid4().hex}"
    first = f"Accounts lock after five failed sign-ins {marker}. Sessions time out when idle {marker}."
    second = f"Accounts lock after five failed sign-ins {marker} [1]."
    main = _main(configure, monkeypatch, [first, second], cite_retry=1)
    main.LOG_REQUEST_TEXT = False
    caplog.set_level(logging.DEBUG)
    out = asyncio.run(main.api_chat(main.ChatRequest(message=QUESTION), REQ))
    assert out["response"] == second
    cite_lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("CITE ")]
    assert cite_lines == ["CITE path=/api/chat sources=1 dropped=0 retried=1 dropped_first=2 rewrites=0 rewrite_failed=0"]
    logged = [r.getMessage() for r in caplog.records]
    logged += [p.read_text(errors="replace") for p in main.LOG_DIR.rglob("*") if p.is_file()]
    assert not any(marker in line for line in logged)


# --- 8: the response field; cited_refs from the final answer only ---

def test_m8_api_chat_reports_the_retry_and_cites_the_final_answer(configure, monkeypatch, cleanup):
    first = "Accounts lock after five failed sign-ins [2]. Sessions time out when idle [2]."  # only 1 passage: all dropped
    main = _main(configure, monkeypatch, [first, CITED], cite_retry=1)
    out = asyncio.run(main.api_chat(main.ChatRequest(message=QUESTION), REQ))
    assert (out["response"], out["cite_retried"], out["uncited_dropped"], out["cited_refs"]) == (CITED, True, 0, [1])
    main2 = _main(configure, monkeypatch, [CITED], cite_retry=1)
    out = asyncio.run(main2.api_chat(main2.ChatRequest(message=QUESTION), REQ))
    assert (out["response"], out["cite_retried"], out["uncited_dropped"], out["cited_refs"]) == (CITED, False, 0, [1])
