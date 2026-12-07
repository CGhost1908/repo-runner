import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.api.routes as routes
from backend.main import app
from backend.services import recipes
from backend.services.project_meta import ProjectMetaManager
from backend.services.recipes import RecipeStore, RecipeStoreError

SAVED = {
    "framework": "flask", "install_command": "pip install -r requirements.txt", "run_command": "flask run --port 8000",
    "port": 8000, "entrypoint": "app.py", "is_standard": True,
    "services": [{"id": "backend", "role": "backend", "name": "API", "framework": "flask", "working_dir": ".",
                  "install_command": "pip install -r requirements.txt", "run_command": "flask run --port 8000",
                  "port": 8000, "enabled": True}],
    "env_vars": {"OPENAI_API_KEY": "sk-secret", "DEBUG": "1"},
}


def store(handler, token="user-jwt"):
    return RecipeStore("https://x.supabase.co", "anon", httpx.Client(transport=httpx.MockTransport(handler)), token)


def test_shareable_recipe_keeps_env_names_not_values():
    row = recipes.shareable_recipe(SAVED, "Owner/Repo", "abc1234")
    assert row["env_keys"] == ["DEBUG", "OPENAI_API_KEY"]
    assert "sk-secret" not in json.dumps(row) and "env_vars" not in row
    assert row["repo"] == "owner/repo" and row["commit"] == "abc1234"


def test_disabled_store_makes_no_request():
    s = RecipeStore("", "", httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("ag cagrisi"))))
    assert not s.enabled
    with pytest.raises(RecipeStoreError):
        s.find("a/b", None)


def test_find_prefers_same_commit_then_newest():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json=[{"id": "new", "commit": "bbb"}, {"id": "old", "commit": "aaa"}])

    s = store(handler)
    assert s.find("Owner/Repo", "aaa")["id"] == "old"
    assert s.find("owner/repo", "zzz")["id"] == "new"
    assert seen[0].url.params["repo"] == "eq.owner/repo"
    assert seen[0].headers["apikey"] == "anon" and seen[0].headers["authorization"] == "Bearer user-jwt"


def test_publish_requires_login_and_rejects_env_values():
    with pytest.raises(RecipeStoreError, match="giris"):
        store(lambda r: httpx.Response(201, json=[{}]), token="").publish({"repo": "a/b"})
    with pytest.raises(RecipeStoreError, match="Env"):
        store(lambda r: httpx.Response(201, json=[{}])).publish({"repo": "a/b", "env_vars": {"K": "v"}})


def test_community_services_from_top_level_commands():
    svcs = recipes.community_services({"framework": "node", "install_command": "npm ci", "run_command": "npm start"}, 3000)
    assert svcs[0]["port"] == 3000 and recipes.recipe_commands({"services": svcs}) == ["npm ci", "npm start"]


def test_run_rejects_unapproved_community_commands(monkeypatch):
    async def noop(*a, **k):
        return None

    monkeypatch.setattr(routes, "_execute_pipeline", noop)
    services = recipes.community_services(SAVED, 8000)
    fp = recipes.services_fingerprint(services)
    monkeypatch.setattr(routes, "pending_community", {fp})
    client = TestClient(app)
    body = {"local_path": "x", "services": services}
    assert client.post("/api/run", json=body).status_code == 403
    assert client.post("/api/run", json={**body, "approved_recipe": fp}).status_code == 200
    # Kullanici komutu degistirdiyse artik topluluk komutu degil: normal calisir.
    edited = [{**services[0], "run_command": "flask run --port 9000"}]
    assert client.post("/api/run", json={"local_path": "x", "services": edited}).status_code == 200


def _use_store(monkeypatch, handler, token="user-jwt"):
    s = store(handler, token)
    for attr in ("url", "key", "user_token", "_client"):
        monkeypatch.setattr(routes.recipe_store, attr, getattr(s, attr))


def test_detect_returns_community_recipe_with_stats(tmp_path, monkeypatch):
    def handler(req):
        if req.url.path.endswith("/recipes"):
            return httpx.Response(200, json=[{"id": "r9", "repo": "owner/app", "commit": "abc1234", **SAVED}])
        return httpx.Response(200, json=[{"status": "SUCCESS"}, {"status": "FAILED"}, {"status": "SUCCESS"}])

    _use_store(monkeypatch, handler)
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, run_id: tmp_path)
    monkeypatch.setattr(recipes, "repo_commit", lambda p: "abc1234")
    monkeypatch.setattr(routes, "pending_community", set())
    res = TestClient(app).post("/api/detect", json={"repo_url": "https://github.com/Owner/App"})
    body = res.json()
    assert res.status_code == 200 and body["recipe_source"] == "community"
    cr = body["community_recipe"]
    assert cr["same_commit"] and (cr["success_runs"], cr["total_runs"]) == (2, 3)
    assert cr["commands"] == ["pip install -r requirements.txt", "flask run --port 8000"]
    assert cr["fingerprint"] in routes.pending_community


def test_successful_approved_run_is_reported(monkeypatch):
    posted = []
    _use_store(monkeypatch, lambda r: posted.append(json.loads(r.content)) or httpx.Response(201, json=[{}]))

    async def fake_pipeline(run_id, request):
        routes.active_runs[run_id] = {"status": "RUNNING", "is_healthy": True}

    monkeypatch.setattr(routes, "_execute_pipeline", fake_pipeline)
    req = routes.RunRequest(local_path="x", approved_recipe="fp", community_recipe_id="r9")
    asyncio.run(routes._pipeline_with_report("t1", req))
    assert posted and posted[0]["recipe_id"] == "r9" and posted[0]["status"] == "SUCCESS"
    # Onaysiz ya da topluluk disi calistirma raporlanmaz
    asyncio.run(routes._pipeline_with_report("t2", routes.RunRequest(local_path="x")))
    assert len(posted) == 1


def test_publish_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(routes.settings, "workspace_dir", tmp_path)
    posted = []
    s = store(lambda r: posted.append(json.loads(r.content)) or httpx.Response(201, json=[{"id": "r1"}]))
    for attr in ("url", "key", "user_token", "_client"):
        monkeypatch.setattr(routes.recipe_store, attr, getattr(s, attr))
    proj = tmp_path / "app1"
    proj.mkdir()
    client = TestClient(app)
    assert client.post("/api/recipes/publish/app1").status_code == 409
    ProjectMetaManager.record_run_result(proj, "SUCCESS", recipe=SAVED, repo_url="https://github.com/Owner/App1")
    res = client.post("/api/recipes/publish/app1")
    assert res.status_code == 200 and res.json()["id"] == "r1"
    assert posted[0]["repo"] == "owner/app1" and "sk-secret" not in json.dumps(posted[0])
