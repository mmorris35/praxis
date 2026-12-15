# J-Mo — Mortgage Underwriting Compliance Assistant

J-Mo helps mortgage underwriters navigate lending guidelines, agency requirements, and compliance rules.

## Status: Ready to Run

### Layer 1 (Foundation) — Included
| Source | File | Size |
|--------|------|------|
| FHA Handbook 4000.1 | `data/pdfs/FHA_Handbook_4000.1.pdf` | 6.7MB |
| Freddie Mac Seller/Servicer Guide | `data/pdfs/Freddie_Mac_Seller_Servicer_Guide.pdf` | 31MB |
| USDA HB-1-3555 Guaranteed Loan | `data/pdfs/USDA_HB-1-3555_Guaranteed_Loan.pdf` | 6.8MB |

**After ingestion: 4,416 chunks** in ChromaDB

### Layer 1 (Foundation) — Still Needed
- ⏳ Fannie Mae Selling Guide
- ⏳ VA Lender's Handbook
- ⏳ TRID/TILA-RESPA requirements

### Layer 2 (Expert Translation) — Needed
The "what underwriters actually check" mappings:
- Common file deficiencies that cause suspensions
- Condition clearing requirements
- AUS findings interpretation (DU/LP)
- Income calculation methods by employment type

### Layer 3 (Refinement) — Ready
Set `$JMO_EXPERT_KEY` to enable `/api/correct`. Refinements are appended to a
local review file (`verticals/jmo/data/refinements-for-review.jsonl`) for a person to review;
they are never sent anywhere and never reach a prompt or the index. The prompt is the shared Praxis instruction
(`core/config/instruction.txt`), the passages (each with its PDF URL and page)
and the question.

## Quick Start

jmo is a vertical: its configuration is data in `verticals/jmo/` (gateway.yaml, domain.yaml, sources.tsv,
cases.yaml, ui/), and Praxis's own gateway serves it. jmo's separate copy of the gateway was retired.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.lock        # exact pins
export ANTHROPIC_API_KEY=...            # llm.provider is anthropic (verticals/jmo/gateway.yaml)

# Ingest with Praxis's ingest, one PDF at a time, URL and label from verticals/jmo/sources.tsv
PRAXIS_VERTICAL=jmo python praxis_cli.py ingest pdf examples/jmo/data/pdfs/FHA_Handbook_4000.1.pdf \
  --collection jmo-guidelines --label FHA_Handbook_4000.1 \
  --source-url https://www.hud.gov/sites/dfiles/OCHCO/documents/4000.1hsgh.pdf
# (likewise USDA_HB-1-3555_Guaranteed_Loan; Freddie Mac waits on its licence row)

# Run
cd core && PRAXIS_VERTICAL=jmo uvicorn gateway.main:app --host 127.0.0.1 --port 8081
```

## Example Queries

- "What is the minimum borrower contribution for FHA?"
- "What is the maximum LTV for Freddie Mac cash-out refinance?"
- "Gift fund documentation requirements for conventional?"
- "How do I calculate rental income from a departing residence?"

## One ingest path
jmo's own loaders (extract_and_load.py, load_batch.py, download.py) were retired in XOS P1d. Measured on the 17
cases in verticals/jmo/cases.yaml with the same retrieval: Praxis page chunks 14/17 and jmo's section-aware
~600-token chunks 14/17, with the same misses and nearly the same chunk size (2,157 vs 2,212 characters). The one
thing lost is jmo's section-heading label on each chunk. The source URLs live once, in verticals/jmo/sources.tsv.

## Architecture

Same three-layer Praxis pattern as CMMC-Buddy:
- **Layer 1**: PDF guidelines → page chunks (`praxis ingest pdf`) → ChromaDB
- **Layer 2**: Expert translation (needed)
- **Layer 3**: refinements recorded for review (ready)

## License

Proprietary. Part of Praxis.
