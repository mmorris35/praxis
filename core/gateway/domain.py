"""Domain profiles: everything domain-specific the gateway uses, loaded from data.

A profile lives at core/config/domains/<id>.yaml and is selected by `domain:`
in core/config/gateway.yaml. `domain:` is required: without it the gateway
refuses to start rather than silently picking a profile.

A profile carries no prompt text. Every domain answers with the same instruction,
core/config/instruction.txt (and, with rag.query_rewrite on, asks for search queries
with the same core/config/rewrite.txt); a profile that tries to set prompt text is refused.
"""

import os
import re

import yaml
from pathlib import Path

CONFIG_DIR = Path(__file__).parent.parent / "config"
DOMAINS_DIR = CONFIG_DIR / "domains"
INSTRUCTION_FILE = CONFIG_DIR / "instruction.txt"
# A vertical is a directory of data: verticals/<id>/{gateway.yaml, domain.yaml, sources.tsv}.
# PRAXIS_VERTICAL selects one; unset keeps core/config/gateway.yaml (the deployment as before).
VERTICALS_DIR = Path(__file__).resolve().parents[2] / "verticals"
VERTICAL_ENV = "PRAXIS_VERTICAL"
VERTICAL_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")

FIELDS = (
    "name",              # health-check name
    "refusal_message",   # error text for blocked input; empty = no topic gate
    "expert_key_env",    # env var holding the key /api/correct requires
    "exact_id",          # list of exact-ID rules, see _check_exact_id
)
# Optional: chunking, requirement_id, regions (how `praxis ingest pdf` chunks
# a document), see check_chunking; no_citation_message (the answer when no
# sentence of the model's reply cites a passage, see cite.py).
# Prompt text a profile may not set: the answering prompt is the one instruction, the
# passages and the question, the same for every domain (the rewrite step's text,
# core/config/rewrite.txt, is fixed too and never reaches the answering prompt).
PROMPT_FIELDS = ("system_prompt", "context_header")

_config = None
_active = None


def active_vertical():
    """The vertical id from PRAXIS_VERTICAL, checked, or None when unset."""
    vid = os.environ.get(VERTICAL_ENV, "").strip()
    if not vid:
        return None
    if not VERTICAL_ID.match(vid):
        raise ValueError(f"{VERTICAL_ENV}={vid!r} is not a vertical id (lowercase letters, digits, '-')")
    if not (VERTICALS_DIR / vid).is_dir():
        raise ValueError(f"{VERTICAL_ENV}={vid!r}: no vertical at {VERTICALS_DIR / vid}")
    return vid


def gateway_config_path() -> Path:
    """The ONE place the gateway.yaml path is decided: the active vertical's, else core's."""
    vid = active_vertical()
    path = VERTICALS_DIR / vid / "gateway.yaml" if vid else CONFIG_DIR / "gateway.yaml"
    if vid and not path.is_file():
        raise ValueError(f"vertical {vid!r}: no gateway.yaml at {path}")
    return path


def _load_config():
    global _config
    if _config is None:
        with open(gateway_config_path()) as f:
            _config = yaml.safe_load(f)
    return _config


def load_domain(domain_id: str) -> dict:
    """Load and check one profile. Raises ValueError naming the problem.
    The active vertical's own profile (verticals/<id>/domain.yaml) is used when `domain:` names that vertical."""
    vid = active_vertical()
    path = VERTICALS_DIR / vid / "domain.yaml" if vid and domain_id == vid else DOMAINS_DIR / f"{domain_id}.yaml"
    if not path.is_file() and VERTICAL_ID.match(domain_id) and (VERTICALS_DIR / domain_id / "domain.yaml").is_file():
        path = VERTICALS_DIR / domain_id / "domain.yaml"  # a vertical's profile lives with the vertical (verticals/<id>/)
    if not path.is_file():
        raise ValueError(f"domain {domain_id!r}: no profile at {path}")
    with open(path) as f:
        profile = yaml.safe_load(f) or {}
    missing = [k for k in FIELDS if k not in profile]
    if missing:
        raise ValueError(f"domain {domain_id!r}: profile is missing {', '.join(missing)}")
    prompt_text = [k for k in PROMPT_FIELDS if k in profile]
    if prompt_text:
        raise ValueError(f"domain {domain_id!r}: profile sets {', '.join(prompt_text)}; a profile carries "
                         f"no prompt text (every domain uses {INSTRUCTION_FILE.name})")
    profile["exact_id"] = _check_exact_id(domain_id, profile["exact_id"] or [])
    profile["chunking"] = check_chunking(domain_id, profile)
    return profile


def instruction() -> str:
    """The one system instruction every domain answers with (core/config/instruction.txt). The only other fixed
    system text in the product is the search-query rewrite's (rewrite.py, core/config/rewrite.txt)."""
    return INSTRUCTION_FILE.read_text(encoding="utf-8").strip()


def _check_exact_id(domain_id: str, rules: list) -> list[dict]:
    """Validate exact-ID rules and compile their ref_patterns.

    A rule is {collection_match, ref_patterns, id_pattern?, metadata_field?}:
    collection_match: substrings of collection names it applies to, plus
        "@primary" (rag.collection) and "@all" (every collection);
    ref_patterns: regexes that find references in the question;
    id_pattern: chunk id to fetch, "{ref}" replaced by the upper-cased reference;
    metadata_field: fetch chunks whose metadata field equals the reference.
    """
    checked = []
    for n, rule in enumerate(rules, 1):
        where = f"domain {domain_id!r}: exact_id rule {n}"
        if not isinstance(rule, dict):
            raise ValueError(f"{where} is not a mapping")
        matches = rule.get("collection_match")
        if isinstance(matches, str):
            matches = [matches]
        if not matches:
            raise ValueError(f"{where} needs collection_match")
        patterns = rule.get("ref_patterns")
        if not patterns or not isinstance(patterns, list):
            raise ValueError(f"{where} needs ref_patterns (a list of regexes)")
        try:
            compiled = [re.compile(p) for p in patterns]
        except re.error as e:
            raise ValueError(f"{where}: bad ref_patterns regex: {e}") from None
        if not rule.get("id_pattern") and not rule.get("metadata_field"):
            raise ValueError(f"{where} needs id_pattern or metadata_field")
        checked.append({**rule, "collection_match": list(matches), "ref_regexes": compiled})
    return checked


def check_chunking(domain_id: str, profile: dict) -> dict | None:
    """Validate the profile's PDF chunking data; None means page chunks only.

    chunking: "page" (default) or "requirement". With "requirement":
    requirement_id: ONE regex matched against each line; its first group (else
        the whole match, stripped) is the chunk's control_id;
    regions: where requirement chunking applies, per document:
        document: the PDF's sha256 (source_sha256) or its file name;
        start, end: heading regexes; the region starts at the first line
            matching start and ends before the next line matching end; or
        pages: [first, last], whole pages, numbered from 1.
    Outside every region a chunk is one page, with no control_id.
    """
    where = f"domain {domain_id!r}: chunking"
    mode = profile.get("chunking") or "page"
    if mode == "page":
        extra = [k for k in ("requirement_id", "regions") if k in profile]
        if extra:
            raise ValueError(f"{where}: {', '.join(extra)} set but chunking is not 'requirement'")
        return None
    if mode != "requirement":
        raise ValueError(f"{where} must be 'page' or 'requirement', not {mode!r}")
    try:
        rx = re.compile(profile.get("requirement_id") or "")
    except re.error as e:
        raise ValueError(f"{where}: bad requirement_id regex: {e}") from None
    if not rx.pattern or rx.groups > 1:
        raise ValueError(f"{where} needs requirement_id, a regex with at most one group")
    regions = profile.get("regions")
    if not regions or not isinstance(regions, list):
        raise ValueError(f"{where} needs regions (a list): requirement chunking applies only inside them")
    checked = []
    for n, region in enumerate(regions, 1):
        at = f"{where} region {n}"
        if not isinstance(region, dict) or not region.get("document"):
            raise ValueError(f"{at} needs document (the PDF's sha256 or file name)")
        if "pages" in region:
            pages = region["pages"]
            if (not isinstance(pages, list) or len(pages) != 2 or not all(isinstance(p, int) for p in pages)
                    or not 1 <= pages[0] <= pages[1]):
                raise ValueError(f"{at}: pages must be [first, last], 1 <= first <= last")
            checked.append({**region, "document": str(region["document"])})
            continue
        if not region.get("start") or not region.get("end"):
            raise ValueError(f"{at} needs start and end headings, or pages")
        try:
            start_rx, end_rx = re.compile(region["start"]), re.compile(region["end"])
        except re.error as e:
            raise ValueError(f"{at}: bad heading regex: {e}") from None
        checked.append({**region, "document": str(region["document"]), "start_rx": start_rx, "end_rx": end_rx})
    return {"mode": mode, "requirement_rx": rx, "regions": checked}


def get_domain() -> dict:
    """The active profile, per `domain:` in gateway.yaml (required)."""
    global _active
    if _active is None:
        domain_id = _load_config().get("domain")
        if not domain_id:
            raise ValueError(f"domain is not set: add `domain: <id>` to {gateway_config_path()} "
                             f"(a profile in {DOMAINS_DIR}, e.g. `domain: default`)")
        _active = load_domain(domain_id)
    return _active
