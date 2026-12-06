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

    def test_http_exposes_knowledge_search_only(self):
        from core.mcp.server import search_server
        assert set(search_server.tools) == {"knowledge_search"}

    def test_stdio_has_the_write_tools(self):
        from core.mcp.server import mcp
        assert {"knowledge_search", "ingest_documents", "delete_collection"} <= set(mcp.tools)

    def test_http_binds_loopback_by_default(self, monkeypatch):
        from click.testing import CliRunner
        import core.mcp.cli as cli
        from core.mcp.server import mcp, search_server

        monkeypatch.setattr(cli, "_check_domain", lambda: None)
        search_server.runs.clear()
        mcp.runs.clear()
        result = CliRunner().invoke(cli.mcp, ["http"])
        assert result.exit_code == 0, result.output
        assert search_server.runs == [{"transport": "streamable-http", "host": "127.0.0.1", "port": 8790}]
        assert mcp.runs == []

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
