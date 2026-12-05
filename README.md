# Praxis

**A system for creating expert systems.**

Praxis turns dense documentation into actionable expertise — not a chatbot that quotes manuals, but an expert that knows what actually works and learns from every refinement.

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
Your org's expertise on top of the docs — API mappings, practical shortcuts, what actually works. Not required; you can start with Foundation + Refinements and learn from use.

### Layer 3: Refinements
AMP (Agent Memory Protocol) integration via [Nellie](https://github.com/mmorris35/nellie). Experts refine responses, and those refinements persist for every future query. Nellie is optional — Praxis operates fully on Layers 1 and 2 without it. Nellie enables the Layer 3 refinement flywheel for continuous learning.

The more the system is used, the smarter it gets.

## How It Works

```mermaid
flowchart LR
    Q["🔍 Query"] --> R{"Recall"}
    R -->|Check refinements| N[("Nellie")]
    R --> S["Search"]
    S -->|Hybrid search| V[("ChromaDB")]
    V --> C["Context Assembly"]
    N --> C
    C --> L["LLM"]
    L --> A["💬 Answer"]
    A --> U{"User"}
    U -.->|Refine| N
```

## Wiki Mode

**Auto-generate a browsable, interlinked knowledge wiki from your three-layer knowledge base.**

Wiki Mode transforms your expert system's ChromaDB into a structured, discoverable wiki with automatic interlinking and knowledge graph metadata. Perfect for knowledge exploration, onboarding, and gap analysis.

### Features

- **Automated wiki generation** from ChromaDB knowledge chunks
- **Three-layer visibility annotations** — Foundation, Institutional, Refinement layers marked on every page
- **Automatic interlinking** with [[wikilinks]] across related concepts
- **Knowledge graph metadata** (graph.json, link-map.json) for visualization
- **Bidirectional RAG** — generated wiki pages feed back into ChromaDB for retrieval
- **Incremental updates** — only regenerate pages affected by new refinements
- **Multiple export formats** — serve locally, export for distribution, or browse with included HTTP server

### Quick Start

```bash
# Generate wiki from current knowledge base
praxis wiki generate --output wiki/

# Serve locally at http://localhost:8080
praxis wiki serve --wiki-dir wiki/

# Update wiki when refinements arrive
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
- `--no-feedback` — Skip re-ingesting wiki pages into ChromaDB
- `--verbose, -v` — Enable verbose logging

**Pipeline:**
1. Extract chunks from ChromaDB
2. Cluster by concept (control_id, title)
3. Generate markdown pages via LLM distillation (the gateway's `llm` section in
   `core/config/gateway.yaml`: same provider and model as answers, so a local
   `openai_compat` model keeps the wiki offline too)
4. Inject wikilinks across related concepts
5. Build knowledge graph (graph.json, link-map.json)
6. Upsert wiki pages back into ChromaDB for retrieval

#### `praxis wiki update`
Incrementally updates only pages affected by new refinements.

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

After generation, new refinements automatically flow into the wiki:

```
Nellie (refinement) → ChromaDB (chunk added) → wiki update → affected pages regenerated → wiki pages re-ingested
```

The `--no-feedback` flag on generate skips the final re-ingest step if you want to manually validate before updating RAG retrieval.

## The Flywheel

Refinements compound over time. Each one makes the system smarter.

```mermaid
flowchart LR
    USE["Use system"] --> GAP["Spot gap"]
    GAP --> REFINE["Submit refinement"]
    REFINE --> STORE["Store in Nellie"]
    STORE --> RECALL["Recall next time"]
    RECALL --> BETTER["Better answer"]
    BETTER --> USE
```

| Timeline | Refinements | Result |
|----------|-------------|--------|
| Week 1 | ~50 | ~85% accuracy |
| Month 1 | 200+ | Handles edge cases |
| Month 6 | 500+ | Institutional knowledge that can't be replicated |

## MCP Server

**Expose your expert system as tools for Claude Code, VS Code, and other MCP-capable agents.**

The MCP server wraps the RAG retrieval pipeline as standard MCP tools — any agent can query your knowledge base without going through the chat web UI.

### Tools

| Tool | Description |
|------|-------------|
| `knowledge_search` | Semantic search across your knowledge base. Returns ranked passages with source attribution. |
| `list_domains` | List available ChromaDB collections so agents know what's queryable. |

### Usage

```bash
# stdio transport (Claude Code, local editors)
praxis mcp stdio

# streamable-HTTP transport (shared instances, remote agents)
praxis mcp http --port 8790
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

Agents get `knowledge_search` as a tool — they call it instead of guessing at API syntax, compliance requirements, or domain-specific patterns. Results include source attribution so the agent can cite its answers.

## Domains

The gateway (`core/gateway`) holds no domain knowledge. Everything a domain
changes lives in a profile, `core/config/domains/<id>.yaml`, selected with
`domain: <id>` in `core/config/gateway.yaml`. `domain:` is required, like
`llm.provider`: the gateway and the MCP server refuse to start without it.

| Field | Used for |
|-------|----------|
| `name` | name returned by `/api/health` |
| `system_prompt` | LLM system prompt |
| `refusal_message` | error text for blocked input; empty means no topic gate |
| `refinement_tags` | default tags on `/api/correct` |
| `expert_key_env` | env var holding the refinement key |
| `amp_agent`, `amp_tags`, `amp_title_prefix` | AMP agent name, lesson tags and lesson title prefix |
| `exact_id` | list of exact-ID rules (below); `[]` means semantic search only |
| `context_header` | optional heading over the retrieved passages in the user message (default `Sources`) |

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

- `default` answers only from the retrieved passages, cites source numbers, and
  says so when the passages don't hold the answer. No topic gate. Its exact-ID
  rule looks up dotted control numbers (`3.13.11`) and family-number ids (`AU-6`)
  by `control_id` metadata in every collection.
- `cmmc` is CMMC-Buddy's persona, refusal text, tags, key env and exact-ID rule,
  carried over unchanged.

Retrieval has a regression set, `tests/retrieval/cases.yaml`. To measure hit@k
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
system prompt, context and question are fitted into `max_context_tokens -
max_tokens`: lessons first, then chunks best first (exact-ID hits, then by
score). A chunk that doesn't fit is skipped and filling continues with the next,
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
| Memory | [Nellie](https://github.com/mmorris35/nellie) (AMP implementation) |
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
- 1,955 framework controls (800-53, 800-171, CSF, FedRAMP)
- 320 CMMC objectives mapped to Microsoft Graph API calls
- PowerShell and curl commands for evidence collection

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

# Ingest & run
python -m ingest.ingest_full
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
