import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

import backend.api.projects as projects
import backend.api.routes as routes
from backend.main import app
from backend.models import StatusEnum
from backend.services import recipes
from backend.services.project_meta import ProjectMetaManager
from backend.services.recipes import RecipeStoreError


SAMPLE_RECIPE = {
    "framework": "fastapi",
    "install_command": "pip install -r requirements.txt",
    "run_command": "uvicorn main:app --port 8000",
    "port": 8000,
    "entrypoint": "main.py",
    "is_standard": True,
    "services": [
        {
            "id": "backend",
            "role": "backend",
            "name": "API",
            "framework": "fastapi",
            "working_dir": ".",
            "install_command": "pip install -r requirements.txt",
            "run_command": "uvicorn main:app --port 8000",
            "port": 8000,
            "enabled": True,
        }
    ],
    "env_vars": {"SECRET_TOKEN": "super-secret-token-value", "DATABASE_URL": "postgres://user:pass@localhost/db"},
}


@pytest.fixture
def isolated_workspace(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    ws.mkdir()
    monkeypatch.setattr(routes.settings, "workspace_dir", ws)

    saved_settings = dict(projects.user_settings_state)
    saved_runs = dict(routes.active_runs)
    saved_ws = {k: list(v) for k, v in routes.ws_connections.items()}
    saved_procs = dict(routes.process_runner._processes)

    routes.active_runs.clear()
    routes.ws_connections.clear()
    routes.process_runner._processes.clear()

    try:
        yield ws
    finally:
        projects.user_settings_state.clear()
        projects.user_settings_state.update(saved_settings)
        routes.active_runs.clear()
        routes.active_runs.update(saved_runs)
        routes.ws_connections.clear()
        routes.ws_connections.update(saved_ws)
        routes.process_runner._processes.clear()
        routes.process_runner._processes.update(saved_procs)


def _make_project(
    ws: Path,
    folder: str,
    *,
    name: str | None = None,
    owner: str = "Local",
    repo_url: str = "",
    framework: str = "fastapi",
    status: str = "NEVER_RUN",
    created_at: float = 100.0,
    last_run_at: float = 0.0,
    saved_recipe: dict | None = None,
) -> Path:
    proj = ws / folder
    proj.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": folder,
        "repo_name": name or folder,
        "repo_owner": owner,
        "repo_url": repo_url,
        "path": proj.as_posix(),
        "framework": framework,
        "is_standard": True,
        "created_at": created_at,
        "last_run_at": last_run_at,
        "last_run_status": status,
        "saved_recipe": saved_recipe,
    }
    ProjectMetaManager.save_meta(proj, meta)
    return proj


# 1. GET /api/settings and POST /api/settings
def test_get_settings_returns_expected_keys(isolated_workspace):
    res = TestClient(app).get("/api/settings")
    assert res.status_code == 200
    body = res.json()
    for key in ("ollama_url", "default_ai_engine", "default_port", "alt_ports", "preferred_env", "workspace_dir"):
        assert key in body


def test_post_settings_updates_partial_fields_and_persists(isolated_workspace):
    client = TestClient(app)
    res = client.post("/api/settings", json={"default_ai_engine": "gemini", "default_port": 9001})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "saved"
    assert body["settings"]["default_ai_engine"] == "gemini"
    assert body["settings"]["default_port"] == 9001
    assert body["settings"]["preferred_env"] == "venv"

    fetched = client.get("/api/settings").json()
    assert fetched["default_ai_engine"] == "gemini"
    assert fetched["default_port"] == 9001


# 2. GET /api/system/stats
def test_system_stats_counts_runs_and_saved_projects(isolated_workspace):
    (isolated_workspace / "proj1").mkdir()
    (isolated_workspace / "proj2").mkdir()
    (isolated_workspace / "not_a_dir.txt").write_text("x", encoding="utf-8")

    routes.active_runs["r1"] = {"status": StatusEnum.RUNNING, "is_healthy": True}
    routes.active_runs["r2"] = {"status": StatusEnum.RUNNING, "is_healthy": False}
    routes.active_runs["r3"] = {"status": StatusEnum.STOPPED, "is_healthy": True}
    routes.active_runs["r4"] = {"status": StatusEnum.FAILED, "is_healthy": False}

    res = TestClient(app).get("/api/system/stats")
    assert res.status_code == 200
    body = res.json()
    assert body["total_runs"] == 4
    assert body["running_now"] == 2
    assert body["healthy_now"] == 2
    assert body["saved_projects_count"] == 2
    assert body["workspace_dir"] == str(isolated_workspace)


def test_system_stats_handles_missing_workspace_dir(tmp_path, monkeypatch, isolated_workspace):
    missing = tmp_path / "does_not_exist"
    monkeypatch.setattr(routes.settings, "workspace_dir", missing)
    res = TestClient(app).get("/api/system/stats")
    assert res.status_code == 200
    assert res.json()["saved_projects_count"] == 0


# 3. GET /api/projects
def test_list_projects_skips_det_temp_folders_and_files(isolated_workspace):
    _make_project(isolated_workspace, "det_temp_123", name="det_temp_123")
    _make_project(isolated_workspace, "real_app", name="real_app")
    (isolated_workspace / "stray.txt").write_text("ignore", encoding="utf-8")

    res = TestClient(app).get("/api/projects")
    assert res.status_code == 200
    ids = [p["id"] for p in res.json()]
    assert ids == ["real_app"]


def test_list_projects_filters_by_status_and_all(isolated_workspace):
    _make_project(isolated_workspace, "p_ok", status="SUCCESS")
    _make_project(isolated_workspace, "p_fail", status="FAILED")
    _make_project(isolated_workspace, "p_new", status="NEVER_RUN")

    client = TestClient(app)
    assert [p["id"] for p in client.get("/api/projects", params={"status": "SUCCESS"}).json()] == ["p_ok"]
    assert [p["id"] for p in client.get("/api/projects", params={"status": "failed"}).json()] == ["p_fail"]
    all_ids = {p["id"] for p in client.get("/api/projects", params={"status": "all"}).json()}
    assert all_ids == {"p_ok", "p_fail", "p_new"}


def test_list_projects_sorts_by_name_asc_and_desc(isolated_workspace):
    _make_project(isolated_workspace, "f_b", name="beta")
    _make_project(isolated_workspace, "f_a", name="Alpha")
    _make_project(isolated_workspace, "f_c", name="gamma")

    client = TestClient(app)
    asc = [p["name"] for p in client.get("/api/projects", params={"sort_by": "name_asc"}).json()]
    desc = [p["name"] for p in client.get("/api/projects", params={"sort_by": "name_desc"}).json()]
    assert asc == ["Alpha", "beta", "gamma"]
    assert desc == ["gamma", "beta", "Alpha"]


def test_list_projects_sorts_by_status_created_and_recent(isolated_workspace):
    _make_project(isolated_workspace, "p_fail", status="FAILED", created_at=300.0, last_run_at=50.0)
    _make_project(isolated_workspace, "p_ok", status="SUCCESS", created_at=100.0, last_run_at=200.0)
    _make_project(isolated_workspace, "p_run", status="RUNNING", created_at=200.0, last_run_at=100.0)
    _make_project(isolated_workspace, "p_stop", status="STOPPED", created_at=250.0, last_run_at=150.0)
    _make_project(isolated_workspace, "p_never", status="NEVER_RUN", created_at=400.0, last_run_at=0.0)

    client = TestClient(app)
    by_status = [p["id"] for p in client.get("/api/projects", params={"sort_by": "status"}).json()]
    assert by_status == ["p_ok", "p_run", "p_never", "p_stop", "p_fail"]

    by_created = [p["id"] for p in client.get("/api/projects", params={"sort_by": "created"}).json()]
    assert by_created == ["p_never", "p_fail", "p_stop", "p_run", "p_ok"]

    by_recent = [p["id"] for p in client.get("/api/projects", params={"sort_by": "recent"}).json()]
    assert by_recent == ["p_ok", "p_stop", "p_run", "p_fail", "p_never"]


# 4. DELETE /api/projects/{name}
def test_delete_project_http_rejects_encoded_subpath_and_traversal(tmp_path, isolated_workspace):
    outside = tmp_path / "outside"
    outside.mkdir()
    nested = isolated_workspace / "parent" / "child"
    nested.mkdir(parents=True)

    client = TestClient(app)
    for bad in ("..%5Coutside", "parent%5Cchild", str(outside).replace("\\", "%5C")):
        res = client.delete(f"/api/projects/{bad}")
        assert res.status_code == 400, f"Expected 400 for {bad}, got {res.status_code}"
    assert outside.exists()
    assert nested.exists()


def test_delete_project_returns_404_when_missing(isolated_workspace):
    res = TestClient(app).delete("/api/projects/does_not_exist")
    assert res.status_code == 404


def test_delete_project_stops_only_matching_project_runs(isolated_workspace, monkeypatch):
    proj_a = _make_project(isolated_workspace, "proj_a")
    proj_b = _make_project(isolated_workspace, "proj_b")

    routes.active_runs["run_a"] = {"target_dir": str(proj_a), "status": StatusEnum.RUNNING}
    routes.active_runs["run_b"] = {"target_dir": str(proj_b), "status": StatusEnum.RUNNING}
    routes.process_runner._processes["run_a"] = object()
    routes.process_runner._processes["run_b"] = object()

    stopped = []
    monkeypatch.setattr(routes.process_runner, "stop", lambda rid: stopped.append(rid))

    res = TestClient(app).delete("/api/projects/proj_a")
    assert res.status_code == 200
    assert res.json() == {"status": "deleted", "project": "proj_a"}
    assert stopped == ["run_a"]
    assert not proj_a.exists()
    assert proj_b.exists()


def test_delete_project_removes_readonly_git_objects_without_subprocess(isolated_workspace, monkeypatch):
    proj = _make_project(isolated_workspace, "ro_repo")
    obj_dir = proj / ".git" / "objects" / "ab"
    obj_dir.mkdir(parents=True)
    obj_file = obj_dir / "cdef1234567890"
    obj_file.write_text("blob", encoding="utf-8")
    os.chmod(obj_file, stat.S_IREAD)
    os.chmod(obj_dir, stat.S_IREAD)

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("subprocess.run must not be called"))

    res = TestClient(app).delete("/api/projects/ro_repo")
    assert res.status_code == 200
    assert res.json() == {"status": "deleted", "project": "ro_repo"}
    assert not proj.exists()


@pytest.mark.parametrize("proj_name", ["demo&calc", "demo%TEMP%"])
def test_delete_project_handles_cmd_metacharacters_in_name_without_subprocess(
    isolated_workspace, monkeypatch, proj_name
):
    proj = _make_project(isolated_workspace, proj_name)
    (proj / "app.py").write_text("print('ok')\n", encoding="utf-8")

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("subprocess.run must not be called"))

    res = TestClient(app).delete(f"/api/projects/{quote(proj_name, safe='')}")
    assert res.status_code == 200
    assert res.json() == {"status": "deleted", "project": proj_name}
    assert not proj.exists()


def test_delete_project_returns_500_when_rmtree_fails_and_never_calls_subprocess(isolated_workspace, monkeypatch):
    proj = _make_project(isolated_workspace, "locked_proj")

    def _raise_perm(*args, **kwargs):
        raise PermissionError("WinError 32: file in use")

    monkeypatch.setattr(shutil, "rmtree", _raise_perm)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("subprocess.run must not be called"))

    res = TestClient(app).delete("/api/projects/locked_proj")
    assert res.status_code == 500
    assert "Could not completely delete 'locked_proj'" in res.json()["detail"]
    assert proj.exists()


def test_projects_api_has_no_cmd_c_or_subprocess_run_static():
    src = Path(projects.__file__).read_text(encoding="utf-8")
    assert "subprocess.run" not in src
    assert "import subprocess" not in src
    assert "cmd" + "/c" not in src.replace(" ", "").replace("'", "").replace('"', "").replace(",", "")


def test_rmtree_readonly_safe_retries_via_os_walk_when_first_rmtree_leaves_dir(tmp_path, monkeypatch):
    target = tmp_path / "retry_target"
    sub = target / "sub"
    sub.mkdir(parents=True)
    ro_file = sub / "ro.txt"
    ro_file.write_text("locked", encoding="utf-8")
    os.chmod(ro_file, stat.S_IREAD)

    real_rmtree = shutil.rmtree
    calls = []

    def _flaky_rmtree(path, *args, **kwargs):
        calls.append(Path(path))
        if len(calls) == 1:
            raise PermissionError("simulated first-pass failure")
        return real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", _flaky_rmtree)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("subprocess.run must not be called"))

    projects._rmtree_readonly_safe(target)
    assert len(calls) == 2
    assert not target.exists()


def test_rmtree_readonly_safe_clears_nested_readonly_dirs_and_files(tmp_path, monkeypatch):
    target = tmp_path / "nested_ro"
    deep = target / "a" / "b"
    deep.mkdir(parents=True)
    f = deep / "pack.idx"
    f.write_bytes(b"pack")
    os.chmod(f, stat.S_IREAD)
    os.chmod(deep, stat.S_IREAD)
    os.chmod(target / "a", stat.S_IREAD)

    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("subprocess.run must not be called"))

    projects._rmtree_readonly_safe(target)
    assert not target.exists()


# 5. POST /api/recipes/publish/{name}
def test_publish_recipe_rejects_missing_project_and_invalid_path(isolated_workspace):
    client = TestClient(app)
    assert client.post("/api/recipes/publish/nonexistent").status_code == 404
    assert client.post("/api/recipes/publish/..%5Cescape").status_code == 400


def test_publish_recipe_requires_success_status_and_saved_recipe(isolated_workspace):
    _make_project(
        isolated_workspace,
        "failed_app",
        owner="octo",
        repo_url="https://github.com/octo/failed_app",
        status="FAILED",
        saved_recipe=SAMPLE_RECIPE,
    )
    _make_project(
        isolated_workspace,
        "no_recipe_app",
        owner="octo",
        repo_url="https://github.com/octo/no_recipe_app",
        status="SUCCESS",
        saved_recipe=None,
    )
    client = TestClient(app)
    assert client.post("/api/recipes/publish/failed_app").status_code == 409
    assert client.post("/api/recipes/publish/no_recipe_app").status_code == 409


def test_publish_recipe_requires_non_local_github_repo(isolated_workspace):
    _make_project(
        isolated_workspace,
        "no_url",
        owner="Local",
        repo_url="",
        status="SUCCESS",
        saved_recipe=SAMPLE_RECIPE,
    )
    _make_project(
        isolated_workspace,
        "local_owner",
        owner="Local",
        repo_url="C:/local/repo",
        status="SUCCESS",
        saved_recipe=SAMPLE_RECIPE,
    )
    client = TestClient(app)
    assert client.post("/api/recipes/publish/no_url").status_code == 409
    assert client.post("/api/recipes/publish/local_owner").status_code == 409


def test_publish_recipe_returns_503_when_store_disabled(isolated_workspace, monkeypatch):
    _make_project(
        isolated_workspace,
        "app_ok",
        owner="octo",
        repo_url="https://github.com/octo/app_ok",
        status="SUCCESS",
        saved_recipe=SAMPLE_RECIPE,
    )
    monkeypatch.setattr(routes.recipe_store, "url", "")
    monkeypatch.setattr(routes.recipe_store, "key", "")
    res = TestClient(app).post("/api/recipes/publish/app_ok")
    assert res.status_code == 503


def test_publish_recipe_returns_502_on_store_error(isolated_workspace, monkeypatch):
    _make_project(
        isolated_workspace,
        "app_err",
        owner="octo",
        repo_url="https://github.com/octo/app_err",
        status="SUCCESS",
        saved_recipe=SAMPLE_RECIPE,
    )
    monkeypatch.setattr(routes.recipe_store, "url", "https://x.supabase.co")
    monkeypatch.setattr(routes.recipe_store, "key", "anon")
    monkeypatch.setattr(recipes, "repo_commit", lambda p: "deadbeef")

    def boom(row):
        raise RecipeStoreError("upstream failure")

    monkeypatch.setattr(routes.recipe_store, "publish", boom)
    res = TestClient(app).post("/api/recipes/publish/app_err")
    assert res.status_code == 502
    assert "upstream failure" in res.json()["detail"]


def test_publish_recipe_200_strips_env_secret_values(isolated_workspace, monkeypatch):
    proj = _make_project(
        isolated_workspace,
        "app_pub",
        owner="Octo",
        repo_url="https://github.com/Octo/App-Pub",
        status="SUCCESS",
        saved_recipe=SAMPLE_RECIPE,
    )
    (proj / ".env").write_text("SECRET_TOKEN=disk-secret-123\nDATABASE_URL=postgres://disk\n", encoding="utf-8")

    monkeypatch.setattr(routes.recipe_store, "url", "https://x.supabase.co")
    monkeypatch.setattr(routes.recipe_store, "key", "anon")
    monkeypatch.setattr(recipes, "repo_commit", lambda p: "abc1234")

    published_payloads = []

    def fake_publish(row):
        published_payloads.append(row)
        return {"id": "recipe-42", "repo": row["repo"]}

    monkeypatch.setattr(routes.recipe_store, "publish", fake_publish)

    res = TestClient(app).post("/api/recipes/publish/app_pub")
    assert res.status_code == 200
    assert res.json() == {"id": "recipe-42", "repo": "octo/app-pub"}
    assert len(published_payloads) == 1

    payload = published_payloads[0]
    serialized = json.dumps(payload)
    assert payload["repo"] == "octo/app-pub"
    assert payload["commit"] == "abc1234"
    assert payload["env_keys"] == ["DATABASE_URL", "SECRET_TOKEN"]
    assert "env_vars" not in payload
    assert "super-secret-token-value" not in serialized
    assert "disk-secret-123" not in serialized
    assert "postgres://user:pass@localhost/db" not in serialized


# 6. WebSocket /ws/logs/{run_id}
def test_websocket_logs_streams_history_in_order_and_cleans_up(isolated_workspace):
    run_id = "ws-run-1"
    routes.active_runs[run_id] = {
        "status": StatusEnum.RUNNING,
        "logs": ["[1] cloning", "[2] installing", "[3] ready"],
    }

    with TestClient(app).websocket_connect(f"/ws/logs/{run_id}") as ws:
        assert run_id in routes.ws_connections
        assert len(routes.ws_connections[run_id]) == 1
        received = [ws.receive_json() for _ in range(3)]

    assert received == [
        {"run_id": run_id, "message": "[1] cloning"},
        {"run_id": run_id, "message": "[2] installing"},
        {"run_id": run_id, "message": "[3] ready"},
    ]
    assert routes.ws_connections.get(run_id) == []


def test_websocket_logs_inactive_run_connects_and_cleans_up(isolated_workspace):
    run_id = "ws-unknown-run"
    with TestClient(app).websocket_connect(f"/ws/logs/{run_id}") as ws:
        assert len(routes.ws_connections[run_id]) == 1
        ws.send_text("ping")
    assert routes.ws_connections.get(run_id) == []
