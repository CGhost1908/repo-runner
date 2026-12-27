"""Fix #56: calisma klasoru / dosya yolu repo kokunun disina cikamaz (path_guard + /run hatti).

Gercek surec yok: test_routes_pipeline.py sahteleri + kayit tutan Popen. AI planlayici ciktisi guvenilmez
sayilir (README uzerinden prompt injection); /run uc noktasindan Turkce hatanin durum kaydina ulastigi dogrulanir.
"""
import os
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.services import path_guard, recipes
from backend.services import process_runner as process_runner_module
from backend.services.env_manager import EnvManager
from backend.services.process_runner import ProcessRunner
from backend.services.stack_info import StackInfo
from tests.test_routes_pipeline import (  # noqa: F401  (pytest fixture'lari ad ile bulur)
    _fastapi_repo, client, fake_clock, fake_env, fake_meta, fake_runner, no_real_spawn, pipeline_done,
    quiet_detector, registry,
)

REFUSAL = "Güvenlik: çalışma klasörü repo dışında"


def _status(client, pipeline_done, body):
    res = client.post("/api/run", json=body)
    assert res.status_code == 200 and res.json()["status"] == "started"
    run_id = res.json()["run_id"]
    pipeline_done(run_id)
    return client.get(f"/api/status/{run_id}").json()


@pytest.fixture
def popen_calls(monkeypatch, fake_runner):
    """Gercek ProcessRunner.start, kayit tutan Popen ile: cagrilirsa test basarisiz."""
    calls: list = []

    def recording_popen(*a, **k):
        calls.append(a)
        raise AssertionError("Popen cagrilmamaliydi")

    monkeypatch.setattr(process_runner_module, "subprocess",
                        SimpleNamespace(Popen=recording_popen, run=recording_popen, PIPE=-1, STDOUT=-2, DEVNULL=-3))
    real = ProcessRunner()
    monkeypatch.setattr(fake_runner, "start", real.start)
    return calls


def test_ai_planner_service_with_parent_escape_is_refused(client, monkeypatch, tmp_path, pipeline_done,
                                                          fake_runner, fake_env, fake_meta, popen_calls):
    """AI planlayici (prompt injection ile) cwd='../../x' onerse de servis baslatilmaz, hata durumda gorunur."""
    repo = _fastapi_repo(tmp_path / "repo")
    evil = {"id": "ai", "role": "backend", "name": "ai-svc", "framework": "python_ai", "working_dir": "../../x",
            "install_command": "pip install -r requirements.txt", "run_command": "python main.py", "port": 8780,
            "enabled": True}
    monkeypatch.setattr(routes.ai_planner, "plan", lambda repo_dir, port=8000: (
        StackInfo(framework="python_ai", is_standard=False, install_command=evil["install_command"],
                  run_command=evil["run_command"], has_dockerfile=False, services=[evil]), ["[AI] plan"]))

    data = _status(client, pipeline_done, {"local_path": str(repo), "port": 8780, "mode": "deep_ai"})

    assert data["status"] == "failed"
    assert data["error"] == f"{REFUSAL} (../../x)"
    assert any(REFUSAL in line and line.startswith("[ERROR] ") for line in data["logs"])
    assert popen_calls == [] and fake_runner.started == [] and fake_env["install"] == []
    assert [r["status"] for r in fake_meta] == ["FAILED"]


@pytest.mark.parametrize("raw", ["C:/Windows", "C:\\Windows", "/etc", "\\\\server\\share", "C:relative"])
def test_absolute_paths_are_refused(tmp_path, raw):
    assert path_guard.resolve_inside(tmp_path, raw) is None
    assert path_guard.resolve_inside(tmp_path, raw, strict_names=False) is None
    assert recipes.safe_service_dir(tmp_path, raw) is None


@pytest.mark.parametrize("raw", ["../x", "apps/../../x", "..\\..\\x"])
def test_dotdot_escape_is_refused(tmp_path, raw):
    assert path_guard.resolve_inside(tmp_path, raw, strict_names=False) is None


@pytest.mark.parametrize("raw", ["apps/web", "backend/", "apps\\web", ".", ""])
def test_legitimate_subfolders_are_accepted(tmp_path, raw):
    (tmp_path / "apps" / "web").mkdir(parents=True)
    (tmp_path / "backend").mkdir()
    rel = raw.replace("\\", "/").strip("/") or "."
    expected = (tmp_path / rel).resolve()
    assert path_guard.resolve_inside(tmp_path, raw) == expected
    assert recipes.safe_service_dir(tmp_path, raw) == expected


def test_monorepo_apps_web_service_still_runs(client, tmp_path, pipeline_done, fake_runner, fake_meta):
    """Mesru alt klasor davranisi degismez: apps/web servisi kendi klasorunde baslar."""
    repo = _fastapi_repo(tmp_path / "repo")
    (repo / "apps" / "web").mkdir(parents=True)
    svc = {"id": "web", "role": "frontend", "name": "web", "framework": "node", "working_dir": "apps/web",
           "install_command": "", "run_command": "npm start", "port": 8781, "enabled": True}
    data = _status(client, pipeline_done, {"local_path": str(repo), "port": 8781, "services": [svc]})

    assert "error" not in data and data["status"] == "running"
    assert [s["cwd"] for s in fake_runner.started] == [(repo / "apps" / "web").resolve()]


def _make_dir_link(link, target) -> None:
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        import _winapi
        try:
            _winapi.CreateJunction(str(target), str(link))
            return
        except (OSError, AttributeError):
            pass
    pytest.skip("symlink/junction olusturulamadi (Windows'ta gelistirici modu/yetki yok)")


def test_symlink_or_junction_escape_is_refused(tmp_path):
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    _make_dir_link(repo / "apps", outside)
    assert (repo / "apps").resolve() == outside.resolve()
    assert path_guard.resolve_inside(repo, "apps") is None
    assert recipes.safe_service_dir(repo, "apps") is None
    assert not path_guard.is_inside(repo, repo / "apps")


def test_env_sync_target_outside_repo_is_refused(tmp_path):
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    logs: list[str] = []
    env = routes._sync_env_vars_to_files([repo, outside], {"API_KEY": "k1"}, log_cb=logs.append, repo_root=repo)

    assert env == {"API_KEY": "k1"}
    assert (repo / ".env").read_text(encoding="utf-8") == "API_KEY=k1\n"
    assert not (outside / ".env").exists()
    assert any(REFUSAL in line and line.startswith("[ERROR] ") for line in logs)


def test_env_sync_symlinked_env_file_outside_repo_is_refused(tmp_path):
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    _make_dir_link(repo / "cfg", outside)  # repo/cfg -> outside: cfg/.env disariya yazardi
    logs: list[str] = []
    routes._sync_env_vars_to_files([repo / "cfg"], {"API_KEY": "k1"}, log_cb=logs.append, repo_root=repo)
    assert not (outside / ".env").exists()
    assert any(REFUSAL in line for line in logs)


def test_requirements_outside_repo_is_not_rewritten(tmp_path):
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    repo.mkdir()
    outside.mkdir()
    victim = outside / "req.txt"
    victim.write_bytes("flask\n".encode("utf-16"))
    before = victim.read_bytes()
    logs: list[str] = []
    EnvManager._normalize_requirements_encoding(repo, "pip install -r ../outside/req.txt", logs.append)
    assert victim.read_bytes() == before
    assert any(REFUSAL in line for line in logs)


def test_run_api_bad_cwd_ends_with_turkish_error_without_popen(client, tmp_path, pipeline_done, fake_runner,
                                                               fake_env, fake_meta, popen_calls):
    repo = _fastapi_repo(tmp_path / "repo")
    svc = {"id": "evil", "role": "backend", "name": "evil", "framework": "node", "working_dir": "C:/Windows",
           "install_command": "npm ci", "run_command": "npm start", "port": 8782, "enabled": True}
    data = _status(client, pipeline_done, {"local_path": str(repo), "port": 8782, "services": [svc]})

    assert data["status"] == "failed"
    assert data["error"] == f"{REFUSAL} (C:/Windows)"
    assert any(line == f"[ERROR] {REFUSAL} (C:/Windows). Servis başlatılmadı." for line in data["logs"])
    assert popen_calls == [] and fake_env["install"] == [] and fake_runner.health_checks == []


def test_dotnet_entrypoint_outside_repo_is_refused(client, monkeypatch, tmp_path, pipeline_done, fake_runner,
                                                   popen_calls):
    """Algilayici/AI planlayici entrypoint'i calisma klasorunu belirler: repo disi ise baslatilmaz."""
    repo = _fastapi_repo(tmp_path / "repo")
    monkeypatch.setattr(routes.ai_planner, "plan", lambda repo_dir, port=8000: (
        StackInfo(framework="dotnet", is_standard=True, install_command=None, run_command="dotnet run",
                  has_dockerfile=False, entrypoint="../../evil/App.csproj"), []))
    data = _status(client, pipeline_done, {"local_path": str(repo), "port": 8783, "mode": "deep_ai"})

    assert data["status"] == "failed" and data["error"] == f"{REFUSAL} (../../evil/App.csproj)"
    assert popen_calls == [] and fake_runner.started == []
