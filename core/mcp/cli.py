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


def read_token(path) -> str:
    """The bearer token from a file that is a regular file (not a link), owned by this user, with no group or
    other permissions, and not empty. Anything else is refused by name: the server never starts without it."""
    import os
    import stat
    from pathlib import Path
    if not path:
        raise click.ClickException("the HTTP server needs --token-file (or PRAXIS_MCP_TOKEN_FILE): refused")
    p = Path(path)
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        raise click.ClickException(f"token file {p} does not exist: refused") from None
    if not stat.S_ISREG(st.st_mode):
        raise click.ClickException(f"token file {p} is not a regular file (a link or a directory?): refused")
    if st.st_uid != os.geteuid():
        raise click.ClickException(f"token file {p} is not owned by this user: refused")
    if st.st_mode & 0o077:
        raise click.ClickException(f"token file {p} is readable by group or others (mode {oct(st.st_mode & 0o777)}); "
                                   f"chmod 600 it: refused")
    token = p.read_text(encoding="utf-8").strip()
    if not token:
        raise click.ClickException(f"token file {p} is empty: refused")
    return token


@mcp.command()
@click.option("--port", "-p", default=8790, help="Port for streamable-HTTP transport.")
@click.option("--host", default="127.0.0.1", help="Host to bind to (default: loopback only).")
@click.option("--token-file", envvar="PRAXIS_MCP_TOKEN_FILE", default=None,
              help="File holding the bearer token clients must send (mode 0600, owned by you). Required.")
def http(port: int, host: str, token_file):
    """Run MCP server over streamable-HTTP. Exposes knowledge_search only, and only to callers that send the
    bearer token: index writes (ingest_documents, delete_collection) are stdio-only."""
    token = read_token(token_file)
    _check_domain()
    from core.mcp.server import make_search_server

    click.echo(f"Starting Praxis MCP server (streamable-HTTP, bearer token required) on {host}:{port}...")
    make_search_server(token).run(transport="streamable-http", host=host, port=port)
