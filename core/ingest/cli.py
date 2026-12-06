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
