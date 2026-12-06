"""G2: no placeholder or credential literals in indexable content: everything
under an ingest/ or data/ directory, plus the jmo example's ingest scripts."""

import re

from conftest import ROOT

FORBIDDEN = re.compile(r'YOUR_[A-Z_]+|Password\s*=\s*"|TempPassword|Select-MgProfile')
EXTRA = ["examples/jmo/download.py", "examples/jmo/extract_and_load.py", "examples/jmo/load_batch.py"]
SKIP = {".git", ".venv", "venv", "__pycache__", "chroma"}


def indexable_files(root=ROOT):
    files = set()
    for d in root.rglob("*"):
        if d.is_dir() and d.name in ("ingest", "data") and not SKIP & set(d.relative_to(root).parts):
            files |= {f for f in d.rglob("*") if f.is_file() and not SKIP & set(f.relative_to(root).parts)}
    files |= {root / e for e in EXTRA if (root / e).is_file()}
    return sorted(files)


def hits(files, root=ROOT):
    found = []
    for f in files:
        raw = f.read_bytes()
        if b"\0" in raw[:8192]:
            continue  # binary (PDF): text is extracted and checked at ingest, not here
        for n, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
            m = FORBIDDEN.search(line)
            if m:
                found.append(f"{f.relative_to(root)}:{n}: {m.group(0)}")
    return found


def test_g2_no_placeholder_or_credential_literals():
    files = indexable_files()
    rel = {f.relative_to(ROOT).as_posix() for f in files}
    assert "examples/cmmc-buddy/ingest/ingest_msgraph.py" in rel
    assert "examples/cmmc-buddy/data/structured/800-53-rev5.json" in rel
    assert hits(files) == []


def test_g2_twin_detector_flags_each_literal(tmp_path):
    ingest = tmp_path / "ingest"
    ingest.mkdir()
    (ingest / "curated.py").write_text(
        'Connect-MgGraph -TenantId "YOUR_TENANT_ID"\n'
        '$PasswordProfile = @{ Password = "Welcome123!" }\n'
        'New-MgUser -PasswordProfile $TempPassword\n'
        'Select-MgProfile -Name beta\n')
    found = hits(indexable_files(tmp_path), tmp_path)
    assert [h.split(": ", 1)[1] for h in found] == ["YOUR_TENANT_ID", 'Password = "', "TempPassword", "Select-MgProfile"]
