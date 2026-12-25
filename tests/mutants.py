#!/usr/bin/env python3
"""Mutation check for the domain-profile / provider / context-budget / retrieval
twins, the suggestion-scrub guards G1-G4, PDF ingest (I1) and the 800-171
Rev 3 label (I2).

For each mutant: copy the repo to a temp dir, apply the mutant there, run the
whole test suite, and require that every named twin FAILS. The working tree is
never modified; the temp copy is deleted afterwards. Also checks that the named
twins pass on the unmutated copy.

    python tests/mutants.py        # exit 0 = every mutant killed by its twin
"""

import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MUTANTS = [
    {
        "id": "M1",
        "what": "the instruction gains a persona",
        "file": "core/gateway/domain.py",
        "old": '    return INSTRUCTION_FILE.read_text(encoding="utf-8").strip()\n',
        "new": ('    return "You are an expert compliance assistant. "'
                ' + INSTRUCTION_FILE.read_text(encoding="utf-8").strip()\n'),
        "twins": ["test_t1_default_prompt_sent", "test_g4_prompt_snapshot"],
    },
    {
        "id": "M2",
        "what": "the key-sniffing order comes back",
        "file": "core/gateway/llm.py",
        "old": '    provider = cfg.get("provider")\n',
        "new": ('    provider = ("anthropic" if os.environ.get("ANTHROPIC_API_KEY") else "openai"'
                ' if os.environ.get("OPENAI_API_KEY") else cfg.get("provider"))\n'),
        "twins": ["test_t4_openai_compat_hits_local_server_once",
                  "test_t5_check_config_refuses_by_name",
                  "test_t5_gateway_refuses_at_startup"],
    },
    {
        "id": "M3",
        "what": "G3: the core gateway feeds recorded refinements into the prompt",
        "file": "core/gateway/main.py",
        "old": "    context, chunks = build_context(question, chunks)\n",
        "new": ("    context, chunks = build_context(question, chunks)\n"
                "    import pathlib as _pl\n"
                "    _p = _pl.Path(review_path())\n"
                "    context = (_p.read_text() if _p.exists() else '') + context\n"),
        "twins": ["test_g3_core_prompt_has_no_lesson_refinement_or_wiki"],
    },
    {
        "id": "M4",
        "what": "budget filling stops at the first chunk that does not fit",
        "file": "core/gateway/context.py",
        "old": "            continue\n        kept_idx = trial_idx",
        "new": "            break\n        kept_idx = trial_idx",
        "twins": ["test_t6_budget_skips_a_big_chunk_and_keeps_filling"],
    },
    {
        "id": "M5",
        "what": "exact-ID lookups run only in the primary collection",
        "file": "core/gateway/rag.py",
        "old": '        for rule in _exact_id_rules(col_name, cfg["collection"]):\n',
        "new": ('        for rule in (_exact_id_rules(col_name, cfg["collection"])'
                ' if col_name == cfg["collection"] else []):\n'),
        "twins": ["test_t8_exact_id_in_non_primary_collection",
                  "test_t8_every_reference_every_collection",
                  "test_t2_exact_id_behaviour_matches_5dc8634"],
    },
    {
        "id": "M6",
        "what": "the wiki generator calls Anthropic directly",
        "file": "core/wiki/generator.py",
        "old": "        content = asyncio.run(llm.complete(prompt, max_tokens=self.config.max_tokens))\n",
        "new": ("        import anthropic\n"
                "        content = anthropic.Anthropic(api_key=\"unused\").messages.create(\n"
                "            model=\"claude-sonnet-4-20250514\", max_tokens=self.config.max_tokens,\n"
                "            messages=[{\"role\": \"user\", \"content\": prompt}],\n"
                "        ).content[0].text\n"),
        "twins": ["test_t10_wiki_page_uses_configured_provider",
                  "test_t10_no_direct_vendor_client_in_core"],
    },
    {
        "id": "M7",
        "what": "G1: the index guard lets a chunk without source_url through",
        "file": "core/ingest/guard.py",
        "old": "    if missing:\n",
        "new": "    if False:\n",
        "twins": ["test_g1_refuses_chunk_without_source_url"],
    },
    {
        "id": "M8",
        "what": "G1: MCP ingest_documents stops recording source_url",
        "file": "core/mcp/server.py",
        "old": '                "source_url": c["source_url"],\n',
        "new": "",
        "twins": ["test_every_chunk_records_source_url"],
    },
    {
        "id": "M9",
        "what": "G1: an ingest path writes to the index directly, around the guard",
        "file": "core/mcp/server.py",
        "old": "        add_chunks(\n            col,\n            ids=",
        "new": "        col.add(\n            ids=",
        "twins": ["test_g1_every_index_write_goes_through_the_guard"],
    },
    {
        "id": "M10",
        "what": "G2: a placeholder from the curated PowerShell docs comes back",
        "file": "core/ingest/docs.py",
        "old": "class DocsError(ValueError):\n",
        "new": 'class DocsError(ValueError):\n    # Connect-MgGraph -TenantId "YOUR_TENANT_ID"\n',
        "twins": ["test_g2_no_placeholder_or_credential_literals"],
    },
    {
        "id": "M12",
        "what": "G4: the prompt gains an output rule after the question",
        "file": "core/gateway/llm.py",
        "old": '    return f"## Sources\\n\\n{context}\\n\\n## Question\\n\\n{question}"\n',
        "new": ('    return f"## Sources\\n\\n{context}\\n\\n## Question\\n\\n{question}'
                '\\n\\nAlways give PowerShell and curl."\n'),
        "twins": ["test_g4_prompt_snapshot", "test_t11_passages_heading_is_fixed"],
    },
    {
        "id": "M13",
        "what": "the [Source n] header loses the passage's source URL",
        "file": "core/gateway/rag.py",
        "old": 'c.get("section"), where_from(c)) if x)',
        "new": 'c.get("section")) if x)',
        "twins": ["test_g4_prompt_snapshot"],
    },
    {
        "id": "M14",
        "what": "D4: ingest_documents is exposed over HTTP",
        "file": "core/mcp/server.py",
        "old": "    server.tool(knowledge_search)\n    return server\n",
        "new": "    server.tool(knowledge_search)\n    server.tool(ingest_documents)\n    return server\n",
        "twins": ["test_http_exposes_knowledge_search_only_behind_the_token"],
    },
    {
        "id": "M15",
        "what": "D4: the HTTP transport binds every interface by default",
        "file": "core/mcp/cli.py",
        "old": '@click.option("--host", default="127.0.0.1"',
        "new": '@click.option("--host", default="0.0.0.0"',
        "twins": ["test_http_binds_loopback_by_default_with_the_token"],
    },
    {
        "id": "M16",
        "what": "D3: the wiki generator distills wiki pages again",
        "file": "core/wiki/generator.py",
        "old": "                if is_wiki_chunk(doc_id, meta):  # never distill model output again\n",
        "new": "                if False:\n",
        "twins": ["test_d3_generator_never_reads_wiki_chunks"],
    },
    {
        "id": "M17",
        "what": "G3: semantic search returns wiki pages again",
        "file": "core/gateway/rag.py",
        "old": '        if is_wiki_chunk(chunk_id, results["metadatas"][0][i]):\n',
        "new": "        if False:\n",
        "twins": ["test_g3_core_prompt_has_no_lesson_refinement_or_wiki"],
    },
    {
        "id": "M18",
        "what": "R1: /api/correct sends the refinement to a memory server again (core)",
        "file": "core/gateway/main.py",
        "old": '        record_id = review.record(review_path(), get_domain()["name"], req.question, req.refinement)\n',
        "new": ('        record_id = review.record(review_path(), get_domain()["name"], req.question, req.refinement)\n'
                "        try:\n"
                "            import requests as _rq\n"
                "            _rq.post(\"http://127.0.0.1:8765/mcp/invoke\", timeout=2,\n"
                "                     json={\"name\": \"add_lesson\", \"arguments\": {\"content\": req.refinement}})\n"
                "        except Exception:\n"
                "            pass\n"),
        "twins": ["test_r1_core_refinement_is_local_only"],
    },
    {
        "id": "M20",
        "what": "R1: /api/correct is open again when no expert key is configured",
        "file": "core/gateway/main.py",
        "old": "    if not EXPERT_KEY:\n",
        "new": "    if False:\n",
        "twins": ["test_r1_core_refuses_without_the_key"],
    },
    {
        "id": "M21",
        "what": "PDF ingest: a requirement chunk ends at the page break again",
        "file": "core/ingest/pdf.py",
        "old": "            if current is not None:\n",
        "new": "            if current is not None and page == current[1]:\n",
        "twins": ["test_i1_requirement_split_across_page_break_is_one_chunk"],
    },
    {
        "id": "M22",
        "what": "PDF ingest: requirement chunks lose their control_id",
        "file": "core/ingest/pdf.py",
        "old": '            meta["control_id"] = c["control_id"]\n',
        "new": "            pass\n",
        "twins": ["test_i1_requirement_split_across_page_break_is_one_chunk",
                  "test_i1_r2_lookup_returns_r2_and_171a_chunks"],
    },
    {
        "id": "M23",
        "what": "R1: requirement chunking ignores the declared regions",
        "file": "core/ingest/pdf.py",
        "old": "        if inside:\n",
        "new": "        if rx is not None:\n",
        "twins": ["test_i1_r1_appendix_table_stays_a_page_chunk"],
    },
    {
        "id": "M24",
        "what": "R2: objective ids (3.1.1[a]) become control_ids",
        "file": "verticals/cmmc/domain.yaml",
        "old": "requirement_id: '^(\\d+\\.\\d+\\.\\d+) '\n",
        "new": "requirement_id: '^(\\d+\\.\\d+\\.\\d+\\S*)'\n",
        "twins": ["test_i1_r2_lookup_returns_r2_and_171a_chunks"],
    },
    {
        "id": "M25",
        "what": "I2: Rev 3 is relabeled back to 800-171 with Rev 2-style ids (3.1.1)",
        "file": "verticals/cmmc/sources.tsv",
        "old": "\toscal\texamples/cmmc-buddy/data/structured/800-171-rev3.json\tpublished\t",
        "new": "\toscal\texamples/cmmc-buddy/data/structured/800-171-rev3.json\t\t",
        "twins": ["test_i2_rev3_chunk_is_labeled_rev3_with_its_own_id",
                  "test_i2_rev2_question_never_pins_rev3"],
    },
    {
        "id": "M26",
        "what": "I2/R1: Rev 2 is ingested into cmmc-guidelines, beside the oscal rows, not its own collection",
        "file": "examples/cmmc-buddy/README.md",
        "old": "praxis ingest pdf NIST.SP.800-171r2.pdf --collection nist-800-171r2 ",
        "new": "praxis ingest pdf NIST.SP.800-171r2.pdf --collection cmmc-guidelines ",
        "twins": ["test_i2_r1_oscal_reingest_keeps_rev2"],
    },
    {
        "id": "V1",
        "what": "the vertical id check is dropped (path traversal into PRAXIS_VERTICAL)",
        "file": "core/gateway/domain.py",
        "old": "    if not VERTICAL_ID.match(vid):\n",
        "new": "    if False:\n",
        "twins": ["test_v1_bad_id_refused"],
    },
    {
        "id": "V2",
        "what": "PRAXIS_VERTICAL is ignored (core config always)",
        "file": "core/gateway/domain.py",
        "old": '    path = VERTICALS_DIR / vid / "gateway.yaml" if vid else CONFIG_DIR / "gateway.yaml"\n',
        "new": '    path = CONFIG_DIR / "gateway.yaml"\n',
        "twins": ["test_v1_jmo_selects_vertical_files"],
    },
    {
        "id": "V3",
        "what": "a second copy of the gateway.yaml path comes back (llm.py)",
        "file": "core/gateway/llm.py",
        "old": "        with open(gateway_config_path()) as f:  # the one resolver (verticals or core), domain.py\n",
        "new": '        with open(Path(__file__).parent.parent / "config" / "gateway.yaml") as f:\n',
        "twins": ["test_v1_gateway_path_decided_in_one_place"],
    },
    {
        "id": "V4",
        "what": "server.ui_dir is ignored (every vertical served core's UI)",
        "file": "core/gateway/main.py",
        "old": "    path = (base / rel).resolve()\n",
        "new": '    path = base / "ui"\n',
        "twins": ["test_v1_jmo_serves_its_own_ui"],
    },
    {
        "id": "V5",
        "what": "server.ui_dir is no longer contained (a stray ../.. serves the repo root)",
        "file": "core/gateway/main.py",
        "old": "    if not any(path == a or a in path.parents for a in allowed):\n",
        "new": "    if False:\n",
        "twins": ["test_v1_ui_dir_only_core_ui_or_active_vertical_ui"],
    },
    {
        "id": "V6",
        "what": "ui_dir may be anywhere in core/ again (config, logs, source served)",
        "file": "core/gateway/main.py",
        "old": '    allowed = [(base / "ui").resolve()] + ',
        "new": '    allowed = [base.resolve()] + ',
        "twins": ["test_v1_ui_dir_only_core_ui_or_active_vertical_ui"],
    },
    {
        "id": "C1",
        "what": "the citation check passes everything through",
        "file": "core/gateway/cite.py",
        "old": "            if _cited(s, n_sources) and _says_something(s, known):\n",
        "new": "            if True:\n",
        "twins": ["test_p2_uncited_sentence_dropped", "test_p2_api_chat_applies_the_check"],
    },
    {
        "id": "C2",
        "what": "a citation to a passage that wasn't given counts",
        "file": "core/gateway/cite.py",
        "old": "    return bool(spans) and all(1 <= lo <= hi <= n_sources for lo, hi in spans)\n",
        "new": "    return bool(spans)\n",
        "twins": ["test_p2_citation_to_a_passage_not_given_is_dropped", "test_p2_openai_compat_applies_the_check"],
    },
    {
        "id": "C3",
        "what": "/v1/chat/completions answers around the check",
        "file": "core/gateway/main.py",
        "old": "    response, dropped, retried, dropped_first = await answer(user_msg, context, len(chunks))\n",
        "new": ("    from gateway.llm import chat\n"
                "    response, dropped, retried, dropped_first = await chat(user_msg, context), 0, False, 0\n"),
        "twins": ["test_p2_openai_compat_applies_the_check", "test_p2_one_answer_path"],
    },
    {
        "id": "C4",
        "what": "a sentence may end before a lower-case word again (e.g. a key)",
        "file": "core/gateway/cite.py",
        "old": '_BOUNDARY = re.compile(r"[.!?]\\s+(?=[A-Z0-9\\[])")\n',
        "new": '_BOUNDARY = re.compile(r"[.!?]\\s+(?=\\S)")\n',
        "twins": ["test_p2_abbreviations_and_lowercase_never_split"],
    },
    {
        "id": "C5",
        "what": "the abbreviation list is ignored (Rev. 2 splits)",
        "file": "core/gateway/cite.py",
        "old": "        if word and word.group(1).lower().rstrip(\".\") in _abbreviations():\n",
        "new": "        if False:\n",
        "twins": ["test_p2_abbreviations_and_lowercase_never_split"],
    },
    {
        "id": "C6",
        "what": "citation ranges are expanded into lists again",
        "file": "core/gateway/cite.py",
        "old": "        yield (ends[0], ends[-1])\n",
        "new": "        nums = list(range(ends[0], ends[-1] + 1)) or ends\n        yield (min(nums), max(nums))\n",
        "twins": ["test_p2_huge_or_reversed_range_is_cheap_and_dropped"],
    },
    {
        "id": "C8",
        "what": "the parenthesised (Source n) form is not read",
        "file": "core/gateway/cite.py",
        "old": '_CITE = re.compile(r"\\[(?:Sources?\\s*)?" + _NUMS + r"\\]|\\(Sources?\\s+" + _NUMS + r"\\)", re.IGNORECASE)\n',
        "new": '_CITE = re.compile(r"\\[(?:Sources?\\s*)?" + _NUMS + r"\\]", re.IGNORECASE)\n',
        "twins": ["test_p2_parenthesised_source_citation_counts"],
    },
    {
        "id": "C9",
        "what": "a bare parenthesised number counts as a citation",
        "file": "core/gateway/cite.py",
        "old": 'r"\\]|\\(Sources?\\s+" + _NUMS',
        "new": 'r"\\]|\\((?:Sources?\\s+)?" + _NUMS',
        "twins": ["test_p2_parenthesised_source_out_of_range_or_bare_number_is_not_a_citation"],
    },
    {
        "id": "C10",
        "what": "any text starting (Source counts as a citation",
        "file": "core/gateway/cite.py",
        "old": "    return bool(spans) and all(1 <= lo <= hi <= n_sources for lo, hi in spans)\n",
        "new": "    return \"(source\" in sentence.lower() or (bool(spans) and all(1 <= lo <= hi <= n_sources for lo, hi in spans))\n",
        "twins": ["test_p2_parenthesised_form_keeps_every_range_rule"],
    },
    {
        "id": "C11",
        "what": "a citation alone is an answer again",
        "file": "core/gateway/cite.py",
        "old": "            if _cited(s, n_sources) and _says_something(s, known):\n",
        "new": "            if _cited(s, n_sources):\n",
        "twins": ["test_p7_only_references_is_no_answer", "test_p7_the_answer_path_and_the_retry"],
    },
    {
        "id": "C12",
        "what": "a source's heading line copied from the prompt is an answer again",
        "file": "core/gateway/cite.py",
        "old": "        if _CITE.match(body.lstrip(\" *_>\")) and tuple(_words(body, known)) in headings:",
        "new": "        if False:",
        "twins": ["test_p7_a_copied_source_heading_is_no_answer"],
    },
    {
        "id": "C13",
        "what": "the answer path does not hand the prompt's passages to the check",
        "file": "core/gateway/llm.py",
        "old": "    checked, dropped = check(reply, n_sources, no_citation, context=context)\n    dropped_first",
        "new": "    checked, dropped = check(reply, n_sources, no_citation, context=\"\")\n    dropped_first",
        "twins": ["test_p7_the_answer_path_and_the_retry"],
    },
    {
        "id": "C14",
        "what": "short real answers are dropped as bare references (three words needed)",
        "file": "core/gateway/cite.py",
        "old": "    return any(w not in _reference_words() for w in _words(sentence, known))\n",
        "new": "    return sum(w not in _reference_words() for w in _words(sentence, known)) >= 3\n",
        "twins": ["test_p7_a_short_real_answer_stays"],
    },
    {
        "id": "C16",
        "what": "an answer that is the name of its source is taken for a copied heading",
        "file": "core/gateway/cite.py",
        "old": "        if _CITE.match(body.lstrip(\" *_>\")) and tuple(",
        "new": "        if tuple(",
        "twins": ["test_p7_an_answer_that_is_the_name_of_its_source_stays"],
    },
    {
        "id": "C17",
        "what": "any address counts as nothing, not only the sources' own",
        "file": "core/gateway/cite.py",
        "old": "for m in _URL.finditer(text)) if u not in known]\n",
        "new": "for m in _URL.finditer(text)) if False]\n",
        "twins": ["test_p7_an_address_the_passage_gives_is_an_answer_and_the_sources_own_is_not"],
    },
    {
        "id": "C15",
        "what": "the list of reference words is not read (Source: [17] is an answer)",
        "file": "core/gateway/cite.py",
        "old": '        _reference = {str(w).lower() for w in data.get("reference_words", [])}\n',
        "new": "        _reference = set()\n",
        "twins": ["test_p7_only_references_is_no_answer"],
    },
    {
        "id": "C7",
        "what": "code fences are checked line by line again (half fences left)",
        "file": "core/gateway/cite.py",
        "old": '        if line.lstrip().startswith("```"):\n            fence = [line]\n            continue\n',
        "new": "",
        "twins": ["test_p2_code_fence_is_one_unit"],
    },
    {
        "id": "V7",
        "what": "a vertical's profile is no longer found by `domain: <id>` alone",
        "file": "core/gateway/domain.py",
        "old": '    if not path.is_file() and VERTICAL_ID.match(domain_id) and (VERTICALS_DIR / domain_id / "domain.yaml").is_file():\n',
        "new": "    if False:\n",
        "twins": ["test_v1_vertical_profile_found_without_pr_vertical", "test_t2_profile_strings_match_5dc8634"],
    },
    {
        "id": "S1",
        "what": "any distribution may provide source plugins again (no allow-list)",
        "file": "core/ingest/sources.py",
        "old": "        if dist not in allowed:\n",
        "new": "        if False:\n",
        "twins": ["test_c2_unlisted_plugin_distribution_refused"],
    },
    {
        "id": "S2",
        "what": "a plugin for another api version is accepted",
        "file": "core/ingest/sources.py",
        "old": '        if getattr(adapter, "api", None) != API:\n',
        "new": "        if False:\n",
        "twins": ["test_c2_plugin_api_mismatch_refused"],
    },
    {
        "id": "S3",
        "what": "a plugin may shadow a built-in type",
        "file": "core/ingest/sources.py",
        "old": "        if name in adapters:\n",
        "new": "        if False:\n",
        "twins": ["test_c2_plugin_shadowing_builtin_refused"],
    },
    {
        "id": "S4",
        "what": "a vertical that requires an overlay is ingested without one, silently",
        "file": "core/ingest/sources.py",
        "old": '    if (cfg.get("ingest") or {}).get("requires_overlay") and not public_only:\n',
        "new": "    if False:\n",
        "twins": ["test_c2_requires_overlay_refused_without_extra"],
    },
    {
        "id": "S5",
        "what": "a row of an unknown type is skipped silently",
        "file": "core/ingest/sources.py",
        "old": '        if r["type"] not in adapters:\n            raise SourceError(',
        "new": '        if r["type"] not in adapters:\n            continue\n            raise SourceError(',
        "twins": ["test_c2_unknown_type_refused"],
    },
    {
        "id": "S6",
        "what": "an unconfirmed licence is ingested without --allow-unconfirmed",
        "file": "core/ingest/sources.py",
        "old": '        if r["licence"].strip().lower().startswith("unconfirmed") and not allow_unconfirmed:\n',
        "new": "        if False:\n",
        "twins": ["test_c2_unconfirmed_licence_refused_unless_allowed_or_skipped"],
    },
    {
        "id": "S7",
        "what": "the adapter chooses the replace scope again (the writer takes it from the chunks, not the row)",
        "file": "core/ingest/sources.py",
        "old": '        done.append((row["name"], replace_chunks(open_collection(collection), row["name"], ids, docs, metas)))\n',
        "new": '        done.append((row["name"], replace_chunks(open_collection(collection), (metas[0] if metas else {}).get("source", row["name"]), ids, docs, metas)))\n',
        "twins": ["test_c2_adapter_targeting_another_source_refused_and_it_survives"],
    },
    {
        "id": "S8",
        "what": "a chunk naming another source is written (the writer's per-chunk check is gone)",
        "file": "core/ingest/guard.py",
        "old": "    if wrong:\n        raise ValueError(f\"refusing to write {len(wrong)}",
        "new": "    if False:\n        raise ValueError(f\"refusing to write {len(wrong)}",
        "twins": ["test_c2_adapter_targeting_another_source_refused_and_it_survives",
                  "test_c2_mismatched_chunk_refused_before_any_delete"],
    },
    {
        "id": "S9",
        "what": "duplicate row names and files across sources.tsv and overlays pass (a second row replaces the first)",
        "file": "core/ingest/sources.py",
        "old": "            if value in seen:\n",
        "new": "            if False:\n",
        "twins": ["test_c2_duplicate_name_across_overlay_refused_before_any_write",
                  "test_c2_one_file_under_two_rows_refused"],
    },
    {
        "id": "S10",
        "what": "an oscal row whose file is not a JSON inside the repo is accepted",
        "file": "core/ingest/sources.py",
        "old": '        if not path or path.suffix.lower() != ".json" or not path.is_file() or ROOT not in path.parents:\n',
        "new": "        if False:\n",
        "twins": ["test_c2_oscal_row_checks"],
    },
    {
        "id": "S11",
        "what": "an oscal row with an unknown ids mode is accepted (and silently normalised)",
        "file": "core/ingest/sources.py",
        "old": '        if (row.get("ids") or "").strip() not in ("", "normalized", "published"):\n',
        "new": "        if False:\n",
        "twins": ["test_c2_oscal_row_checks"],
    },
    {
        "id": "S12",
        "what": "cmmc no longer requires its overlay: a public-only build passes silently",
        "file": "verticals/cmmc/gateway.yaml",
        "old": "  requires_overlay: true\n",
        "new": "  requires_overlay: false\n",
        "twins": ["test_c2_cmmc_requires_its_overlay"],
    },
    {
        "id": "S13",
        "what": "an overlay with no rows satisfies requires_overlay (a dummy file waives W2)",
        "file": "core/ingest/sources.py",
        "old": "        if not any(f != files[0] for f, _ in tagged):\n",
        "new": "        if False:\n",
        "twins": ["test_c2_cmmc_requires_its_overlay"],
    },
    {
        "id": "D1",
        "what": "a symlink git tracks in a third-party clone is read (its target text ingested)",
        "file": "core/ingest/docs.py",
        "old": '        if mode in ("120000", "160000"):\n',
        "new": "        if False:\n",
        "twins": ["test_c2c_symlink_in_the_clone_refused_and_fetch_writes_none"],
    },
    {
        "id": "D2",
        "what": "a file that is a symlink on disk, or resolves outside the clone, is read",
        "file": "core/ingest/docs.py",
        "old": "        if path.is_symlink() or root not in path.resolve().parents:\n",
        "new": "        if False:\n",
        "twins": ["test_c2c_tampered_file_that_resolves_outside_refused"],
    },
    {
        "id": "D3",
        "what": "a clone at another commit than the row pins is accepted",
        "file": "core/ingest/docs.py",
        "old": "    if head != commit:\n",
        "new": "    if False:\n",
        "twins": ["test_c2c_wrong_commit_refused"],
    },
    {
        "id": "D4",
        "what": "a clone lacking one of the row's paths is accepted (half a repo ingested)",
        "file": "core/ingest/docs.py",
        "old": "    if missing:\n",
        "new": "    if False:\n",
        "twins": ["test_c2c_missing_listed_path_refused"],
    },
    {
        "id": "D5",
        "what": "a clone from another origin than the row names is accepted",
        "file": "core/ingest/docs.py",
        "old": '    if _norm_url(origin) != _norm_url(row["url"]):\n',
        "new": "    if False:\n",
        "twins": ["test_c2c_other_origin_refused"],
    },
    {
        "id": "D6",
        "what": "fetch writes live symlinks to disk",
        "file": "core/ingest/docs.py",
        "old": 'SAFE_GIT = ["-c", "core.symlinks=false", ',
        "new": 'SAFE_GIT = [',
        "twins": ["test_c2c_symlink_in_the_clone_refused_and_fetch_writes_none"],
    },
    {
        "id": "D7",
        "what": "a write with a repeated chunk id is accepted (one chunk silently replaces another)",
        "file": "core/ingest/guard.py",
        "old": "    if dupes:\n",
        "new": "    if False:\n",
        "twins": ["test_c2c_writer_refuses_repeated_ids"],
    },
    {
        "id": "D8",
        "what": "a docs row pinned to a branch name (unpinned) is accepted",
        "file": "core/ingest/docs.py",
        "old": "    if not SHA.fullmatch(commit):\n        raise DocsError(f\"source {name!r}: type docs needs `commit`",
        "new": "    if False:\n        raise DocsError(f\"source {name!r}: type docs needs `commit`",
        "twins": ["test_c2c_row_values_refused"],
    },
    {
        "id": "D9",
        "what": "W1a: a clone edited after fetch is read under the commit's URL",
        "file": "core/ingest/docs.py",
        "old": "    if changed:\n",
        "new": "    if False:\n",
        "twins": ["test_c2c_edited_file_after_fetch_refused"],
    },
    {
        "id": "D10",
        "what": "W1b: a docs row's name may leave the cache or share another row's folder",
        "file": "core/ingest/docs.py",
        "old": '    if not NAME.fullmatch(name or ""):\n',
        "new": "    if False:\n",
        "twins": ["test_c2c_row_name_that_could_leave_or_share_the_cache_refused"],
    },
    {
        "id": "D11",
        "what": "N1: glob or pathspec characters in a docs row's paths pass",
        "file": "core/ingest/docs.py",
        "old": "GLOB = re.compile(",
        "new": "GLOB = re.compile(r'(?!x)x') or re.compile(",
        "twins": ["test_c2c_glob_paths_refused"],
    },
    {
        "id": "D12",
        "what": "a re-fetch keeps local edits in the clone instead of restoring the commit's files",
        "file": "core/ingest/docs.py",
        "old": '    _git(clone, "checkout", "-q", "--force", "--detach", commit)',
        "new": '    _git(clone, "checkout", "-q", "--detach", commit)',
        "twins": ["test_c2c_edited_file_after_fetch_refused"],
    },
    {
        "id": "D13",
        "what": "N1 (C2c key): a name ending in a newline passes (match where fullmatch is meant)",
        "file": "core/ingest/docs.py",
        "old": '    if not NAME.fullmatch(name or ""):\n',
        "new": '    if not NAME.match(name or ""):\n',
        "twins": ["test_c2c_row_name_that_could_leave_or_share_the_cache_refused"],
    },
    {
        "id": "D14",
        "what": "N2 (C2c key): fetch skips the shared row validation and runs git on a bad row",
        "file": "core/ingest/docs.py",
        "old": '    """Clone the row\'s repo at its commit, sparse to its paths, safely; then check() it."""\n    clone, commit, paths = validate_row(row)\n',
        "new": '    """Clone the row\'s repo at its commit, sparse to its paths, safely; then check() it."""\n    clone, commit, paths = clone_path(row), row.get("commit", ""), row_paths(row)\n',
        "twins": ["test_c2c_row_values_refused"],
    },
    {
        "id": "E1",
        "what": "--exact sorts farthest first",
        "file": "tests/retrieval/hit_at_k.py",
        "old": '            order = np.argsort(d, kind="stable")[:n_results]\n',
        "new": '            order = np.argsort(-d, kind="stable")[:n_results]\n',
        "twins": ["test_exact_search_ranks_every_vector_by_true_distance_in_its_space"],
    },
    {
        "id": "E2",
        "what": "--exact ignores the collection's space (cosine read as l2)",
        "file": "tests/retrieval/hit_at_k.py",
        "old": '        if self.space == "cosine":\n',
        "new": '        if False:\n',
        "twins": ["test_exact_search_ranks_every_vector_by_true_distance_in_its_space"],
    },
    {
        "id": "E3",
        "what": "--exact reads only the first page of a collection",
        "file": "tests/retrieval/hit_at_k.py",
        "old": '            parts.append(np.asarray(g["embeddings"], dtype=np.float32))\n',
        "new": '            parts.append(np.asarray(g["embeddings"], dtype=np.float32))\n            break\n',
        "twins": ["test_exact_search_ranks_every_vector_by_true_distance_in_its_space"],
    },
    {
        "id": "E4",
        "what": "--exact silently drops an unknown keyword (a where= filter)",
        "file": "tests/retrieval/hit_at_k.py",
        "old": "        if kwargs:\n",
        "new": "        if False:\n",
        "twins": ["test_exact_search_refuses_what_it_would_otherwise_drop_or_guess"],
    },
    {
        "id": "E5",
        "what": "--exact guesses l2 for an unknown space",
        "file": "tests/retrieval/hit_at_k.py",
        "old": '        if self.space not in ("l2", "cosine", "ip"):\n',
        "new": '        if False:\n',
        "twins": ["test_exact_search_refuses_what_it_would_otherwise_drop_or_guess"],
    },
    {
        "id": "F1",
        "what": "ingest claims an ef_search it never read back",
        "file": "core/ingest/pdf.py",
        "old": "        (lines if got == ef_search else wrong).append(",
        "new": "        lines.append(",
        "twins": ["test_apply_refuses_a_value_that_does_not_read_back"],
    },
    {
        "id": "F2",
        "what": "ingest sets only the collections it writes, not every served one (carried-over ones stay at 100)",
        "file": "core/ingest/cli.py",
        "old": '    for line in apply_search_config(chroma_path, [rag["collection"], *rag.get("extra_collections", []), *written],\n',
        "new": '    for line in apply_search_config(chroma_path, [*written],\n',
        "twins": ["test_ingest_applies_to_served_collections_it_never_writes"],
    },
    {
        "id": "F3",
        "what": "the gateway stops comparing the store's ef_search with gateway.yaml",
        "file": "core/gateway/rag.py",
        "old": "        if got != want:\n",
        "new": "        if False:\n",
        "twins": ["test_gateway_names_every_mismatch_and_writes_nothing"],
    },
    {
        "id": "F4",
        "what": "apply creates a collection the store doesn't have",
        "file": "core/ingest/pdf.py",
        "old": "        if name not in present:\n",
        "new": "        if False:\n",
        "twins": ["test_apply_sets_and_reads_back_and_names_missing"],
    },
    {
        "id": "T1",
        "what": "P5a: the HTTP search server is built without the token verifier",
        "file": "core/mcp/server.py",
        "old": '    server = FastMCP("Praxis", instructions=INSTRUCTIONS, auth=verifier)\n',
        "new": '    server = FastMCP("Praxis", instructions=INSTRUCTIONS)\n',
        "twins": ["test_p5a_every_route_and_method_needs_the_token_and_the_tool_is_never_reached",
                  "test_http_exposes_knowledge_search_only_behind_the_token"],
    },
    {
        "id": "T2",
        "what": "P5a: a token file readable by group or others is accepted",
        "file": "core/gateway/access.py",
        "old": "        if st.st_mode & 0o077:\n",
        "new": "    if False:\n",
        "twins": ["test_http_refuses_to_start_without_a_good_token_file"],
    },
    {
        "id": "T3",
        "what": "P5a: an empty token file is accepted",
        "file": "core/gateway/access.py",
        "old": "    if not secret:\n",
        "new": "    if False:\n",
        "twins": ["test_http_refuses_to_start_without_a_good_token_file"],
    },
    {
        "id": "T4",
        "what": "P5a: the HTTP server starts with no token file",
        "file": "core/mcp/cli.py",
        "old": "    if not path:\n",
        "new": "    if False:\n",
        "twins": ["test_http_refuses_to_start_without_a_good_token_file"],
    },
    {
        "id": "T5",
        "what": "P5a: a token file that is a link is followed",
        "file": "core/gateway/access.py",
        "old": "        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)\n",
        "new": "        fd = os.open(path, os.O_RDONLY)\n",
        "twins": ["test_http_refuses_to_start_without_a_good_token_file"],
    },
    {
        "id": "K1",
        "what": "P5a: a keyed vertical answers callers without the key",
        "file": "core/gateway/main.py",
        "old": "    if CHAT_KEY and not access.bearer_ok(request.headers.get(\"authorization\"), CHAT_KEY):\n",
        "new": "    if False:\n",
        "twins": ["test_p5a_key_set_both_endpoints_refuse_before_anything_runs"],
    },
    {
        "id": "K2",
        "what": "P5a: /v1/chat/completions skips the key check (a second, unkeyed way in)",
        "file": "core/gateway/main.py",
        "old": '@answer_router.post("/v1/chat/completions")\n',
        "new": '@app.post("/v1/chat/completions")\n',
        "twins": ["test_p5a_key_set_both_endpoints_refuse_before_anything_runs"],
    },
    {
        "id": "K3",
        "what": "P5a: a key file readable by group or others is accepted",
        "file": "core/gateway/access.py",
        "old": "        if st.st_mode & 0o077:\n",
        "new": "        if False:\n",
        "twins": ["test_p5a_bad_key_file_stops_the_gateway", "test_http_refuses_to_start_without_a_good_token_file"],
    },
    {
        "id": "K4",
        "what": "P5a: the key file is opened following links",
        "file": "core/gateway/access.py",
        "old": "        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)\n",
        "new": "        fd = os.open(path, os.O_RDONLY)\n",
        "twins": ["test_p5a_bad_key_file_stops_the_gateway"],
    },
    {
        "id": "K5",
        "what": "P5a: a Hearth-only vertical runs open without a key file",
        "file": "core/gateway/access.py",
        "old": '    if server.get("front_end") == "hearth" and not raw:\n',
        "new": "    if False:\n",
        "twins": ["test_p5a_hearth_only_vertical_never_runs_open"],
    },
    {
        "id": "K6",
        "what": "P5a: an unknown on_praxis_outage value is served",
        "file": "core/gateway/access.py",
        "old": "    if value is not None and value not in OUTAGE_VALUES:\n",
        "new": "    if False:\n",
        "twins": ["test_p5a_outage_policy_is_served_and_checked"],
    },
    {
        "id": "K7",
        "what": "P5a: the key comparison accepts a bare key without the Bearer scheme",
        "file": "core/gateway/access.py",
        "old": '    return scheme.lower() == "bearer" and hmac.compare_digest(',
        "new": '    return hmac.compare_digest(',
        "twins": ["test_p5a_key_set_both_endpoints_refuse_before_anything_runs"],
    },
    {
        "id": "K8",
        "what": "P5a/W2: a deduplicated source loses the chunk numbers it covers (refs renumbered 1..m)",
        "file": "core/gateway/rag.py",
        "old": '            seen[key]["refs"].append(n)\n',
        "new": "            pass\n",
        "twins": ["test_p5a_sources_carry_the_chunk_numbers_the_answer_cites"],
    },
    {
        "id": "H3",
        "what": "the answer router loses its key dependency (each handler on it runs open)",
        "file": "core/gateway/main.py",
        "old": "answer_router = APIRouter(dependencies=[Depends(require_chat_key)])\n",
        "new": "answer_router = APIRouter()\n",
        "twins": ["test_every_route_that_answers_is_behind_the_key_dependency",
                  "test_p5a_key_set_both_endpoints_refuse_before_anything_runs"],
    },
    {
        "id": "H4",
        "what": "a helper outside answer_router reaches retrieval (a call path around the key check)",
        "file": "core/gateway/main.py",
        "old": "def review_path() -> Path:\n",
        "new": "def _peek(q):\n    return retrieve(q)\n\n\ndef review_path() -> Path:\n",
        "twins": ["test_retrieval_and_the_model_are_called_only_from_the_answer_router"],
    },
    {
        "id": "H1",
        "what": "the gateway's search-config check waits for the first health poll instead of running at startup",
        "file": "core/gateway/main.py",
        "old": "openapi_url=None, lifespan=_lifespan)",
        "new": "openapi_url=None)",
        "twins": ["test_search_config_is_checked_and_logged_at_startup"],
    },
    {
        "id": "H2",
        "what": "a route that answers (retrieval or the model) runs without the key check",
        "file": "core/gateway/main.py",
        "old": '@answer_router.post("/api/chat")\n',
        "new": '@app.post("/api/chat")\n',
        "twins": ["test_every_route_that_answers_is_behind_the_key_dependency",
                  "test_p5a_key_set_both_endpoints_refuse_before_anything_runs"],
    },
    {
        "id": "L1",
        "what": "M5 Rule L: the injection line logs the request text again ([:100])",
        "file": "core/gateway/main.py",
        "old": "input={privacy.logged_text(req.message, LOG_REQUEST_TEXT, 100)}",
        "new": "input={req.message[:100]}",
        "twins": ["test_m5_rule_l_no_request_text_in_any_log"],
    },
    {
        "id": "L2",
        "what": "M5 Rule L: /api/correct is served although review.enabled is false",
        "file": "core/gateway/main.py",
        "old": "    if not REVIEW_ENABLED:\n        return PlainTextResponse(\"\", status_code=404)\n",
        "new": "",
        "twins": ["test_m5_rule_l_correct_is_off_and_writes_nothing"],
    },
    {
        "id": "K9",
        "what": "M5 Rule K: a local_only vertical may run without a key file",
        "file": "core/gateway/access.py",
        "old": "    if privacy.local_only(cfg) and not raw:\n",
        "new": "    if False:\n",
        "twins": ["test_m5_rule_k_local_only_needs_a_key_file"],
    },
    {
        "id": "LO1",
        "what": "M5 local_only: a cloud provider is allowed",
        "file": "core/gateway/privacy.py",
        "old": '    if llm.get("provider") != "openai_compat":\n',
        "new": '    if llm.get("provider") not in ("openai_compat", "anthropic"):\n',
        "twins": ["test_m5_local_only_model_stays_on_this_machine"],
    },
    {
        "id": "R1",
        "what": "M8 cite retry: /v1/chat/completions answers around llm.answer (a second answer path, no retry)",
        "file": "core/gateway/main.py",
        "old": "    response, dropped, retried, dropped_first = await answer(user_msg, context, len(chunks))\n",
        "new": ("    from gateway.llm import chat as _chat\n"
                "    from gateway.cite import check as _check\n"
                "    response, dropped = _check(await _chat(user_msg, context), len(chunks),"
                " get_domain().get(\"no_citation_message\", \"\"))\n"
                "    retried, dropped_first = False, dropped\n"),
        "twins": ["test_m8_both_endpoints_return_the_retried_answer"],
    },
    {
        "id": "R2",
        "what": "M8 cite retry: a reply with any sentence dropped is retried (not only a fully uncited one)",
        "file": "core/gateway/llm.py",
        "old": '    if _load_config()["llm"].get("cite_retry", 0) == 1 and kept_nothing and dropped >= 1:\n',
        "new": '    if _load_config()["llm"].get("cite_retry", 0) == 1 and dropped >= 1:\n',
        "twins": ["test_m8_retry_only_when_nothing_kept_and_something_dropped"],
    },
    {
        "id": "R2b",
        "what": "M8 cite retry: an empty reply is retried",
        "file": "core/gateway/llm.py",
        "old": '    if _load_config()["llm"].get("cite_retry", 0) == 1 and kept_nothing and dropped >= 1:\n',
        "new": '    if _load_config()["llm"].get("cite_retry", 0) == 1 and kept_nothing:\n',
        "twins": ["test_m8_retry_only_when_nothing_kept_and_something_dropped"],
    },
    {
        "id": "R3",
        "what": "M8 cite retry: the retry loops until something is cited (more than one retry)",
        "file": "core/gateway/llm.py",
        "old": ("        reply = await complete(system, system=system, history=history)\n"
                "        checked, dropped = check(reply, n_sources, no_citation, context=context)\n"),
        "new": ("        for _ in range(3):\n"
                "            reply = await complete(system, system=system, history=history)\n"
                "            checked, dropped = check(reply, n_sources, no_citation, context=context)\n"
                "            if checked != (no_citation or DEFAULT_NO_CITATION):\n"
                "                break\n"),
        "twins": ["test_m8_a_model_that_never_cites_is_asked_exactly_twice"],
    },
    {
        "id": "R4",
        "what": "M8 cite retry: the retry turn is new prompt text (a literal in code, not the one instruction)",
        "file": "core/gateway/llm.py",
        "old": "        reply = await complete(system, system=system, history=history)\n",
        "new": ("        reply = await complete(\"Please add a citation to every sentence.\","
                " system=system, history=history)\n"),
        "twins": ["test_m8_retry_conversation_is_the_same_instruction_restated"],
    },
    {
        "id": "R5",
        "what": "M8 cite retry: llm.cite_retry is not checked (2, true and '1' are accepted)",
        "file": "core/gateway/llm.py",
        "old": "    if isinstance(retry, bool) or not isinstance(retry, int) or retry not in CITE_RETRY_VALUES:\n",
        "new": "    if False:\n",
        "twins": ["test_m8_cite_retry_values_other_than_0_and_1_are_refused_by_name",
                  "test_m8_bad_cite_retry_stops_the_gateway_at_startup"],
    },
    {
        "id": "R5b",
        "what": "M8 cite retry: a vertical turns the retry on in this change (data)",
        "file": "verticals/med/gateway.yaml",
        "old": "  temperature: 0   # deterministic",
        "new": "  cite_retry: 1\n  temperature: 0   # deterministic",
        "twins": ["test_m8_no_committed_vertical_turns_the_retry_on"],
    },
    {
        "id": "R6",
        "what": "M8 cite retry: a continued conversation skips the local_only check",
        "file": "core/gateway/llm.py",
        "old": "    privacy.check_local_only(_load_config())  # a local-only vertical's text never leaves this machine\n",
        "new": "    if history is None:\n        privacy.check_local_only(_load_config())\n",
        "twins": ["test_m8_local_only_is_checked_on_the_retry_call"],
    },
    {
        "id": "R7",
        "what": "M8 cite retry: the CITE line logs the answer text",
        "file": "core/gateway/main.py",
        "old": '        cite_log.info(f"CITE path=/api/chat sources={len(chunks)} dropped={dropped} retried={int(retried)} "\n',
        "new": ('        cite_log.info(f"CITE path=/api/chat sources={len(chunks)} dropped={dropped} retried={int(retried)} "\n'
                '                      f"text={response} "\n'),
        "twins": ["test_m8_cite_log_counts_only_on_a_retried_ask"],
    },
    {
        "id": "R7b",
        "what": "M8 cite retry: the CITE line loses the retry counts",
        "file": "core/gateway/main.py",
        "old": '        cite_log.info(f"CITE path=/api/chat sources={len(chunks)} dropped={dropped} retried={int(retried)} "\n',
        "new": '        cite_log.info(f"CITE path=/api/chat sources={len(chunks)} dropped={dropped} "\n',
        "twins": ["test_m8_cite_log_counts_only_on_a_retried_ask"],
    },
    {
        "id": "R8",
        "what": "M8 cite retry: the retried reply is checked but the first check's result is returned",
        "file": "core/gateway/llm.py",
        "old": ("        reply = await complete(system, system=system, history=history)\n"
                "        checked, dropped = check(reply, n_sources, no_citation, context=context)\n"),
        "new": ("        reply = await complete(system, system=system, history=history)\n"
                "        check(reply, n_sources, no_citation, context=context)\n"),
        "twins": ["test_m8_api_chat_reports_the_retry_and_cites_the_final_answer"],
    },
    {
        "id": "R8b",
        "what": "M8 cite retry: /api/chat always reports cite_retried false",
        "file": "core/gateway/main.py",
        "old": '            "cite_retried": retried,\n',
        "new": '            "cite_retried": False,\n',
        "twins": ["test_m8_api_chat_reports_the_retry_and_cites_the_final_answer"],
    },
    {
        "id": "R9",
        "what": "M8 cite retry: answer() builds its own first ask instead of chat() (a second prompt builder)",
        "file": "core/gateway/llm.py",
        "old": "    reply = await chat(question, context)   # the first ask: the one builder of the three-thing prompt\n",
        "new": "    reply = await complete(user_message(question, context), system=None)\n",
        "twins": ["test_g4_prompt_snapshot"],
    },
    {
        "id": "Q2",
        "what": "Q1 query rewrite: the rewrites are asked for but not searched (retrieve gets the question alone)",
        "file": "core/gateway/main.py",
        "old": "    chunks = retrieve(question, extra_queries=rewrites) if rewrites else retrieve(question)\n",
        "new": "    chunks = retrieve(question)\n",
        "twins": ["test_q1_on_both_endpoints_search_the_question_then_the_rewrites"],
    },
    {
        "id": "Q4",
        "what": "Q1 query rewrite: the rewrites are appended to the question in the answering prompt",
        "file": "core/gateway/main.py",
        "old": "        response, dropped, retried, dropped_first = await answer(req.message, context, len(chunks))\n",
        "new": ("        response, dropped, retried, dropped_first = await answer("
                "req.message + \" \" + \" \".join(rewrites), context, len(chunks))\n"),
        "twins": ["test_q1_rewrites_never_enter_the_answering_prompt"],
    },
    {
        "id": "Q5",
        "what": "Q1 query rewrite: exact-ID lookup reads the rewrites too",
        "file": "core/gateway/rag.py",
        "old": "            _exact_lookup(col, rule, query, seen_ids)\n",
        "new": "            _exact_lookup(col, rule, \" \".join([query, *extra_queries]), seen_ids)\n",
        "twins": ["test_q1_exact_id_lookup_reads_the_question_only"],
    },
    {
        "id": "Q6",
        "what": "Q1 query rewrite: the added passages are ranked by the first rewrite's score alone",
        "file": "core/gateway/rag.py",
        "old": "query_rewrite_add(config), extra_queries=extra_queries[1:])\n",
        "new": "query_rewrite_add(config))\n",
        "twins": ["test_q1_added_passages_are_new_ranked_by_the_best_rewrite_score_and_capped"],
    },
    {
        "id": "Q6b",
        "what": "Q1 query rewrite: one shared ranking over all queries (the rewrites push the question's passages out)",
        "file": "core/gateway/rag.py",
        "old": "    held = {c[\"id\"] for c in own}\n",
        "new": ("    pool = _by_distance({**extra_ids, **seen_ids})\n"
                "    return _rerank(query, pool, top_k, extra_queries=extra_queries)\n"
                "    held = {c[\"id\"] for c in own}\n"),
        "twins": ["test_q1_the_rewrites_never_push_out_the_questions_own_passages",
                  "test_q1_own_passages_first_holds_over_generated_scores"],
    },
    {
        "id": "Q7",
        "what": "Q1 query rewrite: a token budget ranks added passages by score among the question's own",
        "file": "core/gateway/context.py",
        "old": 'key=lambda i: (bool(chunks[i].get("added")), not chunks[i].get("exact"),\n',
        "new": 'key=lambda i: (not chunks[i].get("exact"),\n',
        "twins": ["test_t6_added_passages_only_take_the_room_the_own_ones_leave",
                  "test_t6_own_passages_are_the_same_with_and_without_added_ones_at_any_budget"],
    },
    {
        "id": "Q7b",
        "what": "Q1 query rewrite: a small added passage stands in for the question's own when none of those fits",
        "file": "core/gateway/context.py",
        "old": 'if chunks and all(c.get("added") for c in kept_chunks) and not (kept_chunks and chunks[ranked[0]].get("added")):\n',
        "new": "if chunks and not kept_chunks:\n",
        "twins": ["test_t6_a_small_added_passage_never_replaces_the_truncated_own_one"],
    },
    {
        "id": "Q7c",
        "what": "Q1 query rewrite: retrieve does not mark the added passages",
        "file": "core/gateway/rag.py",
        "old": '{**c, "added": True} for c in _by_distance(extra_ids)',
        "new": "c for c in _by_distance(extra_ids)",
        "twins": ["test_q1_the_rewrites_never_push_out_the_questions_own_passages"],
    },
    {
        "id": "Q8",
        "what": "Q1 query rewrite: a bare except swallows the local-only refusal too (the ask falls back and goes on)",
        "file": "core/gateway/main.py",
        "old": "        except privacy.PrivacyError:\n            raise\n        except Exception as e:\n",
        "new": "        except Exception as e:\n",
        "twins": ["test_q1_a_local_only_refusal_is_not_swallowed"],
    },
    {
        "id": "Q10",
        "what": "Q1 query rewrite: the CITE line logs the rewrites' text",
        "file": "core/gateway/main.py",
        "old": '                      f"dropped_first={dropped_first} rewrites={len(rewrites)} rewrite_failed={rewrite_failed}")\n',
        "new": '                      f"dropped_first={dropped_first} rewrites={rewrites} rewrite_failed={rewrite_failed}")\n',
        "twins": ["test_q1_logs_and_response_carry_counts_never_a_rewrite"],
    },
]

IGNORE = shutil.ignore_patterns(".git", ".venv", "venv", "__pycache__", ".pytest_cache", "logs")


def _copy() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="praxis-mutant-"))
    shutil.copytree(ROOT, tmp / "repo", ignore=IGNORE)
    return tmp


def _run(repo: Path, args: list[str]) -> dict[str, str]:
    """Run pytest in repo; return {test function name: 'passed'|'failed'} (failed wins)."""
    xml = repo / "junit.xml"
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--continue-on-collection-errors",
                    f"--junitxml={xml}", *args], cwd=repo, capture_output=True, text=True)
    results: dict[str, str] = {}
    for case in ET.parse(xml).getroot().iter("testcase"):
        name = case.get("name").split("[")[0]
        bad = case.find("failure") is not None or case.find("error") is not None
        if bad:
            results[name] = "failed"
        elif case.find("skipped") is None:
            results.setdefault(name, "passed")
    return results


def main() -> int:
    ok = True

    tmp = _copy()
    try:
        base = _run(tmp / "repo", ["tests"])
    finally:
        shutil.rmtree(tmp)
    for m in MUTANTS:
        for twin in m["twins"]:
            if base.get(twin) != "passed":
                print(f"BASELINE {twin}: {base.get(twin, 'missing')} (must pass unmutated)")
                ok = False

    for m in MUTANTS:
        tmp = _copy()
        try:
            target = tmp / "repo" / m["file"]
            src = target.read_text()
            if src.count(m["old"]) != 1:
                print(f"{m['id']}: mutation site not found exactly once in {m['file']}")
                ok = False
                continue
            target.write_text(src.replace(m["old"], m["new"]))
            res = _run(tmp / "repo", ["tests"])
        finally:
            shutil.rmtree(tmp)
        failed = sorted(n for n, r in res.items() if r == "failed")
        for twin in m["twins"]:
            killed = res.get(twin) == "failed"
            ok &= killed
            print(f"{m['id']} ({m['what']}): {'KILLED' if killed else 'SURVIVED'} by {twin}")
        print(f"   all failing tests under {m['id']}: {', '.join(failed) or 'none'}")

    print("ALL MUTANTS KILLED" if ok else "MUTANT CHECK FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
