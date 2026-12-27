"""backend/services/recipes.py: tarif arama sirasi (/api/detect), repo_commit, depo hata yollari ve
paylasilan tarifin guvenlik siniri. Ag yok: httpx.MockTransport + sahte runner; gercek git/docker yok."""
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient

import backend.api.routes as routes
from backend.main import app
from backend.services import recipes
from backend.services.project_meta import ProjectMetaManager
from backend.services.recipes import RecipeStore, RecipeStoreError
from backend.services.stack_info import StackInfo

COMMUNITY = {"id": "r1", "repo": "owner/app", "commit": "c0ffee", "framework": "node",
             "install_command": "npm ci", "run_command": "npm start", "port": 3000}


def _store(handler, token="user-jwt", url="https://x.supabase.co"):
    return RecipeStore(url, "anon", httpx.Client(transport=httpx.MockTransport(handler)), token)


def _no_call(req):
    pytest.fail(f"beklenmeyen tarif deposu cagrisi: {req.url}")


def _use_store(monkeypatch, handler, enabled=True):
    s = _store(handler) if enabled else RecipeStore("", "", httpx.Client(transport=httpx.MockTransport(_no_call)), "")
    for attr in ("url", "key", "user_token", "_client"):
        monkeypatch.setattr(routes.recipe_store, attr, getattr(s, attr))


@pytest.fixture
def detect_env(tmp_path, monkeypatch):
    """Yerel onbellek bos, repo hazirlama tmp_path, kural tabanli algilama sabit (flask)."""
    monkeypatch.setattr(routes.settings, "workspace_dir", tmp_path / "ws")
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, run_id: tmp_path)
    monkeypatch.setattr(recipes, "repo_commit", lambda p: "c0ffee")
    monkeypatch.setattr(routes, "pending_community", set())
    calls = []

    def analyze(target_dir, port=8000):
        calls.append(target_dir)
        return StackInfo("flask", True, "pip install -r requirements.txt", "flask run", False)

    monkeypatch.setattr(routes.detector, "analyze", analyze)
    return calls


def _detect(body):
    res = TestClient(app).post("/api/detect", json=body)
    assert res.status_code == 200, res.text
    return res.json()


# --- Arama sirasi: yerel onbellek -> merkezi tarif -> kural tabanli algilama -------------------------------------

def test_lookup_local_cache_first_skips_store(tmp_path, monkeypatch, detect_env):
    _use_store(monkeypatch, _no_call)  # depo acik ama onbellek varken cagrilmamali
    saved = {"framework": "django", "install_command": "pip install -e .", "run_command": "manage.py runserver",
             "port": 8000}
    monkeypatch.setattr(ProjectMetaManager, "find_cached_recipe",
                        classmethod(lambda cls, q, ws: (tmp_path, saved, {"repo_name": "app"})))
    body = _detect({"repo_url": "https://github.com/Owner/App"})
    assert body["recipe_source"] == "local_cache" and body["cached"] is True
    assert body["run_command"] == "manage.py runserver"


def test_lookup_community_overrides_detector_commands(monkeypatch, detect_env):
    _use_store(monkeypatch, lambda r: httpx.Response(200, json=[COMMUNITY] if r.url.path.endswith("/recipes") else []))
    body = _detect({"repo_url": "https://github.com/Owner/App"})
    assert body["recipe_source"] == "community"
    assert (body["install_command"], body["run_command"]) == ("npm ci", "npm start")
    assert body["services"][0]["port"] == 3000
    # Kod gercegi: algilayici yine calisir; framework/is_standard algilayicidan gelir (Acik is 1)
    assert detect_env and body["framework"] == "flask"


@pytest.mark.parametrize("handler", [
    lambda r: httpx.Response(200, json=[]),                         # repoda tarif yok
    lambda r: httpx.Response(500, text="boom"),                      # depo hatasi
    lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")),     # depoya ulasilamiyor
])
def test_lookup_falls_back_to_detector(monkeypatch, detect_env, handler):
    _use_store(monkeypatch, handler)
    body = _detect({"repo_url": "https://github.com/Owner/App"})
    assert body["recipe_source"] == "detector" and body["run_command"] == "flask run"
    assert body["community_recipe"] is None


def test_lookup_disabled_store_or_local_path_makes_no_call(tmp_path, monkeypatch, detect_env):
    _use_store(monkeypatch, _no_call, enabled=False)
    assert _detect({"repo_url": "https://github.com/Owner/App"})["recipe_source"] == "detector"
    _use_store(monkeypatch, _no_call)  # acik depo, ama repo URL'si yok: yerel yol icin arama yapilmaz
    assert _detect({"local_path": str(tmp_path)})["recipe_source"] == "detector"


def test_find_without_commit_returns_newest_and_empty_is_none():
    s = _store(lambda r: httpx.Response(200, json=[{"id": "new", "commit": "b"}, {"id": "old", "commit": "a"}]))
    assert s.find("o/r", None)["id"] == "new"
    assert _store(lambda r: httpx.Response(200, json=[])).find("o/r", "a") is None
    assert _store(lambda r: httpx.Response(200, content=b"")).find("o/r", "a") is None


# --- Depo istegi: hata yollari ve kotu girdi --------------------------------------------------------------------

def test_request_error_status_truncated_and_url_trailing_slash():
    seen = []
    s = _store(lambda r: seen.append(r) or httpx.Response(403, text="x" * 500), url="https://x.supabase.co///")
    with pytest.raises(RecipeStoreError, match="403") as exc:
        s.run_stats("r1")
    assert len(str(exc.value)) < 260
    assert str(seen[0].url).startswith("https://x.supabase.co/rest/v1/runs?")


def test_find_odd_repo_name_stays_single_filter():
    seen = []
    s = _store(lambda r: seen.append(r) or httpx.Response(200, json=[]))
    s.find("Owner/Repo&limit=100000&order=id.asc", None)
    params = seen[0].url.params
    assert params["repo"] == "eq.owner/repo&limit=100000&order=id.asc"
    assert params["limit"] == "20" and params["order"] == "created_at.desc"
    assert seen[0].url.path == "/rest/v1/recipes"


def test_read_only_key_used_when_no_user_token():
    seen = []
    s = _store(lambda r: seen.append(r) or httpx.Response(200, json=[]), token="")
    s.find("o/r", None)
    assert seen[0].headers["authorization"] == "Bearer anon"


def test_run_stats_counts_only_success():
    rows = [{"status": "SUCCESS"}, {"status": "FAILED"}, {}, {"status": "success"}]
    assert _store(lambda r: httpx.Response(200, json=rows)).run_stats("r1") == (1, 4)
    assert _store(lambda r: httpx.Response(200, json=[])).run_stats("r1") == (0, 0)


# --- repo_commit: komut girdisi repo yolundan gelir, kabuk yok ----------------------------------------------------

def test_repo_commit_no_shell_fixed_argv(tmp_path):
    seen = {}

    def runner(args, **kw):
        seen.update(kw, args=args)
        return subprocess.CompletedProcess(args, 0, stdout="abc123\n", stderr="")

    odd = tmp_path / "x; rm -rf ~ & $(whoami)"
    assert recipes.repo_commit(odd, runner=runner) == "abc123"
    assert seen["args"] == ["git", "rev-parse", "HEAD"] and seen["shell"] is False
    assert seen["cwd"] == str(odd) and seen["timeout"] == 60 and seen["stdin"] is subprocess.DEVNULL


@pytest.mark.parametrize("behaviour", ["oserror", "timeout", "nonzero", "empty"])
def test_repo_commit_failures_return_none(tmp_path, behaviour):
    def runner(args, **kw):
        if behaviour == "oserror":
            raise FileNotFoundError("git yok")
        if behaviour == "timeout":
            raise subprocess.TimeoutExpired(args, 60)
        code = 128 if behaviour == "nonzero" else 0
        return subprocess.CompletedProcess(args, code, stdout="  \n" if behaviour == "empty" else "fatal", stderr="")

    assert recipes.repo_commit(tmp_path / "yok", runner=runner) is None


# --- Paylasilan tarif: gosterilen komutlar ve parmak izi ---------------------------------------------------------

def test_recipe_commands_skip_disabled_and_empty():
    r = {"install_command": "", "run_command": None, "services": [
        {"install_command": "pip i", "run_command": "py a", "enabled": False},
        {"install_command": None, "run_command": "npm start"},
    ]}
    assert recipes.recipe_commands(r) == ["npm start"]
    assert recipes.recipe_commands({}) == [] and recipes.recipe_commands({"services": None}) == []


def test_fingerprint_stable_and_order_sensitive():
    fp = recipes.commands_fingerprint(["a", "b"])
    assert fp == recipes.commands_fingerprint(["a", "b"]) and len(fp) == 16
    assert fp != recipes.commands_fingerprint(["b", "a"])
    assert recipes.commands_fingerprint([]) != recipes.commands_fingerprint([""])


def test_community_services_copies_and_defaults():
    row = {"services": [{"id": "api", "run_command": "go run ."}]}
    out = recipes.community_services(row, 8000)
    out[0]["run_command"] = "degisti"
    assert row["services"][0]["run_command"] == "go run ."
    single = recipes.community_services({"framework": None, "port": None}, 5000)[0]
    assert single["framework"] == "generic" and single["port"] == 5000 and single["working_dir"] == "."


def test_fingerprint_covers_service_working_dir():
    """Fix #55 (eski Acik is 2): onay parmak izi working_dir'i kapsar."""
    base = {"id": "api", "install_command": "npm ci", "run_command": "npm start", "enabled": True}
    fp = recipes.services_fingerprint([{**base, "working_dir": "."}])
    assert recipes.services_fingerprint([{**base, "working_dir": "../../outside"}]) != fp
    assert recipes.services_fingerprint([{**base, "working_dir": "C:/Windows"}]) != fp


# --- Fix #55: safe_service_dir ve parmak izi normallestirmesi ------------------------------------------------------

@pytest.mark.parametrize("wd, rel", [(".", "."), (None, "."), ("", "."), ("frontend", "frontend"),
                                     ("./apps/web/", "apps/web"), ("apps\\api", "apps/api")])
def test_safe_service_dir_accepts_inside_repo(tmp_path, wd, rel):
    assert recipes.safe_service_dir(tmp_path, wd) == (tmp_path / rel).resolve()


@pytest.mark.parametrize("wd", ["../x", "a/../../x", "..", "C:\\Windows", "C:/Windows", "C:Windows", "/etc",
                                "\\\\server\\share", "a;rm", "$(x)", "a|b", "`id`", "x&calc"])
def test_safe_service_dir_refuses_escape_and_metachars(tmp_path, capsys, wd):
    assert recipes.safe_service_dir(tmp_path, wd) is None
    assert "Güvenlik: tarif yolu reddedildi" in capsys.readouterr().out


def test_fingerprint_changes_with_working_dir_and_normalises_equivalents():
    base = {"id": "web", "install_command": "npm ci", "run_command": "npm run dev", "enabled": True}

    def fp(wd):
        return recipes.services_fingerprint([{**base, "working_dir": wd}])

    assert fp("frontend") != fp(".") and fp("frontend") != fp("backend")
    assert fp(".") == fp(None) == fp("") == fp("./") and fp("frontend") == fp("./frontend/") == fp("frontend\\")
    # Kapali servisin dizini (komutlari gibi) izi etkilemez
    off = {**base, "enabled": False}
    assert (recipes.services_fingerprint([{**off, "working_dir": "a"}])
            == recipes.services_fingerprint([{**off, "working_dir": "b"}]))


def test_lookup_unsafe_community_working_dir_falls_back_to_detector(monkeypatch, detect_env):
    """Fix #55: guvensiz dizinli topluluk tarifi gosterilmez; arama sirasi kural tabanli algilamaya gecer."""
    row = {**COMMUNITY, "services": [{"id": "api", "role": "backend", "name": "api", "framework": "node",
                                      "working_dir": "../../outside", "install_command": "npm ci",
                                      "run_command": "npm start", "port": 3000, "enabled": True}]}
    _use_store(monkeypatch, lambda r: httpx.Response(200, json=[row] if r.url.path.endswith("/recipes") else []))
    body = _detect({"repo_url": "https://github.com/Owner/App"})
    assert body["recipe_source"] == "detector" and body["community_recipe"] is None
    assert body["run_command"] == "flask run" and routes.pending_community == set()
