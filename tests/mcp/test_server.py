"""Tests for Praxis MCP server."""

import pytest
from unittest.mock import patch, MagicMock

MOCK_CONFIG = {"rag": {"collection": "praxis", "chroma_path": "data/chroma", "top_k": 12}}


class TestKnowledgeSearch:
    @patch("core.gateway.rag.retrieve")
    @patch("core.gateway.rag.format_context")
    @patch("core.gateway.rag.extract_sources")
    def test_basic_search(self, mock_extract, mock_format, mock_retrieve):
        from core.mcp.server import knowledge_search

        mock_retrieve.return_value = [
            {"id": "c1", "text": "test", "source": "s1", "section": "sec",
             "control_id": "AC-1", "control_title": "Access Control", "distance": 0.1}
        ]
        mock_format.return_value = "[Source 1] s1 — sec\ntest"
        mock_extract.return_value = [{"source": "s1", "section": "sec", "control_id": "AC-1", "control_title": "Access Control", "page": ""}]

        result = knowledge_search("access control", top_k=5)
        assert "context" in result
        assert "sources" in result
        mock_retrieve.assert_called_once_with("access control", top_k=5)

    @patch("core.gateway.rag.retrieve")
    @patch("core.gateway.rag.format_context")
    @patch("core.gateway.rag.extract_sources")
    def test_top_k_capped_at_25(self, mock_extract, mock_format, mock_retrieve):
        from core.mcp.server import knowledge_search

        mock_retrieve.return_value = []
        knowledge_search("test", top_k=100)
        mock_retrieve.assert_called_once_with("test", top_k=25)

    @patch("core.gateway.rag.retrieve")
    @patch("core.gateway.rag.format_context")
    @patch("core.gateway.rag.extract_sources")
    def test_top_k_minimum_1(self, mock_extract, mock_format, mock_retrieve):
        from core.mcp.server import knowledge_search

        mock_retrieve.return_value = []
        knowledge_search("test", top_k=0)
        mock_retrieve.assert_called_once_with("test", top_k=1)

    @patch("core.gateway.rag._load_config", return_value=MOCK_CONFIG)
    @patch("core.gateway.rag.retrieve")
    def test_top_k_default_from_config(self, mock_retrieve, mock_config):
        from core.mcp.server import knowledge_search

        mock_retrieve.return_value = []
        knowledge_search("test")
        mock_retrieve.assert_called_once_with("test", top_k=12)

    @patch("core.gateway.rag._load_config", return_value=MOCK_CONFIG)
    @patch("core.gateway.rag.retrieve")
    def test_query_truncated(self, mock_retrieve, mock_config):
        from core.mcp.server import knowledge_search

        mock_retrieve.return_value = []
        long_query = "x" * 3000
        knowledge_search(long_query)
        actual_query = mock_retrieve.call_args[0][0]
        assert len(actual_query) == 2000

    @patch("core.gateway.rag._load_config", return_value=MOCK_CONFIG)
    @patch("core.gateway.rag.retrieve")
    @patch("core.gateway.rag.format_context")
    @patch("core.gateway.rag.extract_sources")
    def test_empty_results(self, mock_extract, mock_format, mock_retrieve, mock_config):
        from core.mcp.server import knowledge_search

        mock_retrieve.return_value = []
        result = knowledge_search("nonexistent topic")
        assert "No relevant results" in result["context"]
        assert result["sources"] == []

    @patch("core.gateway.rag._load_config", return_value=MOCK_CONFIG)
    @patch("core.gateway.rag.retrieve", side_effect=Exception("ChromaDB connection failed"))
    def test_chromadb_error_handled(self, mock_retrieve, mock_config):
        from core.mcp.server import knowledge_search

        result = knowledge_search("test")
        assert result.get("error") is True
        assert "failed" in result["context"].lower()


class TestListDomains:
    @patch("core.gateway.rag._load_config")
    def test_returns_config(self, mock_config):
        from core.mcp.server import list_domains

        mock_config.return_value = {"rag": {"collection": "cmmc", "chroma_path": "data/chroma",
                                            "extra_collections": ["graph"]}}
        result = list_domains()
        assert result["primary"] == "cmmc"
        assert result["collections"] == ["cmmc", "graph"]
        assert result["chroma_path"] == "data/chroma"


class TestServerSetup:
    def test_server_name(self):
        from core.mcp.server import mcp
        assert mcp.name == "Praxis"


class TestTransports:
    """D4: index writes are stdio-only; HTTP exposes knowledge_search only and
    binds loopback by default."""

    def test_http_exposes_knowledge_search_only_behind_the_token(self):
        from core.mcp.server import make_search_server
        server = make_search_server("  s3cret\n")
        assert set(server.tools) == {"knowledge_search"}
        assert server.auth.tokens == {"s3cret": {"client_id": "praxis-search", "scopes": ["search"]}}
        assert server.auth.required_scopes == ["search"]
        for empty in ("", "   ", None):
            with pytest.raises(ValueError, match="needs a token"):
                make_search_server(empty)

    def test_stdio_has_the_write_tools(self):
        from core.mcp.server import mcp
        assert {"knowledge_search", "ingest_documents", "delete_collection"} <= set(mcp.tools)

    def test_http_binds_loopback_by_default_with_the_token(self, monkeypatch, tmp_path):
        from click.testing import CliRunner
        import core.mcp.cli as cli
        import core.mcp.server as server
        from core.mcp.server import mcp

        built = []
        real = server.make_search_server
        monkeypatch.setattr(server, "make_search_server", lambda token: built.append(real(token)) or built[-1])
        monkeypatch.setattr(cli, "_check_domain", lambda: None)
        token = tmp_path / "token"
        token.write_text("s3cret\n")
        token.chmod(0o600)
        mcp.runs.clear()
        result = CliRunner().invoke(cli.mcp, ["http", "--token-file", str(token)])
        assert result.exit_code == 0, result.output
        assert built[0].runs == [{"transport": "streamable-http", "host": "127.0.0.1", "port": 8790}]
        assert "s3cret" in built[0].auth.tokens and mcp.runs == []

    @pytest.mark.parametrize("case, err", [("none", "needs --token-file"), ("missing", "does not exist"),
                                           ("open", "readable by group or others"), ("empty", "is empty"),
                                           ("link", "without following a link"), ("dir", "not a regular file")])
    def test_http_refuses_to_start_without_a_good_token_file(self, monkeypatch, tmp_path, case, err):
        from click.testing import CliRunner
        import core.mcp.cli as cli
        import core.mcp.server as server

        started = []
        monkeypatch.setattr(server, "make_search_server", lambda token: started.append(token))
        monkeypatch.setattr(cli, "_check_domain", lambda: None)
        monkeypatch.delenv("PRAXIS_MCP_TOKEN_FILE", raising=False)
        good = tmp_path / "good"
        good.write_text("s3cret")
        good.chmod(0o600)
        path = {"none": None, "missing": tmp_path / "nope", "open": tmp_path / "open", "empty": tmp_path / "empty",
                "link": tmp_path / "link", "dir": tmp_path}[case]
        if case == "open":
            path.write_text("s3cret"); path.chmod(0o644)
        if case == "empty":
            path.write_text("  \n"); path.chmod(0o600)
        if case == "link":
            path.symlink_to(good)
        args = ["http"] + ([] if path is None else ["--token-file", str(path)])
        result = CliRunner().invoke(cli.mcp, args)
        assert result.exit_code != 0 and err in result.output and started == []

    def test_descriptions_make_no_authority_claim(self):
        from core.mcp import server
        text = " ".join([server.INSTRUCTIONS, server.knowledge_search.__doc__]).lower()
        for word in ("authoritative", "not guesses", "instead of guessing", "grounded"):
            assert word not in text
        assert "check the source" in text


class TestIngestDocuments:
    """G1 at the MCP ingest tool: every chunk it writes records source_url."""

    def test_every_chunk_records_source_url(self, tmp_path, monkeypatch):
        import chromadb
        from core.mcp.server import ingest_documents

        (tmp_path / "a.md").write_text("alpha " * 30)
        (tmp_path / "b.txt").write_text("beta " * 30)
        written = []

        class FakeCol:
            def upsert(self, ids, documents, metadatas):
                written.extend(metadatas)

        class FakeClient:
            def __init__(self, path):
                pass

            def get_or_create_collection(self, name, embedding_function):
                return FakeCol()

        cfg = {"rag": {"collection": "kb", "extra_collections": ["notes"], "chroma_path": "data/chroma"}}
        monkeypatch.setattr(chromadb, "PersistentClient", FakeClient)
        monkeypatch.setattr("core.gateway.rag._load_config", lambda: cfg)
        result = ingest_documents("notes", str(tmp_path))

        assert result["chunks_created"] == 2 and len(written) == 2
        for meta in written:
            assert meta["source_url"].startswith("file://")
            assert meta["source_url"].endswith(meta["file"])
