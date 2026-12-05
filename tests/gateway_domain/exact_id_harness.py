"""Drive rag.retrieve() against fake collections and record every lookup.

Used by T2 to compare exact-ID behaviour with the snapshot taken from the
gateway at commit 5dc8634 (tests/gateway_domain/fixtures/exact_id_5dc8634.json).
"""

# Ids and control_id values the fake store "has". Anything else returns empty.
KNOWN_IDS = {"CMMC_AC.L2-3.1.1", "CMMC_3.1.2"}
KNOWN_CONTROL_IDS = {"3.1.2", "AC-2"}

SCENARIOS = {
    # primary collection name contains a match substring
    "named_primary": {
        "rag": {"collection": "cmmc-guidelines", "top_k": 12,
                "extra_collections": ["nist-800-53", "msgraph-endpoints"]},
        "query": "How do I assess AC.L2-3.1.1 and 3.1.2, and what maps to AC-2?",
    },
    # primary collection matched only because it is the primary
    "plain_primary": {
        "rag": {"collection": "compliance-kb", "top_k": 12,
                "extra_collections": ["azure-docs", "nist-csf"]},
        "query": "Which evidence covers 3.1.2 and AC-2?",
    },
    # no control references in the question
    "no_refs": {
        "rag": {"collection": "cmmc-guidelines", "top_k": 12, "extra_collections": []},
        "query": "What is an SSP?",
    },
}

_EMPTY = {"documents": [], "ids": [], "metadatas": []}


class FakeCollection:
    def __init__(self, name, log):
        self.name = name
        self.log = log

    def get(self, ids=None, where=None):
        if ids is not None:
            self.log.append([self.name, "ids", ids[0]])
            if ids[0] in KNOWN_IDS:
                return {"documents": [f"doc {ids[0]}"], "ids": [ids[0]],
                        "metadatas": [{"source": self.name, "control_id": ids[0]}]}
            return _EMPTY
        ref = where["control_id"]
        self.log.append([self.name, "where", ref])
        if ref in KNOWN_CONTROL_IDS:
            cid = f"{self.name}:{ref}"
            return {"documents": [f"doc {cid}"], "ids": [cid],
                    "metadatas": [{"source": self.name, "control_id": ref}]}
        return _EMPTY

    def query(self, query_texts, n_results):
        self.log.append([self.name, "query", n_results])
        cid = f"{self.name}:semantic"
        return {"ids": [[cid]], "documents": [["semantic text"]],
                "metadatas": [[{"source": self.name}]], "distances": [[0.5]]}


def run_scenario(rag, scenario):
    """Run one scenario through rag.retrieve with fakes; return a comparable record.

    Order-independent: control refs come out of a set(), so call order varies
    between interpreter runs. Calls and chunk ids are compared sorted.
    """
    cfg = scenario["rag"]
    log = []
    names = [cfg["collection"]] + list(cfg.get("extra_collections", []))
    cols = {n: FakeCollection(n, log) for n in names}
    saved = (rag._load_config, rag._get_collection, rag._rerank)
    rag._load_config = lambda: {"rag": cfg}
    rag._get_collection = lambda name=None: cols[name if name is not None else cfg["collection"]]
    rag._rerank = lambda query, chunks, top_k: chunks[:top_k]
    try:
        chunks = rag.retrieve(scenario["query"])
    finally:
        rag._load_config, rag._get_collection, rag._rerank = saved
    return {
        "calls": sorted(log),
        "chunks": sorted([c["id"], c["source"], c["distance"], c["control_id"]] for c in chunks),
    }
