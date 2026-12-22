# Praxis

**A system for creating expert systems.**

Praxis turns dense documentation into answers that cite it: every answer comes from passages quoted from your source documents, each with the URL or file it came from.

## The Pattern

Every complex field has the same problem: mountains of documentation that takes years to master. Praxis solves this with a three-layer architecture:

```mermaid
flowchart TB
    subgraph L3["🔄 LAYER 3: Refinements"]
        L3D["Learns from use — the flywheel"]
    end
    subgraph L2["🧠 LAYER 2: Institutional Knowledge (optional)"]
        L2D["Your org's expertise on top of the docs"]
    end
    subgraph L1["📚 LAYER 1: Foundation"]
        L1D["Structured domain docs — commodity"]
    end
    
    L3 --> L2
    L2 --> L1
```

### Layer 1: Foundation
Structured ingestion of official documentation. Use OSCAL JSON, not PDFs. One concept per chunk. Proper metadata.

### Layer 2: Institutional Knowledge *(optional)*
Your org's own documents (policies, runbooks, procedures), ingested like any other source: each chunk records the file or URL it came from. Not required.

### Layer 3: Refinements
When an answer is wrong, an expert submits a refinement; it is appended to a local review file for a person to review. A refinement is never sent anywhere and never reaches a prompt or the index: a reviewed fix goes into the source documents, which are re-ingested.

### What reaches the model

The prompt is exactly three things: one fixed instruction (`core/config/instruction.txt`, the same for every domain), the retrieved passages, each headed by its recorded source and URL, and the user's question, verbatim. Text that reaches a prompt, the index or an agent-facing description is either quoted verbatim from a source document whose URL or file is recorded on the chunk, or that neutral instruction. Nothing hand-written, synthetic or model-generated is indexed as if it were a source. Tests hold this:

| Guard | Test |
|-------|------|
| G1: the index refuses a chunk without `source_url` (every write goes through `core/ingest/guard.py`) | `tests/gateway_domain/test_g1_source_url.py` |
| G2: no placeholder or credential literals in anything under `ingest/` or `data/` | `tests/gateway_domain/test_g2_no_placeholders.py` |
| G3: no lesson, refinement or wiki text in any prompt (core and the jmo example) | `tests/gateway_domain/test_g3_no_lessons_in_prompt.py` |
| G4: the full prompt for every domain profile matches a snapshot | `tests/gateway_domain/test_g4_prompt_snapshot.py` |

`python tests/mutants.py` breaks each guard on purpose and checks that its test fails.

## How It Works

```mermaid
flowchart LR
    Q["🔍 Query"] --> S["Search"]
    S -->|Hybrid search| V[("ChromaDB")]
    V --> C["Passages + sources"]
    C --> L["LLM"]
    L --> A["💬 Answer"]
    A --> U{"User"}
    U -.->|Refinement, for review| F[("Local review file")]
```

## Wiki Mode

**Auto-generate a browsable, interlinked knowledge wiki from your three-layer knowledge base.**

Wiki Mode transforms your expert system's ChromaDB into a structured, discoverable wiki with automatic interlinking and knowledge graph metadata. Perfect for knowledge exploration, onboarding, and gap analysis.

### Features

- **Automated wiki generation** from ChromaDB knowledge chunks
- **Three-layer visibility annotations** — Foundation, Institutional, Refinement layers marked on every page
- **Automatic interlinking** with [[wikilinks]] across related concepts
- **Knowledge graph metadata** (graph.json, link-map.json) for visualization
- **Read-only over the index** — wiki pages are written to disk only; they never enter ChromaDB, and the generator never reads wiki pages back
- **Incremental updates** — only regenerate pages affected by new or removed source chunks
- **Multiple export formats** — serve locally, export for distribution, or browse with included HTTP server

### Quick Start

```bash
# Generate wiki from current knowledge base
praxis wiki generate --output wiki/

# Serve locally at http://localhost:8080
praxis wiki serve --wiki-dir wiki/

# Update wiki when source chunks change
praxis wiki update --output wiki/

# Export for distribution
praxis wiki export --wiki-dir wiki/ --output wiki-dist/ --format markdown
```

### CLI Commands

#### `praxis wiki generate`
Generates the complete wiki from ChromaDB chunks.

```bash
praxis wiki generate \
  --output wiki/ \
  --collection praxis \
  --chroma-path data/chroma
```

**Options:**
- `--output, -o` — Output directory (default: `wiki/`)
- `--collection, -c` — ChromaDB collection name (default: `praxis`)
- `--chroma-path` — Path to ChromaDB storage (default: `data/chroma`)
- `--verbose, -v` — Enable verbose logging

**Pipeline:**
1. Extract chunks from ChromaDB
2. Cluster by concept (control_id, title)
3. Generate markdown pages via LLM distillation (the gateway's `llm` section in
   `core/config/gateway.yaml`: same provider and model as answers, so a local
   `openai_compat` model keeps the wiki offline too)
4. Inject wikilinks across related concepts
5. Build knowledge graph (graph.json, link-map.json)

#### `praxis wiki update`
Incrementally updates only pages affected by new or removed source chunks.

```bash
praxis wiki update --output wiki/ --collection praxis
```

Compares current ChromaDB state against last generation log, identifies new/deleted chunks, and regenerates only affected concept pages.

#### `praxis wiki serve`
Starts a local HTTP server to browse the wiki.

```bash
praxis wiki serve --port 8080 --wiki-dir wiki/
```

Serves wiki at `http://localhost:8080` with live markdown rendering.

#### `praxis wiki export`
Exports wiki for distribution or static site hosting.

```bash
praxis wiki export --wiki-dir wiki/ --output wiki-dist/ --format markdown
```

Copies the complete wiki directory structure for deployment.

### Wiki Output Structure

```
wiki/
├── index.md                          # Table of contents with layer badges
├── concepts/
│   ├── access-control-policy.md      # Individual concept pages
│   ├── audit-logging.md
│   └── ...
├── graph.json                        # Knowledge graph (nodes/edges)
└── _meta/
    ├── generation-log.json           # Page metadata and timestamps
    └── link-map.json                 # Concept link structure
```

**index.md** lists all concepts with layer badges:
```markdown
# Praxis Knowledge Wiki

**42 concepts** across 3 knowledge layers.

## Concepts

- [Access Control Policy](concepts/access-control-policy.md) — `foundation` `institutional` `refinement`
- [Audit Logging](concepts/audit-logging.md) — `foundation`
- ...
```

**Concept pages** include:
- Distilled markdown content from source chunks
- `## Sources` section listing contributing documents
- `## Layer Origins` section showing knowledge layers (foundation/institutional/refinement)
- [[Wikilinks]] to related concepts

**graph.json** structure:
```json
{
  "nodes": [
    {"id": "access-control", "label": "Access Control Policy", "layers": [...], "chunk_count": 3}
  ],
  "edges": [
    {"source": "access-control", "target": "audit-logging"}
  ]
}
```

### Incremental Updates

`praxis wiki update` compares the collection with the last generation log and
regenerates only the pages whose source chunks were added or removed. Wiki
pages are model output: they stay on disk and never enter the retrieval index.

## Refinements

A refinement sent to `/api/correct` is appended as one JSON line to a local
review file (`review.path` in `gateway.yaml`, default
`core/data/refinements-for-review.jsonl`) with fixed fields only: `id`, `time`,
`domain`, `question`, `refinement`. Caller-sent tags or the model's answer are
ignored. Nothing is sent to any server. `/api/correct` is refused (503) unless
the env var named by the profile's `expert_key_env` holds a key, and a wrong key
gets 403. A refinement is never recalled into a prompt and never indexed. A reviewed fix belongs in
the source documents; re-ingest them and the passage, with its source, is what
the model sees.

## Loading a document

`praxis ingest pdf` loads one PDF into a collection. `--source-url`, the
document's official URL, is required: every chunk records it with `#page=N`
(the page the chunk starts on), plus `source_sha256`, the sha256 of the file.
Page text is kept verbatim, line breaks included.

```bash
# NIST SP 800-171 Rev. 2 and its assessment procedures, SP 800-171A
praxis ingest pdf NIST.SP.800-171r2.pdf --collection nist-800-171 --domain cmmc \
  --label "NIST SP 800-171 Rev. 2" \
  --source-url https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-171r2.pdf
praxis ingest pdf NIST.SP.800-171a.pdf --collection nist-800-171 --domain cmmc \
  --label "NIST SP 800-171A" \
  --source-url https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-171a.pdf
```

How a document is chunked is profile data (`--domain`, default the `domain:`
in `gateway.yaml`). By default a chunk is one page. A profile with
`chunking: requirement` gives one `requirement_id` regex and, per document,
the `regions` where it applies: the document is named by its sha256 (or file
name) and the region by start and end heading regexes or `pages: [first, last]`.
Inside a region a chunk runs from one requirement id to the next, across page
breaks, and carries `control_id` = that id; running headers that fall inside
stay as extracted. Outside every region, chunks are pages with no `control_id`.
The `cmmc` profile declares Chapter Three of both documents above, so the r2
Appendix D table, which repeats every id, stays page chunks, and 171A's
objectives (`3.1.1[a]`) stay inside their requirement's chunk. The exact-ID
lookup then finds `3.13.11` in both documents by `control_id`.

Re-ingesting a file replaces its chunks. Add the collection to `rag.collection`
or `rag.extra_collections` in `gateway.yaml` to search it.

## MCP Server

**Expose your expert system as tools for Claude Code, VS Code, and other MCP-capable agents.**

The MCP server wraps the RAG retrieval pipeline as standard MCP tools — any agent can query your knowledge base without going through the chat web UI.

### Tools

| Tool | Transport | Description |
|------|-----------|-------------|
| `knowledge_search` | stdio, HTTP | Search the indexed documents. Returns passages with their recorded source and URL; check the source. |
| `list_domains` | stdio | List the configured ChromaDB collections. |
| `ingest_documents` | stdio | Index local files; every chunk records the file's repository URL at the current commit, or its `file://` URL. |
| `delete_collection` | stdio | Delete a collection and unregister it. |

Index writes are stdio-only: the person running the editor is the one changing
the index. The HTTP transport exposes `knowledge_search` only and binds
`127.0.0.1` unless `--host` says otherwise.

### Usage

```bash
# stdio transport (Claude Code, local editors): all tools
praxis mcp stdio

# streamable-HTTP transport: knowledge_search only, loopback by default, bearer token required
praxis mcp http --port 8790 --token-file ~/.config/praxis/mcp.token
```

### Claude Code integration

Add to your `.claude/settings.json` or project `.mcp.json`:

```json
{
  "mcpServers": {
    "praxis": {
      "command": "python",
      "args": ["-m", "core.mcp.cli", "stdio"],
      "cwd": "/path/to/praxis"
    }
  }
}
```

Agents get `knowledge_search` as a tool. Each passage carries its recorded source and URL; check the source.

## Domains

The gateway (`core/gateway`) holds no domain knowledge. Everything a domain
changes lives in a profile, `core/config/domains/<id>.yaml`, selected with
`domain: <id>` in `core/config/gateway.yaml`. `domain:` is required, like
`llm.provider`: the gateway and the MCP server refuse to start without it.

A profile is data and carries no prompt text. Every domain sends the same
instruction, `core/config/instruction.txt`:

> Answer only from the passages given. End every sentence with the number of the passage it comes from, in square brackets, for example [2]. If the passages don't contain the answer, say so.

A profile that sets `system_prompt` or `context_header` is refused at startup.

| Field | Used for |
|-------|----------|
| `name` | name returned by `/api/health` |
| `refusal_message` | error text for blocked input; empty means no topic gate |
| `expert_key_env` | env var holding the key `/api/correct` requires (no key: refinements are refused) |
| `exact_id` | list of exact-ID rules (below); `[]` means semantic search only |
| `chunking`, `requirement_id`, `regions` | optional: how `praxis ingest pdf` chunks a document (see [Loading a document](#loading-a-document)) |

An `exact_id` rule finds references in the question and fetches those chunks
before semantic search:

| Rule field | Meaning |
|------------|---------|
| `collection_match` | collections it applies to: any whose name contains an entry; `"@primary"` is `rag.collection`, `"@all"` is every collection |
| `ref_patterns` | regexes that find references (e.g. `3.13.11`, `AU-6`) in the question |
| `id_pattern` | optional: chunk id to fetch, `{ref}` replaced by the upper-cased reference |
| `metadata_field` | optional: fetch chunks whose metadata field equals the reference |

A rule needs `id_pattern` or `metadata_field`. The lookup runs in every
collection a rule applies to, and the chunks it finds lead the results: the
reranker orders them but cannot push them out of the top k. A bad rule (no
`ref_patterns`, a regex that doesn't compile) refuses at startup, naming the rule.

Two profiles ship:

- `default`: no topic gate. Its exact-ID rule looks up dotted control numbers
  (`3.13.11`) and family-number ids (`AU-6`) by `control_id` metadata in every
  collection.
- `cmmc`: CMMC-Buddy's refusal text, key env and exact-ID rule (control
  numbers by `control_id` metadata, so a lookup only pins a catalog control),
  and the requirement-chunking regions for NIST SP 800-171 Rev. 2 and 800-171A.

Retrieval has a regression set, `verticals/cmmc/cases.yaml`. To measure hit@k
against an index (point it at a copy; Chroma can write on open):

```bash
python tests/retrieval/hit_at_k.py --chroma /path/to/chroma-copy --primary <collection>
```

To add a domain, copy `default.yaml` to `core/config/domains/<id>.yaml`, edit it,
and set `domain: <id>`.

### LLM provider

`llm.provider` is required and explicit; the gateway refuses to start on an
unknown provider, or on `openai_compat` without `base_url`, and names the problem.

| `provider` | Key | Notes |
|------------|-----|-------|
| `anthropic` | `$ANTHROPIC_API_KEY` (or `api_key_env`) | |
| `openai` | `$OPENAI_API_KEY` (or `api_key_env`) | |
| `openai_compat` | `api_key_env`, optional | any OpenAI-compatible server; `base_url` required |

A local model behind llama.cpp's `llama-server`:

```yaml
llm:
  provider: openai_compat
  base_url: http://127.0.0.1:8080/v1
  model: local
  temperature: 0.1
  max_tokens: 512
  max_context_tokens: 2048
  tokenize_url: http://127.0.0.1:8080/tokenize
```

`max_context_tokens` (optional) is the model's total window. When set, the
instruction, passages and question are fitted into `max_context_tokens -
max_tokens`: chunks best first (exact-ID hits, then by score). A chunk that doesn't fit is skipped and filling continues with the next,
so smaller chunks still get in. If no chunk fits at all, the top chunk is
truncated to fit and marked ` [...]`; the context is never empty when retrieval
returned something. Without `max_context_tokens` the context is unchanged.

Tokens are counted with the model's own tokenizer when `tokenize_url` is set
(`openai_compat` only; llama-server's `/tokenize`). Otherwise they are estimated
as characters / `chars_per_token` (default 3). The estimate runs low on some
small-model tokenizers, so set `tokenize_url` for small windows.

## Technical Stack

| Component | Technology |
|-----------|------------|
| Embeddings | SentenceTransformers (all-MiniLM-L6-v2) or nomic-embed-text via Ollama |
| Vector DB | ChromaDB |
| RAG | Hybrid search (exact ID + semantic) |
| LLM | Claude, GPT, or local models |
| MCP | FastMCP (stdio + streamable-HTTP) |

## Live Demos

All three POCs are deployed on Tailscale Funnel:

| Demo | URL | Description |
|------|-----|-------------|
| **J-Mo** | [radarr.tail72df04.ts.net/](https://radarr.tail72df04.ts.net/) | Mortgage underwriting assistant |
| **CMMC-Buddy** | [radarr.tail72df04.ts.net/cmmc](https://radarr.tail72df04.ts.net/cmmc) | CMMC Level 2 compliance assistant |
| **RealPraxis** | [radarr.tail72df04.ts.net/broker](https://radarr.tail72df04.ts.net/broker) | Bay Area real estate assistant |

## Examples

### CMMC-Buddy
Complete CMMC Level 2 compliance assistant with:
- 1,955 framework controls (800-53, 800-171, CSF, FedRAMP) from their OSCAL catalogs
- Microsoft Graph, Azure, Exchange and SharePoint docs fetched from their public repositories

See [examples/cmmc-buddy](./examples/cmmc-buddy/)

### J-Mo
Mortgage underwriting assistant for agency guidelines (Fannie, Freddie, FHA, VA).

See [examples/jmo](./examples/jmo/)

### RealPraxis
Bay Area real estate compliance assistant with city-specific disclosure requirements.

See [examples/real-estate](./examples/real-estate/)

## Quick Start

```bash
# Clone
git clone git@github.com:mmorris35/praxis.git
cd praxis

# Set up an example
cd examples/cmmc-buddy
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Configure
cp config/gateway.yaml.template config/gateway.yaml
# Edit with your API keys

# Ingest & run (every source the vertical lists, through one writer)
praxis ingest fetch cmmc                                   # clones the pinned docs repositories
praxis ingest vertical cmmc --extra <your overlay.tsv>   # or --public-only, for the public rows alone
uvicorn gateway.main:app --host 0.0.0.0 --port 8081
```

## Applicable Domains

```mermaid
flowchart TB
    P((Praxis)) --> C["Compliance"]
    P --> R["Regulatory"]
    P --> L["Legal"]
    P --> T["Technical"]
    P --> M["Medical"]
    
    C --> C1["CMMC"]
    C --> C2["HIPAA"]
    C --> C3["SOC 2"]
    C --> C4["ISO 27001"]
    
    R --> R1["FDA"]
    R --> R2["EPA"]
    R --> R3["Financial"]
    
    L --> L1["Case Law"]
    L --> L2["Contracts"]
    
    T --> T1["Engineering Standards"]
    T --> T2["Building Codes"]
    
    M --> M1["Clinical Guidelines"]
    M --> M2["Diagnostics"]
```

Any field with dense documentation + expert knowledge required = Praxis candidate.

## License

Proprietary. All rights reserved.

## Author

Mike Morris
