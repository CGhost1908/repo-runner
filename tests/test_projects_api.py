import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import backend.api.projects as projects
import backend.api.routes as routes
from backend.main import app


def test_delete_project_rejects_path_outside_workspace(tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    keep = tmp_path / "keep"
    keep.mkdir()
    monkeypatch.setattr(routes.settings, "workspace_dir", ws)
    for name in ("..", "../keep", str(keep)):
        with pytest.raises(HTTPException) as ei:
            projects.delete_project(name)
        assert ei.value.status_code == 400
    assert keep.exists() and ws.exists()


def test_delete_project_removes_workspace_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(routes.settings, "workspace_dir", tmp_path)
    (tmp_path / "app1" / "src").mkdir(parents=True)
    res = TestClient(app).delete("/api/projects/app1")
    assert res.status_code == 200
    assert not (tmp_path / "app1").exists()
