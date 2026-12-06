"""T7: no memory server. Nothing in core/ or the jmo example talks to an AMP /
lesson server (refinements go to a local review file only), and no private
network address is hard-coded in core/."""

import re
import subprocess

from conftest import ROOT

MEMORY_CLIENT = r"add_lesson|search_lessons|nellie_url|mcp/invoke|AMP_SERVER_URL"


def test_t7_no_memory_server_client():
    out = subprocess.run(
        ["grep", "-rnE", "--exclude-dir=__pycache__", MEMORY_CLIENT, "core/", "examples/jmo/gateway/",
         "core/config/gateway.yaml.template"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert out.returncode in (0, 1), out.stderr
    assert out.stdout == ""


def test_t7_no_private_address_in_core():
    out = subprocess.run(
        ["grep", "-rnE", "--exclude-dir=__pycache__", r"https?://[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+", "core/"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert out.returncode in (0, 1), out.stderr
    hits = [line for line in out.stdout.splitlines()
            if not re.search(r"https?://127\.0\.0\.1[:/]", line)]
    assert hits == []
