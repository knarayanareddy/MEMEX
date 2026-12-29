"""Security hardening tests: host validation, loopback config, SSRF guard, reindex."""

from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from memex.api.middleware import LoopbackOnlyMiddleware
from memex.config.settings import Settings
from memex.db.sqlite import SQLiteDatabase
from memex.ingest.browser import _is_public_http_url


def _request(client_host: str, host_header: str | None = None):
    request = MagicMock()
    request.client = MagicMock()
    request.client.host = client_host
    request.url = MagicMock()
    request.url.path = "/api/health"
    request.headers = {} if host_header is None else {"host": host_header}
    return request


class TestHostHeaderValidation:
    @pytest.mark.asyncio
    async def test_dns_rebinding_host_rejected(self):
        middleware = LoopbackOnlyMiddleware(app=MagicMock())
        response = await middleware.dispatch(
            _request("127.0.0.1", "evil.example.com:7700"), MagicMock()
        )
        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_loopback_host_with_port_allowed(self):
        middleware = LoopbackOnlyMiddleware(app=MagicMock())
        mock_response = MagicMock(status_code=200)

        async def call_next(req):
            return mock_response

        response = await middleware.dispatch(_request("127.0.0.1", "127.0.0.1:7700"), call_next)
        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_ipv6_host_header_allowed(self):
        middleware = LoopbackOnlyMiddleware(app=MagicMock())
        mock_response = MagicMock(status_code=200)

        async def call_next(req):
            return mock_response

        response = await middleware.dispatch(_request("::1", "[::1]:7700"), call_next)
        assert response.status_code == 200


class TestLoopbackSettings:
    def test_non_loopback_api_host_rejected(self):
        with pytest.raises(ValueError):
            Settings(api_host="0.0.0.0")

    def test_non_loopback_ollama_rejected(self):
        with pytest.raises(ValueError):
            Settings(ollama_base_url="http://example.com:11434")

    def test_ensure_directories_sets_owner_only(self, tmp_path):
        settings = Settings(data_dir=tmp_path / "memex-data")
        settings.ensure_directories()
        assert settings.data_dir.stat().st_mode & 0o777 == 0o700


class TestSsrfGuard:
    def test_loopback_blocked(self):
        assert not _is_public_http_url("http://127.0.0.1:7700/api/health")

    def test_private_ip_blocked(self):
        assert not _is_public_http_url("http://10.0.0.1/")

    def test_file_scheme_blocked(self):
        assert not _is_public_http_url("file:///etc/passwd")

    def test_public_host_allowed(self, monkeypatch):
        import socket

        def fake_getaddrinfo(*args, **kwargs):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
        assert _is_public_http_url("https://example.com/page")


class TestMigrationValidation:
    @pytest.fixture
    def client(self, tmp_path):
        from memex.api.app import create_app

        settings = Settings(data_dir=tmp_path)
        settings.ensure_directories()
        sqlite = SQLiteDatabase(db_path=tmp_path / "data" / "test.db", settings=settings)
        sqlite.run_migrations()
        app = create_app(settings=settings, sqlite=sqlite)
        return TestClient(app)

    def test_missing_model_returns_clean_error(self, client):
        response = client.post("/api/models/migrate", json={})
        data = response.json()
        assert data["success"] is False
        assert data["error"]["code"] == "MISSING_PARAM"

    def test_invalid_collection_rejected(self, client):
        response = client.post(
            "/api/models/migrate",
            json={"model": "nomic-embed-text", "collection": "../bad/name"},
        )
        data = response.json()
        assert data["success"] is False
        assert data["error"]["code"] == "INVALID_PARAM"


class TestReindex:
    @pytest.fixture
    def client(self, tmp_path):
        from memex.api.app import create_app

        settings = Settings(data_dir=tmp_path)
        settings.ensure_directories()
        sqlite = SQLiteDatabase(db_path=tmp_path / "data" / "test.db", settings=settings)
        sqlite.run_migrations()
        app = create_app(settings=settings, sqlite=sqlite)
        app.state.chroma = None
        app.state.kuzu = None
        return TestClient(app), app, sqlite

    def test_reindex_missing_document(self, client):
        test_client, _app, _sqlite = client
        response = test_client.post("/api/reindex", json={"document_id": "missing"})
        data = response.json()
        assert data["success"] is False
        assert data["error"]["code"] == "DOCUMENT_NOT_FOUND"

    def test_reindex_queues_document(self, client):
        test_client, app, sqlite = client
        doc_id = sqlite.insert_document(
            source_type="filesystem",
            source_path="/tmp/doc.txt",
            raw_content=b"hello reindex",
            checksum="a" * 64,
            source_metadata={"filename": "doc.txt"},
        )
        response = test_client.post("/api/reindex", json={"document_id": doc_id})
        data = response.json()
        assert data["success"] is True
        assert data["data"]["queued"] == 1
        assert app.state.queue.depth == 1
        assert sqlite.get_document(doc_id)["status"] == "PENDING"
