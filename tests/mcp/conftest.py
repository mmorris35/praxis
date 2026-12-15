"""Pytest configuration and global fixtures."""

import sys
from unittest.mock import MagicMock


class FakeFastMCP:
    """Stands in for fastmcp.FastMCP: records the tools registered on each
    server instance and the arguments run() was called with."""

    def __init__(self, name, instructions="", auth=None):
        self.name = name
        self.instructions = instructions
        self.auth = auth
        self.tools = {}
        self.runs = []

    def tool(self, fn):
        self.tools[fn.__name__] = fn
        return fn

    def run(self, **kwargs):
        self.runs.append(kwargs)


class FakeStaticTokenVerifier:
    """Stands in for fastmcp's StaticTokenVerifier: records the tokens and scopes it was given."""

    def __init__(self, tokens, required_scopes=None):
        self.tokens = tokens
        self.required_scopes = required_scopes


def pytest_configure(config):
    """Mock FastMCP before any modules try to import it."""
    sys.modules["fastmcp"] = MagicMock(FastMCP=FakeFastMCP)
    sys.modules["fastmcp.server.auth.providers.jwt"] = MagicMock(StaticTokenVerifier=FakeStaticTokenVerifier)
