#!/usr/bin/env python3
"""Ingest MS Graph API and PowerShell reference docs into Praxis ChromaDB.

Fetches reference pages from the microsoft-graph-docs-contrib repository,
splits the markdown on headers (code blocks and parameter tables kept), and
indexes them into a 'msgraph-docs' ChromaDB collection. Only fetched text is
indexed, and every chunk records the URL it was fetched from (source_url).
"""
import re
import sys
import requests
import chromadb
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
# Import the same embedding function used by the rest of Praxis
from core.gateway.rag import LocalEmbeddingFunction
from core.ingest.guard import add_chunks

DATA_DIR = Path(__file__).parent.parent / "data"
MSGRAPH_DIR = DATA_DIR / "msgraph"
CHROMA_DIR = DATA_DIR / "chroma"

# Key MS Graph API docs to fetch from learn.microsoft.com
# Format: (slug, url_path, category, title)
GRAPH_API_DOCS = [
    # Users
    ("user-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/user-list.md", "Users API", "List users"),
    ("user-get", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/user-get.md", "Users API", "Get user"),
    ("user-create", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/user-post-users.md", "Users API", "Create user"),
    ("user-update", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/user-update.md", "Users API", "Update user"),
    ("user-delete", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/user-delete.md", "Users API", "Delete user"),
    # Groups
    ("group-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/group-list.md", "Groups API", "List groups"),
    ("group-get", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/group-get.md", "Groups API", "Get group"),
    ("group-create", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/group-post-groups.md", "Groups API", "Create group"),
    ("group-members-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/group-list-members.md", "Groups API", "List group members"),
    ("group-member-add", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/group-post-members.md", "Groups API", "Add group member"),
    # Mail
    ("message-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/user-list-messages.md", "Mail API", "List messages"),
    ("message-get", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/message-get.md", "Mail API", "Get message"),
    ("message-send", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/user-sendmail.md", "Mail API", "Send mail"),
    # Resources / types
    ("user-resource", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/resources/user.md", "Resources", "User resource type"),
    ("group-resource", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/resources/group.md", "Resources", "Group resource type"),
    # OData / query params
    ("query-parameters", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/query-parameters.md", "Query Parameters", "OData query parameters"),
    ("filter-query", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/filter-query-parameter.md", "Query Parameters", "$filter query parameter"),
    ("paging", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/paging.md", "Pagination", "Paging through collections"),
    # Batch
    ("batch-requests", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/json-batching.md", "Batch Requests", "JSON batching"),
    # Auth
    ("auth-overview", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/auth/auth-concepts.md", "Authentication", "Authentication and authorization basics"),
    ("permissions-reference", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/permissions-reference.md", "Permissions", "Permissions reference"),
    # Errors
    ("errors", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/errors.md", "Error Handling", "Microsoft Graph errors"),
    # Applications
    ("application-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/application-list.md", "Applications API", "List applications"),
    ("serviceprincipal-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/serviceprincipal-list.md", "Applications API", "List service principals"),
    # Teams
    ("team-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/team-list.md", "Teams API", "List teams"),
    ("channel-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/channel-list.md", "Teams API", "List channels"),
    # Sites / SharePoint
    ("site-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/site-list.md", "SharePoint API", "List sites"),
    ("driveitem-list", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/api-reference/v1.0/api/driveitem-list-children.md", "OneDrive API", "List children of driveItem"),
]

# PowerShell SDK docs
POWERSHELL_DOCS = [
    ("ps-connect-mggraph", "https://raw.githubusercontent.com/microsoftgraph/microsoft-graph-docs-contrib/main/concepts/sdks/powershell.md", "PowerShell SDK", "Microsoft Graph PowerShell SDK"),
]

# Manually curated PowerShell reference content for the most-used cmdlets
def fetch_doc(url, slug, timeout=30):
    """Fetch a markdown doc from GitHub or learn.microsoft.com."""
    try:
        resp = requests.get(url, timeout=timeout, headers={
            "User-Agent": "Praxis/1.0 (doc-indexer)"
        })
        if resp.status_code == 200:
            return resp.text
        print(f"  WARN: {slug} returned {resp.status_code}")
        return None
    except Exception as e:
        print(f"  WARN: {slug} fetch failed: {e}")
        return None


def clean_yaml_frontmatter(content):
    """Remove YAML frontmatter from markdown."""
    if content.startswith("---"):
        end = content.find("---", 3)
        if end != -1:
            content = content[end + 3:].strip()
    return content


def chunk_markdown(content, max_chunk=2000):
    """Split markdown into chunks preserving code blocks and headers.

    Strategy: split on ## headers, keeping code blocks intact. Chunk text is
    the document's own text; nothing is added to it.
    """
    content = clean_yaml_frontmatter(content)

    # Remove [!INCLUDE...] directives and HTML comments
    content = re.sub(r'\[!INCLUDE\s*\[.*?\]\(.*?\)\]', '', content)
    content = re.sub(r'<!--.*?-->', '', content, flags=re.DOTALL)

    # Split on ## headers
    sections = re.split(r'\n(?=## )', content)

    chunks = []
    for section in sections:
        section = section.strip()
        if not section or len(section) < 50:
            continue
        if len(section) <= max_chunk:
            chunks.append(section)
            continue
        # Split large sections on ### boundaries
        current = ""
        for sub in re.split(r'\n(?=### )', section):
            if len(current) + len(sub) > max_chunk and current:
                chunks.append(current)
                current = sub
            else:
                current = current + "\n\n" + sub if current else sub
        if current.strip():
            chunks.append(current)

    # No ## headers: split the whole document at paragraph boundaries
    if not chunks and content.strip():
        current = ""
        for para in content.split("\n\n"):
            if len(current) + len(para) > max_chunk and current:
                chunks.append(current)
                current = para
            else:
                current = current + "\n\n" + para if current else para
        if current.strip():
            chunks.append(current)

    return chunks


def fetch_and_chunk(docs, source):
    """Fetch each (slug, url, category, title); return its chunks, each recording its URL."""
    out = []
    for slug, url, category, title in docs:
        print(f"  Fetching: {title} ({slug})")
        content = fetch_doc(url, slug)
        if not content:
            print("    -> SKIPPED (fetch failed)")
            continue
        (MSGRAPH_DIR / f"{slug}.md").write_text(content)
        chunks = chunk_markdown(content)
        for i, chunk_text in enumerate(chunks):
            out.append({
                "id": f"msgraph_{slug}_{i}",
                "text": chunk_text,
                "metadata": {"source": source, "source_url": url, "category": category,
                             "title": title, "slug": slug},
            })
        print(f"    -> {len(chunks)} chunks")
    return out


def main():
    MSGRAPH_DIR.mkdir(parents=True, exist_ok=True)

    print("Phase 1: MS Graph API Reference Docs")
    all_chunks = fetch_and_chunk(GRAPH_API_DOCS, "MS Graph API")
    print("Phase 2: PowerShell SDK Docs")
    all_chunks += fetch_and_chunk(POWERSHELL_DOCS, "MS Graph PowerShell")
    print(f"Total chunks: {len(all_chunks)}")

    print("Indexing into ChromaDB (msgraph-docs collection)...")
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    try:
        client.delete_collection("msgraph-docs")
    except Exception:
        pass

    collection = client.create_collection(name="msgraph-docs", embedding_function=LocalEmbeddingFunction())
    batch_size = 25
    for i in range(0, len(all_chunks), batch_size):
        batch = all_chunks[i:i + batch_size]
        add_chunks(collection, [c["id"] for c in batch], [c["text"] for c in batch],
                   [c["metadata"] for c in batch])
        print(f"  Batch {i // batch_size + 1}: {len(batch)} indexed")

    print(f"Done! {len(all_chunks)} chunks indexed into 'msgraph-docs'")
    return len(all_chunks)


if __name__ == "__main__":
    main()
