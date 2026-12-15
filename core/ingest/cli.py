"""CLI commands for loading documents into a Praxis collection."""

from pathlib import Path

import click


@click.group()
def ingest():
    """Load documents into the retrieval index."""
    pass


@ingest.command()
@click.argument("file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--collection", required=True, help="Collection to write to.")
@click.option("--source-url", required=True,
              help="The document's official URL; each chunk records it with #page=N.")
@click.option("--domain", "domain_id", default=None,
              help="Profile whose chunking data to use (default: `domain:` in gateway.yaml).")
@click.option("--label", default=None, help="Source name shown with each passage (default: file name).")
def pdf(file: Path, collection: str, source_url: str, domain_id: str, label: str):
    """Ingest one PDF: verbatim page text; one chunk per requirement inside the
    regions the profile declares for this document, page chunks elsewhere."""
    from core.gateway.domain import get_domain, load_domain
    from core.gateway.rag import _load_config
    from core.ingest.pdf import ingest_pdf, open_collection

    profile = load_domain(domain_id) if domain_id else get_domain()
    chroma_path = str(Path(__file__).parent.parent / _load_config()["rag"]["chroma_path"])
    try:
        metas = ingest_pdf(open_collection(chroma_path, collection), file, collection, source_url,
                           profile["chunking"], label)
    except ValueError as e:
        raise click.ClickException(str(e)) from None
    reqs = sum(1 for m in metas if "control_id" in m)
    click.echo(f"{file.name}: {len(metas)} chunks ({reqs} requirement, {len(metas) - reqs} page) "
               f"into {collection!r}, sha256 {metas[0]['source_sha256'] if metas else '-'}")


@ingest.command()
@click.argument("vertical")
@click.option("--extra", "extra", multiple=True, type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="An overlay sources.tsv; repeatable.")
@click.option("--skip", "skip", multiple=True, help="Source name to leave out, by name; repeatable.")
def fetch(vertical: str, extra, skip):
    """Clone every `docs` row of a vertical at its pinned commit (PRAXIS_DOCS_CACHE), safely: sparse, no
    submodules, no LFS, no symlinks written. Third-party content: ingest checks it again before reading."""
    from core.ingest import docs, sources
    try:
        rows = sources.fetch_rows(vertical, list(extra), tuple(skip))
        for k, row in enumerate(rows, 1):
            clone = docs.fetch(row)
            click.echo(f"{k} of {len(rows)} fetched: {row['name']} at {row['commit'][:12]} -> {clone}")
    except ValueError as e:
        raise click.ClickException(str(e)) from None


@ingest.command()
@click.argument("vertical")
@click.option("--extra", "extra", multiple=True, type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="An overlay sources.tsv (e.g. a private one); repeatable.")
@click.option("--allow-plugin", "allow_plugins", multiple=True,
              help="Distribution allowed to provide source plugins (also PRAXIS_SOURCE_PLUGINS); repeatable.")
@click.option("--skip", "skip", multiple=True, help="Source name to leave out, by name; repeatable.")
@click.option("--allow-unconfirmed", is_flag=True, help="Ingest rows whose licence is 'unconfirmed'.")
@click.option("--public-only", is_flag=True,
              help="Build only the public rows of a vertical that requires an overlay, on purpose (said in the output).")
@click.option("--dry-run", is_flag=True, help="Check and list the plan; write nothing.")
def vertical(vertical: str, extra, allow_plugins, skip, allow_unconfirmed, public_only, dry_run):
    """Ingest every source a vertical lists (verticals/<id>/sources.tsv), through one writer."""
    import os
    from core.gateway.domain import load_domain
    from core.ingest.pdf import open_collection
    from core.ingest import sources
    import yaml

    os.environ["PRAXIS_VERTICAL"] = vertical
    kw = dict(extra=list(extra), allow_plugins=tuple(allow_plugins), skip=tuple(skip),
              allow_unconfirmed=allow_unconfirmed, public_only=public_only)
    if public_only:
        click.echo(f"PUBLIC-ONLY build of {vertical}: overlay rows are not in this store (--public-only)", err=True)
    try:
        if dry_run:
            for row, adapter in sources.plan(vertical, **kw):
                click.echo(f"would ingest {row['name']} (type {row['type']}, licence {row['licence']})")
            return
        cfg = yaml.safe_load((sources.ROOT / "verticals" / vertical / "gateway.yaml").read_text()) or {}
        chroma_path = str(Path(__file__).parent.parent / cfg["rag"]["chroma_path"])
        sources.ingest_vertical(
            vertical, lambda c: open_collection(chroma_path, c), cfg["rag"]["collection"],
            load_domain(cfg["domain"])["chunking"],
            progress=lambda k, n, name, c: click.echo(f"{k} of {n} rows done: {name} ({c} chunks)"), **kw)
        _search_config(vertical, cfg, chroma_path, list(extra))
    except ValueError as e:  # SourceError is a ValueError; so are the writer's refusals
        raise click.ClickException(str(e)) from None
    for name in skip:
        click.echo(f"skipped by name: {name}")


def _search_config(vertical: str, cfg: dict, chroma_path: str, extra: list) -> None:
    """Apply the vertical's rag.ef_search (gateway.yaml, the one source of truth) to every collection it serves
    (rag.collection + extra_collections) or writes (sources rows), read back; the gateway only checks it."""
    from core.ingest import sources
    from core.ingest.pdf import apply_search_config
    rag = cfg.get("rag") or {}
    if rag.get("ef_search") is None:
        return
    vdir = sources.ROOT / "verticals" / vertical
    written = [(r.get("collection") or "").strip() or rag["collection"]
               for f in [vdir / "sources.tsv", *map(Path, extra)] if f.is_file() for r in sources.read_rows(f)]
    for line in apply_search_config(chroma_path, [rag["collection"], *rag.get("extra_collections", []), *written],
                                    rag["ef_search"]):
        click.echo(f"search config: {line}")


@ingest.command("search-config")
@click.argument("vertical")
@click.option("--extra", "extra", multiple=True, type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="An overlay sources.tsv whose collections are set too; repeatable.")
def search_config(vertical: str, extra):
    """Apply the vertical's rag.ef_search to its store without re-ingesting (e.g. a store moved or copied)."""
    from core.ingest import sources
    import yaml
    cfg = yaml.safe_load((sources.ROOT / "verticals" / vertical / "gateway.yaml").read_text()) or {}
    if (cfg.get("rag") or {}).get("ef_search") is None:
        raise click.ClickException(f"vertical {vertical!r} sets no rag.ef_search in gateway.yaml: nothing to apply")
    try:
        _search_config(vertical, cfg, str(Path(__file__).parent.parent / cfg["rag"]["chroma_path"]), list(extra))
    except ValueError as e:
        raise click.ClickException(str(e)) from None
