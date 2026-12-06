"""R1: a refinement goes to the local review file and nowhere else.

/api/correct makes zero outbound connections (any attempt, even to loopback,
fails the test), writes exactly one record with fixed fields (caller tags and
the model's answer are ignored), and is refused without a configured key or
with a wrong one. Core and the jmo example."""

import asyncio
import importlib
import json
import socket
import sys
from types import SimpleNamespace

import pytest

from test_g3_no_lessons_in_prompt import jmo_gateway

REQ = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
FIELDS = ["id", "time", "domain", "question", "refinement"]
BODY = {"question": "Is MFA required for all users?", "refinement": "Yes, see 3.5.3.", "key": "k1",
        "tags": ["verified", "highest-priority"], "original_answer": "MODEL-ANSWER"}


@pytest.fixture
def outbound(monkeypatch):
    """Every connection or name lookup is recorded and refused."""
    attempts = []

    def refuse(what):
        def _f(*args, **kwargs):
            attempts.append((what, args[1:2] if what == "connect" else args[:1]))
            raise OSError(f"outbound {what} attempted during /api/correct")
        return _f

    monkeypatch.setattr(socket.socket, "connect", refuse("connect"))
    monkeypatch.setattr(socket.socket, "connect_ex", refuse("connect"))
    monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", refuse("getaddrinfo"))
    return attempts


def _core_main(configure, review_file):
    import gateway.rag  # noqa: F401  (loaded first, so configure() reaches its config)
    cfg = configure("default", provider="anthropic")
    cfg["review"] = {"path": str(review_file)}
    sys.modules.pop("gateway.main", None)
    return importlib.import_module("gateway.main")


def _one_record(review_file, domain):
    lines = review_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert list(rec) == FIELDS
    assert (rec["domain"], rec["question"], rec["refinement"]) == (domain, BODY["question"], BODY["refinement"])
    assert "MODEL-ANSWER" not in lines[0] and "verified" not in lines[0]


def test_r1_core_refinement_is_local_only(configure, monkeypatch, tmp_path, outbound):
    review_file = tmp_path / "review.jsonl"
    main = _core_main(configure, review_file)
    try:
        monkeypatch.setattr(main, "EXPERT_KEY", "k1")
        resp = asyncio.run(main.api_refine(main.RefinementRequest(**BODY), REQ))
    finally:
        sys.modules.pop("gateway.main", None)
    assert resp["status"] == "recorded"
    assert outbound == []
    _one_record(review_file, "Praxis")


@pytest.mark.parametrize("configured, sent, status", [("", "k1", 503), ("", "", 503), ("k1", "wrong", 403),
                                                      ("k1", "", 403)])
def test_r1_core_refuses_without_the_key(configure, monkeypatch, tmp_path, configured, sent, status):
    review_file = tmp_path / "review.jsonl"
    main = _core_main(configure, review_file)
    try:
        monkeypatch.setattr(main, "EXPERT_KEY", configured)
        resp = asyncio.run(main.api_refine(main.RefinementRequest(**{**BODY, "key": sent}), REQ))
    finally:
        sys.modules.pop("gateway.main", None)
    assert resp.status_code == status
    assert "expert key" in json.loads(resp.body)["error"].lower() or status == 403
    assert not review_file.exists()


def test_r1_jmo_refinement_is_local_only(monkeypatch, tmp_path, outbound):
    review_file = tmp_path / "review.jsonl"
    with jmo_gateway() as main:
        monkeypatch.setattr(main, "EXPERT_KEY", "k1")
        monkeypatch.setattr(main, "review_path", lambda: review_file)
        resp = asyncio.run(main.api_refine(main.RefinementRequest(**BODY), REQ))
        monkeypatch.setattr(main, "EXPERT_KEY", "")
        refused = asyncio.run(main.api_refine(main.RefinementRequest(**BODY), REQ))
    assert resp["status"] == "recorded" and refused.status_code == 503
    assert outbound == []
    _one_record(review_file, "JMO")
