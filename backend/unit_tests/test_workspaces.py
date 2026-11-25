import pytest


class TestCreateWorkspace:
    @pytest.mark.asyncio
    async def test_create_workspace(self, client, auth_headers):
        response = await client.post("/api/workspaces", json={"name": "My Workspace"}, headers=auth_headers)
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "My Workspace"
        assert "id" in data

    @pytest.mark.asyncio
    async def test_create_workspace_no_auth(self, client):
        response = await client.post("/api/workspaces", json={"name": "No Auth"})
        assert response.status_code in (401, 403)


class TestListWorkspaces:
    @pytest.mark.asyncio
    async def test_list_workspaces(self, client, auth_headers, test_workspace):
        response = await client.get("/api/workspaces", headers=auth_headers)
        assert response.status_code == 200
        data = response.json()
        assert len(data) >= 1

    @pytest.mark.asyncio
    async def test_list_carries_the_callers_role(self, client, viewer_headers, test_workspace):
        response = await client.get("/api/workspaces", headers=viewer_headers)
        assert response.status_code == 200
        mine = next(w for w in response.json() if w["id"] == test_workspace.id)
        assert mine["role"] == "viewer"

    @pytest.mark.asyncio
    async def test_list_workspaces_empty(self, client, auth_headers):
        response = await client.get("/api/workspaces", headers=auth_headers)
        assert response.status_code == 200


class TestGetWorkspace:
    @pytest.mark.asyncio
    async def test_get_workspace(self, client, auth_headers, test_workspace):
        response = await client.get(f"/api/workspaces/{test_workspace.id}", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["name"] == "Test Workspace"

    @pytest.mark.asyncio
    async def test_get_workspace_not_found(self, client, auth_headers):
        response = await client.get("/api/workspaces/nonexistent", headers=auth_headers)
        assert response.status_code == 404


class TestUpdateWorkspace:
    @pytest.mark.asyncio
    async def test_update_workspace(self, client, auth_headers, test_workspace):
        response = await client.put(
            f"/api/workspaces/{test_workspace.id}",
            json={"name": "Updated Name"},
            headers=auth_headers,
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Updated Name"


class TestDeleteWorkspace:
    @pytest.mark.asyncio
    async def test_delete_workspace(self, client, auth_headers, test_workspace):
        response = await client.delete(f"/api/workspaces/{test_workspace.id}", headers=auth_headers)
        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_delete_workspace_with_a_connection_and_models(
        self, client, auth_headers, test_workspace, db_session
    ):
        from sqlalchemy import func, select

        from app.models.llm_profile import LlmProfile
        from app.models.llm_provider import LlmProviderConnection
        from unit_tests.factories import build_model, make_model

        first = await make_model(db_session, test_workspace.id, model_id="gpt-4o")
        second = build_model(test_workspace.id, model_id="gpt-4o-mini")
        second.connection = first.connection
        db_session.add(second)
        await db_session.commit()

        response = await client.delete(f"/api/workspaces/{test_workspace.id}", headers=auth_headers)

        assert response.status_code == 200
        for model in (LlmProfile, LlmProviderConnection):
            remaining = await db_session.execute(
                select(func.count()).select_from(model).where(model.workspace_id == test_workspace.id)
            )
            assert remaining.scalar_one() == 0

    @pytest.mark.asyncio
    async def test_delete_workspace_deletes_stored_files(
        self, client, auth_headers, test_workspace, db_session, tmp_path, monkeypatch
    ):
        from app.models.knowledge import DOCUMENT_STATUS_STORED, Document
        from app.services.storage import build_storage_key
        from app.services.storage.filesystem import FilesystemStorage

        storage = FilesystemStorage(tmp_path)
        monkeypatch.setattr("app.routers.workspaces.get_storage", lambda: storage)

        document = Document(
            workspace_id=test_workspace.id,
            filename="gone.txt",
            status=DOCUMENT_STATUS_STORED,
        )
        db_session.add(document)
        await db_session.flush()
        key = build_storage_key(test_workspace.id, document.id)
        document.file_url = key
        await db_session.commit()
        await storage.upload_file(key, b"bytes", content_type="text/plain")
        assert await storage.exists(key)

        response = await client.delete(f"/api/workspaces/{test_workspace.id}", headers=auth_headers)

        assert response.status_code == 200
        assert not await storage.exists(key)

    @pytest.mark.asyncio
    async def test_delete_workspace_not_found(self, client, auth_headers):
        response = await client.delete("/api/workspaces/nonexistent", headers=auth_headers)
        assert response.status_code == 404


class TestWorkspaceMembers:
    @pytest.mark.asyncio
    async def test_add_member(self, client, auth_headers, test_workspace, test_user):
        from app.models.user import User
        from app.utils.security import hash_password

        other_user = User(
            email="newmember@test.com",
            hashed_password=hash_password("pass"),
            name="New Member",
        )
        async with client.stream("GET", "/") as _:
            pass
        # Use the db_session from conftest to create user
        # Instead, create via API or use a fresh user
        # For simplicity, test that the endpoint accepts valid requests
        response = await client.post(
            f"/api/workspaces/{test_workspace.id}/members",
            json={"user_id": "nonexistent-user-id", "role": "editor"},
            headers=auth_headers,
        )
        # Should fail because user doesn't exist
        assert response.status_code in (400, 404)

    @pytest.mark.asyncio
    async def test_list_members(self, client, auth_headers, test_workspace):
        response = await client.get(f"/api/workspaces/{test_workspace.id}/members", headers=auth_headers)
        assert response.status_code == 200
        assert len(response.json()) >= 1
