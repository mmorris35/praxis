"""T3 guard: no domain in code. `grep -rniE 'cmmc|800-171|mortgage' core/` finds
nothing outside core/config/domains/cmmc.yaml (bytecode caches excluded)."""

import subprocess

from conftest import ROOT

ALLOWED = "core/config/domains/cmmc.yaml:"


def test_t3_no_domain_strings_in_core():
    out = subprocess.run(
        ["grep", "-rniE", "--exclude-dir=__pycache__", "cmmc|800-171|mortgage", "core/"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert out.returncode in (0, 1), out.stderr
    hits = [line for line in out.stdout.replace("core//", "core/").splitlines()
            if not line.startswith(ALLOWED)]
    assert hits == []
    assert any(line.startswith(ALLOWED) for line in out.stdout.replace("core//", "core/").splitlines())
