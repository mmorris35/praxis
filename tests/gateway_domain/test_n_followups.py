"""N1: OSCAL chunks name NIST's published catalog as source_url and the copy in
this repository as source_copy. N2: the UIs post the field names /api/correct
accepts."""

import importlib
import json
import re
import sys

import pytest

from conftest import ROOT

NIST = re.compile(r"^https://github\.com/usnistgov/oscal-content/blob/[0-9a-f]{40}/nist\.gov/.+\.json$")


def cmmc_oscal_rows() -> dict:
    """The cmmc vertical's oscal rows (verticals/cmmc/sources.tsv), by name."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from core.ingest import sources
    return {r["name"]: r for r in sources.read_rows(ROOT / "verticals" / "cmmc" / "sources.tsv") if r["type"] == "oscal"}


def test_n1_oscal_source_url_is_the_published_nist_catalog(tmp_path):
    from core.ingest import sources
    from core.ingest.oscal import oscal_chunks
    rows = cmmc_oscal_rows()
    assert set(rows) == {"800-53", "800-171 Rev 3", "CSF-2.0", "FedRAMP-HIGH"}
    for name in ("800-53", "800-171 Rev 3", "CSF-2.0"):
        assert NIST.match(rows[name]["url"]), rows[name]
    # FedRAMP's publisher repository no longer resolves: it cites this repository's copy, pinned to a commit
    assert re.match(r"^https://github\.com/mmorris35/praxis/blob/[0-9a-f]{40}/examples/cmmc-buddy/data/structured/"
                    r"fedramp-high\.json$", rows["FedRAMP-HIGH"]["url"])

    catalog = tmp_path / "c.json"
    catalog.write_text(json.dumps({"catalog": {"groups": [{"id": "ac", "title": "Access Control", "controls": [
        {"id": "ac-2", "title": "Account Management", "parts": [{"prose": "Manage accounts."}]}]}]}}))
    row = rows["800-53"]
    ids, docs, metas = oscal_chunks(catalog, row["name"], row["url"])
    assert ids == ["800-53_AC-2"] and docs == ["Control AC-2: Account Management\n\nFamily: Access Control\n\nManage accounts."]
    assert NIST.match(metas[0]["source_url"]) and metas[0]["source_copy"] != metas[0]["source_url"]
    assert metas[0]["source_copy"].endswith("c.json") and len(metas[0]["source_sha256"]) == 64
    sources.OscalSource().check(row)  # the real file is there


def _ui_fields(html):
    m = re.search(r"fetch\('/?api/correct'.*?JSON\.stringify\(\{(.*?)\}\)", html, re.S)
    assert m, "no /api/correct call in the UI"
    return {k for k in re.findall(r"(\w+)\s*:", m.group(1))}


@pytest.mark.parametrize("ui", ["verticals/cmmc/ui", "verticals/jmo/ui"])
def test_n2_ui_posts_the_fields_api_correct_accepts(configure, ui):
    html = (ROOT / ui / "index.html").read_text(encoding="utf-8")
    sent = _ui_fields(html)
    import gateway.rag  # noqa: F401
    configure("default", provider="anthropic")
    sys.modules.pop("gateway.main", None)
    main = importlib.import_module("gateway.main")  # one gateway serves every vertical's UI
    accepted = set(main.RefinementRequest.model_fields)
    sys.modules.pop("gateway.main", None)
    assert sent == accepted == {"question", "refinement", "key"}
