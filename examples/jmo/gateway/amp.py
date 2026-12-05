"""AMP (Agent Memory Protocol) integration: record refinements for a person to review.

A refinement never reaches a prompt or the retrieval index: there is no recall
here, and nothing in the gateway reads lessons back."""

import os
import json
import requests
from typing import Optional

NELLIE_URL = os.environ.get("AMP_SERVER_URL", "http://localhost:8765")
AGENT_NAME = os.environ.get("AMP_AGENT", "jmo")


def _invoke(tool: str, arguments: dict) -> Optional[dict]:
    """Call an AMP-compliant MCP server."""
    try:
        resp = requests.post(
            f"{NELLIE_URL}/mcp/invoke",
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


def learn(question: str, refinement: str, tags: list[str] = None) -> Optional[str]:
    """Store a user-submitted refinement for review. The model's answer is never stored.
    Returns the lesson ID if successful."""
    content = f"Q: {question}\n\nRefinement (user-submitted, for review): {refinement}"

    if tags is None:
        tags = ["refinement", "underwriting"]

    result = _invoke("add_lesson", {
        "agent": AGENT_NAME,
        "content": content,
        "tags": tags,
    })
    if result and isinstance(result, dict):
        return result.get("id")
    return None

