"""Domain profiles: everything domain-specific the gateway uses, loaded from data.

A profile lives at core/config/domains/<id>.yaml and is selected by `domain:`
in core/config/gateway.yaml. `domain:` is required: without it the gateway
refuses to start rather than silently picking a profile.
"""

import re

import yaml
from pathlib import Path

CONFIG_DIR = Path(__file__).parent.parent / "config"
DOMAINS_DIR = CONFIG_DIR / "domains"

FIELDS = (
    "name",              # health-check name
    "system_prompt",     # LLM system prompt
    "refusal_message",   # error text for blocked input; empty = no topic gate
    "refinement_tags",   # default tags on /api/correct
    "expert_key_env",    # env var holding the refinement key
    "amp_agent",         # AMP agent name
    "amp_tags",          # AMP lesson tags when none are given
    "amp_title_prefix",  # AMP lesson title prefix
    "exact_id",          # list of exact-ID rules, see _check_exact_id
)
# Optional fields and their defaults.
OPTIONAL = {
    "context_header": "Sources",  # heading over the retrieved passages in the user message
}

_config = None
_active = None


def _load_config():
    global _config
    if _config is None:
        with open(CONFIG_DIR / "gateway.yaml") as f:
            _config = yaml.safe_load(f)
    return _config


def load_domain(domain_id: str) -> dict:
    """Load and check one profile. Raises ValueError naming the problem."""
    path = DOMAINS_DIR / f"{domain_id}.yaml"
    if not path.is_file():
        raise ValueError(f"domain {domain_id!r}: no profile at {path}")
    with open(path) as f:
        profile = yaml.safe_load(f) or {}
    missing = [k for k in FIELDS if k not in profile]
    if missing:
        raise ValueError(f"domain {domain_id!r}: profile is missing {', '.join(missing)}")
    profile["exact_id"] = _check_exact_id(domain_id, profile["exact_id"] or [])
    for key, default in OPTIONAL.items():
        if not profile.get(key):
            profile[key] = default
    return profile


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


def get_domain() -> dict:
    """The active profile, per `domain:` in gateway.yaml (required)."""
    global _active
    if _active is None:
        domain_id = _load_config().get("domain")
        if not domain_id:
            raise ValueError("domain is not set: add `domain: <id>` to core/config/gateway.yaml "
                             f"(a profile in {DOMAINS_DIR}, e.g. `domain: default`)")
        _active = load_domain(domain_id)
    return _active
