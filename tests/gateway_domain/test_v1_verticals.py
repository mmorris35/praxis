"""V1: a vertical is data. PRAXIS_VERTICAL selects verticals/<id>/; unset keeps core/config/gateway.yaml.
The gateway.yaml path is decided in one place (domain.gateway_config_path)."""

import csv
import subprocess

import pytest
import yaml

from conftest import ROOT


def test_v1_unset_uses_core_config():
    from gateway import domain
    assert domain.gateway_config_path() == domain.CONFIG_DIR / "gateway.yaml"


def test_v1_jmo_selects_vertical_files(monkeypatch):
    from gateway import domain
    monkeypatch.setenv("PRAXIS_VERTICAL", "jmo")
    path = domain.gateway_config_path()
    assert path == ROOT / "verticals" / "jmo" / "gateway.yaml"
    cfg = yaml.safe_load(path.read_text())
    assert cfg["domain"] == "jmo" and cfg["rag"]["collection"] == "jmo-guidelines"
    profile = domain.load_domain("jmo")
    assert profile["name"] == "JMO" and profile["exact_id"] == []
    assert profile["expert_key_env"] == "JMO_EXPERT_KEY" and cfg["llm"]["provider"] == "anthropic"


def test_v1_other_domain_still_from_core(monkeypatch):
    from gateway import domain
    monkeypatch.setenv("PRAXIS_VERTICAL", "jmo")
    assert domain.load_domain("default")["name"] == "Praxis"


def test_v1_unknown_vertical_refused_by_name(monkeypatch):
    from gateway import domain
    monkeypatch.setenv("PRAXIS_VERTICAL", "nope")
    with pytest.raises(ValueError, match="'nope'"):
        domain.gateway_config_path()


def test_v1_bad_id_refused(monkeypatch):
    from gateway import domain
    monkeypatch.setenv("PRAXIS_VERTICAL", "../core")
    with pytest.raises(ValueError, match="not a vertical id"):
        domain.gateway_config_path()


def test_v1_vertical_without_gateway_refused(monkeypatch, tmp_path):
    from gateway import domain
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(domain, "VERTICALS_DIR", tmp_path)
    monkeypatch.setenv("PRAXIS_VERTICAL", "empty")
    with pytest.raises(ValueError, match="no gateway.yaml"):
        domain.gateway_config_path()


def test_v1_sources_have_url_and_licence():
    rows = []
    for tsv in sorted((ROOT / "verticals").glob("*/sources.tsv")):
        with open(tsv, newline="") as f:
            rows += [(tsv.parent.name, r) for r in csv.DictReader(f, delimiter="\t")]
    assert rows, "no verticals/*/sources.tsv rows"
    for vid, r in rows:
        assert r["url"].startswith("https://"), (vid, r["name"])
        assert r["licence"].strip(), (vid, r["name"])


def test_v1_gateway_path_decided_in_one_place():
    out = subprocess.run(["grep", "-rnF", "--include=*.py", '"config" / "gateway.yaml"', "core/"],
                         cwd=ROOT, capture_output=True, text=True)
    hits = [l for l in out.stdout.splitlines() if not l.startswith("core/gateway/domain.py")]
    assert hits == [], hits


def test_v1_jmo_serves_its_own_ui(monkeypatch, tmp_path):
    from test_g3_no_lessons_in_prompt import jmo_vertical
    with jmo_vertical(monkeypatch, tmp_path / "review.jsonl") as main:
        assert main.ui_dir == (ROOT / "verticals" / "jmo" / "ui").resolve()
        assert (main.ui_dir / "index.html").is_file()




@pytest.mark.parametrize("bad", ["../..", "../../..", "/etc", ".", "config", "../verticals", "../verticals/jmo",
                                 "../verticals/jmo/data", "../verticals/other/ui"])
def test_v1_ui_dir_only_core_ui_or_active_vertical_ui(monkeypatch, tmp_path, bad):
    """With jmo active, ui_dir may be core/ui or verticals/jmo/ui only; config, logs, data and other verticals refused."""
    import importlib
    import sys
    import gateway.rag  # noqa: F401
    import gateway.domain as domain
    import gateway.llm as llm
    import gateway.rag as rag
    monkeypatch.setenv("PRAXIS_VERTICAL", "jmo")
    domain._config = domain._active = llm._config = rag._config = None
    cfg = {**domain._load_config(), "review": {"path": str(tmp_path / "r.jsonl")}}
    cfg["server"] = {**cfg.get("server", {}), "ui_dir": bad}
    domain._config = llm._config = rag._config = cfg
    sys.modules.pop("gateway.main", None)
    try:
        with pytest.raises(ValueError, match="not core/ui or the active vertical"):
            importlib.import_module("gateway.main")
    finally:
        sys.modules.pop("gateway.main", None)
        domain._config = domain._active = llm._config = rag._config = None


@pytest.mark.parametrize("good", ["../verticals/jmo/ui", "ui"])
def test_v1_ui_dir_core_ui_and_active_vertical_ui_allowed(monkeypatch, tmp_path, good):
    import importlib
    import sys
    import gateway.rag  # noqa: F401
    import gateway.domain as domain
    import gateway.llm as llm
    import gateway.rag as rag
    monkeypatch.setenv("PRAXIS_VERTICAL", "jmo")
    domain._config = domain._active = llm._config = rag._config = None
    cfg = {**domain._load_config(), "review": {"path": str(tmp_path / "r.jsonl")}}
    cfg["server"] = {**cfg.get("server", {}), "ui_dir": good}
    domain._config = llm._config = rag._config = cfg
    sys.modules.pop("gateway.main", None)
    try:
        main = importlib.import_module("gateway.main")
        assert main.ui_dir in ((ROOT / "core" / "ui").resolve(), (ROOT / "verticals" / "jmo" / "ui").resolve())
    finally:
        sys.modules.pop("gateway.main", None)
        domain._config = domain._active = llm._config = rag._config = None


def test_v1_vertical_profile_found_without_pr_vertical():
    """A deployment that still says `domain: cmmc` (no PRAXIS_VERTICAL) keeps working: the profile is found in
    verticals/cmmc/domain.yaml, and nothing named cmmc is left in core/config/domains."""
    from gateway import domain
    assert not (domain.DOMAINS_DIR / "cmmc.yaml").exists()
    assert domain.load_domain("cmmc")["name"] == "CMMC-Buddy"


def test_v1_cmmc_vertical_config():
    from gateway import domain
    import os
    os.environ["PRAXIS_VERTICAL"] = "cmmc"
    try:
        cfg = yaml.safe_load(domain.gateway_config_path().read_text())
        assert cfg["domain"] == "cmmc" and cfg["server"]["host"] == "127.0.0.1"
        assert cfg["rag"]["extra_collections"] == ["nist-800-171r2"]
    finally:
        del os.environ["PRAXIS_VERTICAL"]
