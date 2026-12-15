"""T3 guard: no domain in core. `grep -rniE 'cmmc|800-171|mortgage' core/` finds nothing at all (bytecode
caches excluded): domain profiles live with their vertical, in verticals/<id>/domain.yaml."""

import subprocess

from conftest import ROOT


def test_t3_no_domain_strings_in_core():
    out = subprocess.run(
        ["grep", "-rniE", "--exclude-dir=__pycache__", "cmmc|800-171|mortgage", "core/"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert out.returncode in (0, 1), out.stderr
    assert out.stdout == ""
    # positive control: the same grep DOES find the cmmc profile where it now lives, so "" above isn't a broken grep
    ctl = subprocess.run(["grep", "-rliE", "cmmc|800-171", "verticals/cmmc/domain.yaml"], cwd=ROOT,
                         capture_output=True, text=True)
    assert ctl.stdout.strip() == "verticals/cmmc/domain.yaml"
