# Verticals

A vertical is data, not code: a directory `verticals/<id>/` holding

- `gateway.yaml`: the same sections as `core/config/gateway.yaml` (rag, llm, server, review), with `domain: <id>`;
- `domain.yaml`: the vertical's domain profile (same fields and rules as `core/config/domains/*.yaml`; no prompt text);
- `sources.tsv`: one row per corpus source: name, official URL, licence, notes.

Select one with `PRAXIS_VERTICAL=<id>`. Unset, Praxis reads `core/config/gateway.yaml` exactly as before.
The id is lowercase letters, digits and `-`; an unknown id, or a vertical without `gateway.yaml`, is refused by name.
Relative paths in a vertical's `gateway.yaml` (chroma_path, review.path) resolve as they do in core's: from `core/`.
The path is decided in one place, `core/gateway/domain.py` `gateway_config_path()`.
