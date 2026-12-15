# Getting Started with Praxis

## Prerequisites

- Python 3.10+
- Ollama with `nomic-embed-text` model (for embeddings)
- Claude or OpenAI API key

## Installation

```bash
git clone git@github.com:mmorris35/praxis.git
cd praxis
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Running an Example

```bash
cd examples/cmmc-buddy

# Configure
export ANTHROPIC_API_KEY="your-key"
export OLLAMA_URL="http://localhost:11434"  # or your Ollama server
export CMMC_EXPERT_KEY="a-long-random-key"  # enables /api/correct (refinements for review)

# Ingest data: every row of verticals/cmmc/sources.tsv, through one writer. cmmc requires a source overlay
# (--extra <overlay.tsv>); --public-only builds the public rows alone, and says so
(cd ../.. && python praxis_cli.py ingest fetch cmmc && python praxis_cli.py ingest vertical cmmc --public-only)

# Run
uvicorn core.gateway.main:app --port 8081
```

## Creating a New Expert System

1. **Create example directory**
   ```bash
   mkdir -p examples/my-domain/data/structured
   mkdir -p examples/my-domain/ui
   mkdir -p examples/my-domain/config
   ```

2. **Gather foundation data (Layer 1)**
   - Find official structured data (JSON, XML, OSCAL)
   - Avoid PDFs if possible
   - One concept per chunk

3. **Add your own documents (Layer 2, optional)**
   - Policies, runbooks and procedures you can cite
   - Ingested like any source: every chunk records its file or URL
     (`source_url`); write chunks with `core.ingest.guard.add_chunks`, which
     refuses a chunk without one

4. **Create ingest script**
   - Parse your data format
   - Extract rich metadata
   - Load into ChromaDB with embeddings

5. **Configure and run**
   - Copy `core/config/gateway.yaml.template`
   - Set collection name, API keys
   - Run gateway

6. **Enable refinements**
   - Set the env var named by your profile's `expert_key_env`; without it `/api/correct` is refused
   - Refinements go to the local review file (`review.path`); they never reach a prompt or the index

## Connect a Coding Agent

Praxis exposes its knowledge base as an MCP server, so coding agents (Claude
Code, Cursor, etc.) can search the indexed documents. Each passage comes with
its recorded source and URL; check the source.

### Local (stdio) — for a single editor

Start the MCP server as a subprocess of your editor:

```json
// .mcp.json (Claude Code) or equivalent
{
  "mcpServers": {
    "praxis": { "command": "praxis", "args": ["mcp", "stdio"] }
  }
}
```

### Shared instance (streamable-HTTP) — for a team

Run the server on a shared host. The HTTP transport exposes `knowledge_search`
only, binds `127.0.0.1` by default (pass `--host` to listen elsewhere), and
answers only callers that send its bearer token. It refuses to start without a
token file: a regular file owned by you, mode 0600, not empty.

```bash
umask 077 && openssl rand -hex 32 > ~/.config/praxis/mcp.token
praxis mcp http --port 8790 --token-file ~/.config/praxis/mcp.token   # or PRAXIS_MCP_TOKEN_FILE
```

Then configure each editor to connect, sending the token:

```json
{
  "mcpServers": {
    "praxis": { "type": "streamableHttp", "url": "http://your-host:8790/mcp",
                "headers": { "Authorization": "Bearer <the token>" } }
  }
}
```

### Available tools

- **`knowledge_search`** (stdio, HTTP) — Search the indexed documents. Returns
  passages with their recorded source and URL; check the source.
  - `query` (str): Natural language search query.
  - `top_k` (int, optional): Number of results (1-25, default 10).

- **`list_domains`** (stdio) — List the configured collections.

- **`ingest_documents`**, **`delete_collection`** (stdio only) — Change the
  index. Every ingested chunk records its file's repository URL at the current
  commit, or its `file://` URL.

### Note on transports

Praxis MCP supports **stdio** and **streamable-HTTP** only. SSE transport is
intentionally excluded due to connection stability issues in long-running agent
sessions.
