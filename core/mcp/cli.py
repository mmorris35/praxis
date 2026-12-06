"""CLI commands for Praxis MCP Server."""

import click


@click.group()
def mcp():
    """MCP Server — expose knowledge base to coding agents."""
    pass


def _check_domain():
    """Refuse to start without a valid `domain:` (retrieval's exact-ID rules come from it)."""
    from core.gateway.domain import get_domain
    get_domain()


@mcp.command()
def stdio():
    """Run MCP server over stdio (for a local editor). All tools, including
    ingest_documents and delete_collection."""
    _check_domain()
    from core.mcp.server import mcp as mcp_server

    click.echo("Starting Praxis MCP server (stdio)...", err=True)
    mcp_server.run(transport="stdio")


@mcp.command()
@click.option("--port", "-p", default=8790, help="Port for streamable-HTTP transport.")
@click.option("--host", default="127.0.0.1", help="Host to bind to (default: loopback only).")
def http(port: int, host: str):
    """Run MCP server over streamable-HTTP. Exposes knowledge_search only:
    index writes (ingest_documents, delete_collection) are stdio-only."""
    _check_domain()
    from core.mcp.server import search_server as mcp_server

    click.echo(f"Starting Praxis MCP server (streamable-HTTP) on {host}:{port}...")
    mcp_server.run(transport="streamable-http", host=host, port=port)
