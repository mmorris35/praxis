"""Pytest configuration and global fixtures."""

import sys
from unittest.mock import MagicMock


class FakeFastMCP:
    """Stands in for fastmcp.FastMCP: records the tools registered on each
    server instance and the arguments run() was called with."""

    def __init__(self, name, instructions=""):
        self.name = name
        self.instructions = instructions
        self.tools = {}
        self.runs = []

    def tool(self, fn):
        self.tools[fn.__name__] = fn
        return fn

    def run(self, **kwargs):
        self.runs.append(kwargs)


def pytest_configure(config):
    """Mock FastMCP before any modules try to import it."""
    sys.modules["fastmcp"] = MagicMock(FastMCP=FakeFastMCP)
