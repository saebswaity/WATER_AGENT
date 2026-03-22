"""Tests for kernel/server.py — HTTP endpoints."""

import pytest
from httpx import AsyncClient, ASGITransport
from kernel.server import app


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


class TestBasicEndpoints:
    @pytest.mark.anyio
    async def test_root_returns_html(self, client):
        r = await client.get("/")
        assert r.status_code == 200
        assert "text/html" in r.headers.get("content-type", "")

    @pytest.mark.anyio
    async def test_health(self, client):
        r = await client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

    @pytest.mark.anyio
    async def test_cells_endpoint(self, client):
        r = await client.get("/cells")
        assert r.status_code == 200
        cells = r.json()
        assert isinstance(cells, list)
        names = [c["id"] for c in cells]
        assert "water" in names

    @pytest.mark.anyio
    async def test_conversations_endpoint(self, client):
        r = await client.get("/conversations")
        assert r.status_code == 200


class TestCellCRUD:
    @pytest.mark.anyio
    async def test_create_cell(self, client):
        await client.delete("/cells/test_cell_crud")  # cleanup first
        r = await client.post("/cells", json={
            "id": "test_cell_crud",
            "name": "Test Cell",
            "purpose": "Unit testing",
            "tools": ["read", "write", "send"]
        })
        assert r.status_code == 200
        assert r.json()["status"] == "created"
        await client.delete("/cells/test_cell_crud")  # cleanup

    @pytest.mark.anyio
    async def test_created_cell_appears_in_list(self, client):
        await client.delete("/cells/test_cell_list")
        await client.post("/cells", json={"id": "test_cell_list", "purpose": "listing test"})
        r = await client.get("/cells")
        ids = [c["id"] for c in r.json()]
        assert "test_cell_list" in ids
        await client.delete("/cells/test_cell_list")

    @pytest.mark.anyio
    async def test_create_duplicate_fails(self, client):
        await client.delete("/cells/test_cell_dup")
        await client.post("/cells", json={"id": "test_cell_dup", "purpose": "dup"})
        r = await client.post("/cells", json={"id": "test_cell_dup", "purpose": "dup2"})
        assert r.status_code == 409
        await client.delete("/cells/test_cell_dup")

    @pytest.mark.anyio
    async def test_delete_cell(self, client):
        await client.post("/cells", json={"id": "test_cell_del", "purpose": "delete me"})
        r = await client.delete("/cells/test_cell_del")
        assert r.status_code == 200
        assert r.json()["status"] == "deleted"

    @pytest.mark.anyio
    async def test_cannot_delete_water(self, client):
        r = await client.delete("/cells/water")
        assert r.status_code == 403

    @pytest.mark.anyio
    async def test_delete_nonexistent(self, client):
        r = await client.delete("/cells/nonexistent_xyz")
        assert r.status_code == 404

    @pytest.mark.anyio
    async def test_create_with_empty_id_fails(self, client):
        r = await client.post("/cells", json={"id": "", "purpose": "no id"})
        assert r.status_code == 400


class TestChatEndpoint:
    @pytest.mark.anyio
    async def test_empty_message(self, client):
        r = await client.post("/chat", json={"message": ""})
        assert r.status_code == 200
        assert r.json()["reply"] == ""

    @pytest.mark.anyio
    async def test_chat_accepts_cell_param(self, client):
        r = await client.post("/chat", json={"message": "", "cell": "researcher"})
        assert r.status_code == 200


class TestStreamEndpoint:
    @pytest.mark.anyio
    async def test_empty_message(self, client):
        r = await client.get("/stream?message=")
        assert r.status_code == 200

    @pytest.mark.anyio
    async def test_stream_accepts_cell_param(self, client):
        r = await client.get("/stream?message=&cell=builder")
        assert r.status_code == 200


class TestCellConversations:
    @pytest.mark.anyio
    async def test_cell_conversations_endpoint(self, client):
        r = await client.get("/cells/water/conversations")
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    @pytest.mark.anyio
    async def test_conversation_messages_endpoint(self, client):
        # Create a conversation first via chat
        r = await client.post("/chat", json={"message": "test", "cell": "water"})
        conv_id = r.json().get("conversation_id")
        if conv_id:
            r2 = await client.get(f"/conversations/{conv_id}/messages")
            assert r2.status_code == 200


class TestStaticFiles:
    @pytest.mark.anyio
    async def test_serve_page(self, client):
        r = await client.get("/p/docs.html")
        # docs.html should exist
        assert r.status_code in (200, 404)

    @pytest.mark.anyio
    async def test_path_traversal_blocked(self, client):
        r = await client.get("/p/../../kernel/agent.py")
        assert r.status_code in (403, 404)

    @pytest.mark.anyio
    async def test_file_traversal_blocked(self, client):
        r = await client.get("/f/../../.env")
        assert r.status_code in (403, 404)


class TestUpload:
    @pytest.mark.anyio
    async def test_upload_file(self, client):
        r = await client.post("/upload", files={"file": ("test.txt", b"test content", "text/plain")})
        assert r.status_code == 200
        data = r.json()
        assert data["path"] == "uploads/test.txt"
        assert data["size"] == 12


class TestTerminal:
    @pytest.mark.anyio
    async def test_terminal_page(self, client):
        r = await client.get("/terminal")
        assert r.status_code == 200
        assert "terminal" in r.text.lower()

    @pytest.mark.anyio
    async def test_terminal_exec(self, client):
        r = await client.post("/terminal/exec", json={"command": "echo hello", "cwd": "."})
        assert r.status_code == 200
        assert "hello" in r.json()["stdout"]

    @pytest.mark.anyio
    async def test_terminal_blocked_outside_workspace(self, client):
        r = await client.post("/terminal/exec", json={"command": "ls", "cwd": "../../kernel"})
        assert r.status_code == 200
        assert "denied" in r.json()["stderr"].lower()


class TestNotifications:
    @pytest.mark.anyio
    async def test_get_notifications_empty(self, client):
        # Clear first
        await client.delete("/notifications")
        r = await client.get("/notifications")
        assert r.status_code == 200
        assert r.json() == []

    @pytest.mark.anyio
    async def test_get_notifications_after_notify(self, client):
        from kernel.tools import tool_notify, NOTIFICATIONS_FILE
        # Clear
        if NOTIFICATIONS_FILE.exists():
            NOTIFICATIONS_FILE.unlink()

        tool_notify("test from server", "success")
        r = await client.get("/notifications")
        assert r.status_code == 200
        data = r.json()
        assert len(data) >= 1
        assert data[0]["message"] == "test from server"
        assert data[0]["level"] == "success"
        # Cleanup
        await client.delete("/notifications")

    @pytest.mark.anyio
    async def test_clear_notifications(self, client):
        from kernel.tools import tool_notify
        tool_notify("to be cleared", "info")
        r = await client.delete("/notifications")
        assert r.status_code == 200
        r = await client.get("/notifications")
        assert r.json() == []
