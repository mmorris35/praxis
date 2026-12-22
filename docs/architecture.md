# Praxis Architecture

## Overview

Praxis is a framework for building domain-specific expert systems that combine:
1. Structured knowledge (RAG)
2. Your organization's own documents, ingested as sources
3. Refinements recorded in a local file for review

The prompt sent to the model is exactly three things: one fixed instruction
(`core/config/instruction.txt`, the same for every domain), the retrieved
passages, each with its recorded source and URL, and the user's question.
Nothing hand-written, synthetic or model-generated is indexed as if it were a
source, and no lesson, refinement or wiki page reaches a prompt.

## The Three Layers

### Layer 1: Foundation Data

**Purpose**: Ingest and structure official domain documentation.

**Key Principles**:
- Use structured formats (JSON, OSCAL) over PDFs when available
- One concept per chunk (one control, one objective, one requirement)
- Rich metadata (source, section, ID, title, family)
- Dual ID formats when applicable (e.g., OSCAL + traditional numbering)

**Example (CMMC)**:
- NIST 800-53 Rev 5: 1,196 controls from OSCAL JSON
- NIST 800-171 Rev 3: 130 controls
- NIST CSF 2.0: 219 controls
- FedRAMP HIGH: 410 controls

**This layer is commodity** — anyone with technical skills can ingest documentation.

### Layer 2: Institutional Knowledge (optional)

**Purpose**: Your organization's own documents (policies, runbooks, procedures).

**Rule**: they are ingested like any other source. Each chunk is quoted from a
document and records its file or URL (`source_url`); the index refuses a chunk
without one. Expertise that isn't written down in a document you can cite does
not go into the index.

**Example (CMMC)**: vendor documentation fetched from its public repositories
(Microsoft Graph, Azure, Exchange, SharePoint PnP, CISA ScubaGear), each chunk
pinned to the repository commit it came from.

### Layer 3: Refinement

**Purpose**: Catch wrong answers and fix their cause.

**How it works**:
1. User asks a question
2. System retrieves passages and generates a response that cites them
3. If the response is wrong, an expert submits a refinement
4. The refinement (question and the expert's text, never the model's answer) is appended to a local review file; nothing is sent to any server. Without an expert key configured, refinements are refused
5. A reviewed fix goes into the source documents, which are re-ingested

A refinement is never recalled into a prompt and never indexed.

## Technical Components

### RAG (Retrieval-Augmented Generation)

```
Query → Hybrid Search → Context Assembly → LLM → Response
           ↓
    ┌──────┴──────┐
    │ Exact Match │ → Control IDs
    │ (priority)  │
    └──────┬──────┘
           │
    ┌──────┴──────┐
    │  Semantic   │ → Conceptual similarity
    │   Search    │
    └─────────────┘
```

**Embeddings**: nomic-embed-text via Ollama (768 dimensions)
- Better than ChromaDB default for technical content
- Local/self-hosted option available

**Vector DB**: ChromaDB
- Persistent storage
- Metadata filtering
- Good enough for most use cases

### Refinement review file

`core/gateway/review.py` appends each refinement as one JSON line (fixed fields:
`id`, `time`, `domain`, `question`, `refinement`) to `review.path`. There is no
memory server and no recall: nothing reads refinements back into a prompt.

### LLM Layer

Configurable backend (Claude, GPT, local models).

One instruction for every domain (`core/config/instruction.txt`):

> Answer only from the passages given. End every sentence with the number of the passage it comes from, in square brackets, for example [2]. If the passages don't contain the answer, say so.

No persona, no example commands, no output rules. Domain profiles are data and
cannot set prompt text.

## Data Flow

```
┌─────────────────────────────────────────────────────────────┐
│                      USER QUERY                             │
└─────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────┐
│                     RAG RETRIEVAL                           │
│         (Hybrid search: exact + semantic)                   │
└─────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────┐
│                   CONTEXT ASSEMBLY                          │
│   (Instruction + passages with source URLs + question)      │
└─────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────┐
│                      LLM INFERENCE                          │
│            (Generate response with citations)               │
└─────────────────────────────────────────────────────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────┐
│                       RESPONSE                              │
│                     (With sources)                          │
└─────────────────────────────────────────────────────────────┘
                            │
              ┌─────────────┴─────────────┐
              │    User submits refinement │
              └─────────────┬─────────────┘
                            │
                            ▼
┌─────────────────────────────────────────────────────────────┐
│                   LOCAL REVIEW FILE                         │
│        (Record refinement for review; never recalled)       │
└─────────────────────────────────────────────────────────────┘
```

## Building a New Expert System

1. **Identify the domain** — Dense documentation + expertise gap
2. **Gather foundation data** — Official sources, structured formats preferred
3. **Add your own documents** — Policies, runbooks, procedures you can cite; each chunk records its source.
4. **Configure Praxis** — Set up ingestion, embeddings, LLM
5. **Ingest and test** — Load data, verify retrieval quality
6. **Deploy with refinements enabled** — Wrong answers get recorded for review
7. **Iterate** — Review refinements, fix the source documents, re-ingest

## Deployment Models

### SaaS
- Multi-tenant, shared refinements pool
- Lower friction, recurring revenue
- Refinements benefit all users (network effect)

### On-Premises / Private
- Single-tenant, private refinements
- Higher price point
- Organizations keep their refinements private
- Appeals to security-conscious buyers

### Hybrid
- Free tier: Foundation only (Layer 1)
- Pro tier: Foundation + Expert (Layers 1-2)
- Enterprise: Private deployment, keep refinements (All layers, isolated)
