"""N1: OSCAL chunks name NIST's published catalog as source_url and the copy in
this repository as source_copy. N2: the UIs post the field names /api/correct
accepts."""

import importlib
import importlib.util
import re
import sys

import pytest

from conftest import ROOT
from test_g3_no_lessons_in_prompt import jmo_gateway

NIST = re.compile(r"^https://github\.com/usnistgov/oscal-content/blob/[0-9a-f]{40}/nist\.gov/.+\.json$")


def _ingest_full():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    path = ROOT / "examples" / "cmmc-buddy" / "ingest" / "ingest_full.py"
    spec = importlib.util.spec_from_file_location("ingest_full_n1", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_n1_oscal_source_url_is_the_published_nist_catalog(tmp_path):
    mod = _ingest_full()
    structured = ROOT / "examples" / "cmmc-buddy" / "data" / "structured"
    for name in ("800-53-rev5.json", "800-171-rev3.json", "csf-2.0.json"):
        p = mod.provenance(name, structured / name)
        assert NIST.match(p["source_url"]), p
        assert p["source_copy"] and p["source_copy"] != p["source_url"]
        assert p["source_copy"].endswith("examples/cmmc-buddy/data/structured/" + name)
    fedramp = mod.provenance("fedramp-high.json", structured / "fedramp-high.json")
    assert fedramp["source_url"] == fedramp["source_copy"]  # no reachable publisher URL

    catalog = {"catalog": {"groups": [{"id": "ac", "title": "Access Control", "controls": [
        {"id": "ac-2", "title": "Account Management", "parts": [{"prose": "Manage accounts."}]}]}]}}
    info = {**mod.SOURCES["800-53-rev5.json"], **mod.provenance("800-53-rev5.json", structured / "800-53-rev5.json")}
    (chunk,) = mod.extract_controls(catalog, info)
    assert NIST.match(chunk["source_url"]) and chunk["source_copy"] == info["source_copy"]


def _ui_fields(html):
    m = re.search(r"fetch\('/?api/correct'.*?JSON\.stringify\(\{(.*?)\}\)", html, re.S)
    assert m, "no /api/correct call in the UI"
    return {k for k in re.findall(r"(\w+)\s*:", m.group(1))}


@pytest.mark.parametrize("example", ["cmmc-buddy", "jmo"])
def test_n2_ui_posts_the_fields_api_correct_accepts(configure, example):
    html = (ROOT / "examples" / example / "ui" / "index.html").read_text(encoding="utf-8")
    sent = _ui_fields(html)
    if example == "jmo":
        with jmo_gateway() as main:
            accepted = set(main.RefinementRequest.model_fields)
    else:
        import gateway.rag  # noqa: F401
        configure("default", provider="anthropic")
        sys.modules.pop("gateway.main", None)
        main = importlib.import_module("gateway.main")
        accepted = set(main.RefinementRequest.model_fields)
        sys.modules.pop("gateway.main", None)
    assert sent == accepted == {"question", "refinement", "key"}
