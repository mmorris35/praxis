"""Domain profiles: everything domain-specific the gateway uses, loaded from data.

A profile lives at core/config/domains/<id>.yaml and is selected by `domain:`
in core/config/gateway.yaml (absent means `default`).
"""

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
    "exact_id",          # list of {collection_match, id_pattern} rules
)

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
    return profile


def get_domain() -> dict:
    """The active profile, per `domain:` in gateway.yaml."""
    global _active
    if _active is None:
        _active = load_domain(_load_config().get("domain") or "default")
    return _active
