# CMMC-Buddy

A Praxis implementation for CMMC Level 2 compliance assessment.

## What's Included

### Foundation Data (Layer 1)
| Source | Controls | File |
|--------|----------|------|
| NIST 800-53 Rev 5 | 1,196 | `800-53-rev5.json` |
| NIST 800-171 Rev 3 (reference) | 130 | `800-171-rev3.json` |
| NIST CSF 2.0 | 219 | `csf-2.0.json` |
| FedRAMP HIGH | 410 | `fedramp-high.json` |
| **Total** | **1,955** | |

All data sourced from official NIST OSCAL repositories.

### NIST SP 800-171 Rev 2 (what CMMC Level 2 assesses)
CMMC Level 2 assesses against NIST SP 800-171 **Rev 2**, whose numbering and
wording differ from Rev 3. Rev 2 and its assessment procedures (SP 800-171A)
are loaded from NIST's PDFs with `praxis ingest pdf --domain cmmc` into their
own collection, `nist-800-171r2`, one chunk per requirement with `control_id` =
the Rev 2 id (`3.1.1`). A re-ingest replaces one source's chunks by its name,
never a whole collection, so it never drops Rev 2. `verticals/cmmc/gateway.yaml` searches the collection
(`rag.extra_collections`), and the cmmc exact-ID rule applies to it (its name
contains `nist`):

```bash
praxis ingest pdf NIST.SP.800-171r2.pdf --collection nist-800-171r2 --domain cmmc \
  --label "800-171 Rev 2" \
  --source-url https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-171r2.pdf
praxis ingest pdf NIST.SP.800-171a.pdf --collection nist-800-171r2 --domain cmmc \
  --label "800-171A" \
  --source-url https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-171a.pdf
```

Rev 3 stays in the index as reference only: its chunks are labeled
`800-171 Rev 3` and carry Rev 3's own ids as published (`03.01.01`), so a
question about `3.1.1` pins only Rev 2 text by exact ID, and a question about
`03.01.01` pins the Rev 3 control.

### Vendor documentation
`docs` rows in `verticals/cmmc/sources.tsv`, each one public repository pinned to
a full commit (Microsoft Graph API v1.0, beta and concepts, the Graph PowerShell
SDK, Azure CLI, Azure Policy, SharePoint PnP, Microsoft365DSC, CISA ScubaGear).
`praxis ingest fetch cmmc` clones them (sparse, no submodules, no LFS, no
symlinks written) into `PRAXIS_DOCS_CACHE`; `praxis ingest vertical cmmc` then
checks each clone (commit, origin, every listed path) and reads only regular
files inside it. Every chunk records `source_url`: the file in its repository
at the pinned commit. The Graph PowerShell SDK's licence reads "All right
reserved", so its row is `unconfirmed` and is skipped unless you pass
`--allow-unconfirmed`.

Retired in XOS C2c (one `docs` source type replaced them):
- `fetch_azure_docs.py`, `ingest_azure_aux.py`, `ingest_azure_monitor.py`,
  `ingest_remaining.py`, `ingest_msgraph_full.py`, `ingest_msgraph.py`. Four of them
  wrote `azure-monitor-sentinel`, each deleting the whole collection first.
  `ingest_msgraph.py` wrote `msgraph-docs` (ids `msgraph_<slug>_<n>`), a subset
  of `msgraph-api-full`; no live store held it.
- `extract_and_load.py`: it deleted and rebuilt ALL of `cmmc-guidelines` from
  eight NIST PDFs in `data/pdfs` (not in the repo), ids `<short>_<NNNN>`
  (e.g. `800-171r2_0001`). The live store's `cmmc-guidelines` (snapshot
  2026-12-14) holds none of those ids: only the OSCAL rows. Rev 2 and 171A go
  through `praxis ingest pdf` (above).
- No public source remains for two collections an older store may hold:
  `azure-monitor-sentinel` (MicrosoftDocs/azure-monitor-docs and
  dataexplorer-docs) and `exchange-powershell` (MicrosoftDocs/office-docs-powershell).
  All three repositories return 404 (read 2026-12-15), so they have no rows and
  can't be rebuilt or cited.

The synthetic CMMC objective "assessor guidance", the hand-extracted Graph
endpoint list, the hand-built CMMC catalog and the 800-171-to-800-53 mapping
(no recorded origin) were removed. To remove their chunks from an index built
before then:

```bash
python ingest/scrub_index.py --chroma data/chroma --dry-run   # counts only
python ingest/scrub_index.py --chroma data/chroma
```

### Refinements (Layer 3)
Set `$CMMC_EXPERT_KEY` to enable `/api/correct`. Refinements are appended to a
local review file for a person to review; they are never sent anywhere and
never reach a prompt or the index.

## Quick Start

```bash
# Create virtual environment
python -m venv .venv
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Configuration is the cmmc vertical: verticals/cmmc/{gateway.yaml, domain.yaml, cases.yaml, ui/}

# Set environment variables
export ANTHROPIC_API_KEY="your-key"
export CMMC_EXPERT_KEY="a-long-random-key"   # enables refinements for review

# Ingest every row of verticals/cmmc/sources.tsv (OSCAL catalogs and pinned docs repositories), from the repo root.
# cmmc requires its source overlay (--extra <overlay.tsv>); --public-only builds the public rows alone, and says so.
praxis ingest fetch cmmc          # clones the docs rows at their pinned commits (network; nothing is ingested)
praxis ingest vertical cmmc --public-only
# NIST SP 800-171 Rev 2 and 800-171A from NIST's PDFs, into nist-800-171r2 (see above)

# Run (core's gateway serves the vertical; loopback by default)
cd core && PRAXIS_VERTICAL=cmmc uvicorn gateway.main:app --host 127.0.0.1 --port 8081
```

## Sample Queries

### Assessment & Evidence
- "How do I assess CMMC objective AC.L2-3.1.1-a?"
- "What Graph API calls do I need for access control assessment?"
- "What are common gaps for session termination controls?"

### Control Mapping
- "How does 800-171 control 3.1.1 map to 800-53?"
- "Which 800-171 controls address MFA?"

### Implementation
- "How do I implement session lock in Microsoft 365?"
- "What Conditional Access policies satisfy AC.L2-3.1.12?"

## Output Format

CMMC-Buddy provides ready-to-run commands in both formats:

### PowerShell (Microsoft Graph SDK)
```powershell
Connect-MgGraph -Scopes "User.Read.All","Directory.Read.All"
Get-MgUser -All -Property displayName,userPrincipalName,signInActivity | 
  Export-Csv -Path "UserInventory.csv"
```

### curl (REST API)
```bash
TOKEN=$(az account get-access-token --resource https://graph.microsoft.com --query accessToken -o tsv)
curl -s -H "Authorization: Bearer $TOKEN" \
  "https://graph.microsoft.com/v1.0/users?\$select=displayName,userPrincipalName" | jq
```

## Data Sources

### Official NIST OSCAL
- https://github.com/usnistgov/oscal-content
- NIST SP 800-53 Rev 5, 800-171 Rev 3 (reference), CSF 2.0. The copies in `data/structured` are identical to
  that repository at commit `bc8a528`; each chunk's `source_url` names the
  published file there and `source_copy` names the copy in this repository.

### NIST SP 800-171 Rev 2 and 800-171A (PDF)
- https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-171r2.pdf
- https://nvlpubs.nist.gov/nistpubs/SpecialPublications/NIST.SP.800-171a.pdf
- Each chunk's `source_url` is the PDF URL with `#page=N`, plus the file's sha256.

### FedRAMP
- `fedramp-high.json` came from GSA/fedramp-automation, which no longer resolves;
  its chunks record the copy in this repository as their source.

## Architecture

See [Praxis Architecture](../../docs/architecture.md) for the full pattern.

## License

Proprietary. Part of Praxis.
