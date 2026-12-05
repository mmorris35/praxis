"""AMP (Agent Memory Protocol) integration. Recall is disabled until each domain has its own lesson set.

The AMP server is `amp.nellie_url` in core/config/gateway.yaml. When it is unset
or empty, AMP is off: nothing is sent anywhere and learn() returns None.
"""

import os
import json
import requests
from typing import Optional

from .domain import _load_config, get_domain


def server_url() -> Optional[str]:
    """The AMP server URL from config (amp.nellie_url), or None when AMP is off."""
    amp_cfg = (_load_config() or {}).get("amp") or {}
    url = amp_cfg.get("nellie_url")
    return url.rstrip("/") if url else None


def agent_name() -> str:
    """AMP agent name: $AMP_AGENT, else the domain profile's amp_agent."""
    return os.environ.get("AMP_AGENT") or get_domain()["amp_agent"]


def _invoke(tool: str, arguments: dict) -> Optional[dict]:
    """Call an AMP-compliant MCP server. Returns None when AMP is off."""
    url = server_url()
    if not url:
        return None
    try:
        resp = requests.post(
            f"{url}/mcp/invoke",
            json={"name": tool, "arguments": arguments},
            timeout=5,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("error"):
            return None
        return data.get("content")
    except Exception:
        return None


def recall(question: str, top_k: int = 5) -> list[dict]:
    """Pre-inference: DISABLED - return empty until each domain has its own lessons.
    This keeps one domain's lessons out of another domain's answers."""
    return []


def learn(question: str, refinement: str, original_answer: str = "", tags: list[str] = None) -> Optional[str]:
    """Post-inference: store a refinement as an AMP lesson for the active domain."""
    content = f"Q: {question}\n\nRefinement: {refinement}"
    if original_answer:
        content += f"\n\nOriginal (wrong) answer: {original_answer}"

    domain = get_domain()
    if tags is None:
        tags = list(domain["amp_tags"])

    result = _invoke("add_lesson", {
        "title": f"{domain['amp_title_prefix']}{question[:50]}...",
        "content": content,
        "tags": tags,
        "severity": "info",
    })
    if result and isinstance(result, dict):
        return result.get("id")
    return None


def format_lessons_for_prompt(lessons: list[dict]) -> str:
    """Format recalled lessons for inclusion in the LLM prompt."""
    if not lessons:
        return ""
    
    lines = ["## Institutional Knowledge (from previous refinements)\n"]
    for i, lesson in enumerate(lessons, 1):
        content = lesson.get("content", "")
        lines.append(f"{i}. {content}\n")
    
    return "\n".join(lines)
