# Verticals

A vertical is data, not code: a directory `verticals/<id>/` holding

- `gateway.yaml`: the same sections as `core/config/gateway.yaml` (rag, llm, server, review), with `domain: <id>`;
- `domain.yaml`: the vertical's domain profile (same fields and rules as `core/config/domains/*.yaml`; no prompt text);
- `sources.tsv`: one row per corpus source: name, official URL, licence, notes.

Select one with `PRAXIS_VERTICAL=<id>`. Unset, Praxis reads `core/config/gateway.yaml` exactly as before.
The id is lowercase letters, digits and `-`; an unknown id, or a vertical without `gateway.yaml`, is refused by name.
Relative paths in a vertical's `gateway.yaml` (chroma_path, review.path) resolve as they do in core's: from `core/`.
The path is decided in one place, `core/gateway/domain.py` `gateway_config_path()`.
`server.ui_dir` (relative to `core/`) points the gateway at a vertical's UI; unset, it serves `core/ui`.
`/api/correct` and its review file belong to the deployment, not the vertical: each running gateway writes the
review file named by its own `review.path`, and nothing is shared or recalled across verticals (R1).

Who may ask, and what callers do when Praxis is down (`core/gateway/access.py`, read once at startup):
- `server.api_key_file` (optional): an absolute path (or `~`) to a regular file owned by the gateway's user, mode
  0600, not empty. When set, `/api/chat` and `/v1/chat/completions` answer only callers sending
  `Authorization: Bearer <key>` (401 before retrieval or the model runs). Both endpoints use the same check and the
  same citation check. A bad file stops the gateway at startup, by name. Unset: as before (the web UI works open).
- `server.front_end: hearth` marks a Hearth-only vertical (the planner): it must set `api_key_file`, so a copy
  of it never runs open.
- `on_praxis_outage: continue | refuse` (optional): served in every `/api/chat` reply and on `/api/health`, so the
  Hearth hook can check the copy it must hold for when Praxis is down.

What a vertical keeps private (`core/gateway/privacy.py`, read once at startup; a non-boolean is refused by name):
- `log_request_text: false`: no log line carries request text; the injection and refinement lines log its length.
- `review.enabled: false`: `/api/correct` answers 404 before anything is read or written.
- `local_only: true`: `llm.provider` must be `openai_compat` and `llm.base_url` (and `llm.tokenize_url`, if set) an
  http(s) URL on a loopback IP address (a host name is refused); checked at startup and on every model call. It
  also requires `server.api_key_file`. `verticals/med` sets all three.

One cite retry (`llm.cite_retry`, `core/gateway/llm.py` `answer()`, 0 or 1, default 0; anything else is refused at
startup by name): with 1, when the citation check drops every sentence of a non-empty reply, the gateway asks the
model once more in the same conversation, with the one instruction restated as the next user turn, and the second
reply's check is final (at most one retry, so a fully uncited reply costs one extra model call). Both answer endpoints
get it, through the one answer path; `/api/chat` reports `cite_retried`, and the CITE log line carries `retried` and
`dropped_first` (counts only). A reply of only references ("[4]", "Source: [17]", a source's heading copied from the prompt) counts as dropped. The citation check verifies form, not support: a retried sentence that cites [n] may
still not be supported by passage n, so a vertical turns this on only after a support check of retried answers.

Search-query rewrite (`rag.query_rewrite`, `core/gateway/rewrite.py` and `rag.retrieve`, 0 or 1, default 0; anything
else is refused at startup by name): with 1, before searching, the gateway asks the configured model once per question,
with the fixed text `core/config/rewrite.txt`, for up to 3 search queries naming the technical terms a question in
everyday words may be about, and searches the question and those queries over the same collections. The queries only
add: the first `rag.top_k` passages are exactly the ones the question alone gives, in the same order, and after them
come up to `rag.query_rewrite_add` passages (1 to 12, default 6) that only the extra queries found, best score first.
With `llm.max_context_tokens` they only take the room the question's own passages leave.
Exact-ID lookup still reads the user's question only, and exact hits still come first.
One extra model call per question, through the one model path, so `local_only` holds for it. The rewrites only find
passages: they are never shown, never logged, and never sent to the answering prompt, which stays the instruction, the
passages and the user's own question. A failed rewrite call falls back to the question alone. `/api/chat` reports
`rewrites` (a count) and the CITE log line carries `rewrites` and `rewrite_failed` (counts only). Off in every
committed vertical; turning it on is a one-line data change after its own retrieval check.
