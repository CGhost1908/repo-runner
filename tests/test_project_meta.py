import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.services.project_meta import META_FILENAME, ProjectMetaManager

def test_parse_repo_info_github_url():
    name, owner, url = ProjectMetaManager.parse_repo_info("https://github.com/CGhost1908/iso-cartoon-talker")
    assert name == "iso-cartoon-talker"
    assert owner == "CGhost1908"

def test_parse_repo_info_with_git_suffix():
    name, owner, url = ProjectMetaManager.parse_repo_info("https://github.com/symNistaken/steam-agentai.git")
    assert name == "steam-agentai"
    assert owner == "symNistaken"

def test_parse_repo_info_local_folder_strips_hash():
    name, owner, url = ProjectMetaManager.parse_repo_info("C:/Users/Eren/.repo-runner/workspaces/62481d6f_iso-cartoon-talker")
    assert name == "iso-cartoon-talker"
    assert owner == "Local"

def test_record_and_find_cached_recipe(tmp_path):
    repo_dir = tmp_path / "my-test-repo"
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text("print('hello')", encoding="utf-8")

    # Record run result
    ProjectMetaManager.record_run_result(
        repo_dir=repo_dir,
        status="SUCCESS",
        recipe={
            "framework": "flask",
            "install_command": "pip install -r requirements.txt",
            "run_command": "flask run --port 8000",
            "port": 8000,
            "entrypoint": "app.py",
            "is_standard": True
        },
        repo_url="https://github.com/testowner/my-test-repo"
    )

    # Verify cached recipe is discovered
    cached = ProjectMetaManager.find_cached_recipe("https://github.com/testowner/my-test-repo", tmp_path)
    assert cached is not None
    target_dir, recipe, meta = cached
    assert target_dir == repo_dir
    assert recipe["framework"] == "flask"
    assert recipe["run_command"] == "flask run --port 8000"
    assert meta["repo_owner"] == "testowner"
    assert meta["last_run_status"] == "SUCCESS"

def test_api_detect_uses_cached_recipe(tmp_path, monkeypatch):
    import backend.api.routes as routes
    monkeypatch.setattr(routes.settings, "workspace_dir", tmp_path)
    monkeypatch.setattr(routes.repo_manager.settings, "workspace_dir", tmp_path)

    repo_dir = tmp_path / "cached-app"
    repo_dir.mkdir()
    (repo_dir / "main.py").write_text("print('live')", encoding="utf-8")

    ProjectMetaManager.record_run_result(
        repo_dir=repo_dir,
        status="SUCCESS",
        recipe={
            "framework": "fastapi",
            "install_command": "pip install -r requirements.txt",
            "run_command": "python -m uvicorn main:app --port 8000",
            "port": 8000,
            "entrypoint": "main.py",
            "is_standard": True
        },
        repo_url="https://github.com/fastowner/cached-app"
    )

    client = TestClient(app)
    res = client.post("/api/detect", json={"repo_url": "https://github.com/fastowner/cached-app", "port": 8000})
    assert res.status_code == 200
    data = res.json()
    assert data["cached"] is True
    assert data["last_run_status"] == "SUCCESS"
    assert data["framework"] == "fastapi"
    assert data["repo_owner"] == "fastowner"
    assert data["run_command"] == "python -m uvicorn main:app --port 8000"


# ---------------------------------------------------------------------------
# parse_repo_info
# ---------------------------------------------------------------------------


def test_parse_repo_info_trailing_slash():
    name, owner, url = ProjectMetaManager.parse_repo_info("https://github.com/octocat/hello-world/")
    assert name == "hello-world"
    assert owner == "octocat"
    assert url == "https://github.com/octocat/hello-world/"


def test_parse_repo_info_ssh_git_url():
    name, owner, url = ProjectMetaManager.parse_repo_info("git@github.com:owner/repo.git")
    assert name == "repo"
    assert owner == "owner"
    assert url == "git@github.com:owner/repo.git"


def test_parse_repo_info_reads_remote_from_git_config(tmp_path):
    repo_dir = tmp_path / "local-clone"
    git_dir = repo_dir / ".git"
    git_dir.mkdir(parents=True)
    (git_dir / "config").write_text(
        '[core]\n\trepositoryformatversion = 0\n[remote "origin"]\n\turl = https://github.com/acme/widget.git\n',
        encoding="utf-8",
    )

    name, owner, url = ProjectMetaManager.parse_repo_info("", local_dir=repo_dir)
    assert name == "widget"
    assert owner == "acme"
    assert url == "https://github.com/acme/widget.git"


def test_parse_repo_info_local_folder_and_8hex_prefix():
    name_hex, owner_hex, _ = ProjectMetaManager.parse_repo_info("62481d6f_my-app")
    assert name_hex == "my-app"
    assert owner_hex == "Local"

    name_plain, owner_plain, _ = ProjectMetaManager.parse_repo_info("my-app")
    assert name_plain == "my-app"
    assert owner_plain == "Local"


def test_parse_repo_info_empty_input_fallback(tmp_path):
    name_none, owner_none, url_none = ProjectMetaManager.parse_repo_info("", local_dir=None)
    assert name_none == "project"
    assert owner_none == "Local"
    assert url_none == ""

    local_dir = tmp_path / "fallback-dir"
    local_dir.mkdir()
    name_dir, owner_dir, url_dir = ProjectMetaManager.parse_repo_info("", local_dir=local_dir)
    assert name_dir == "fallback-dir"
    assert owner_dir == "Local"
    assert url_dir == ""


# ---------------------------------------------------------------------------
# get_meta
# ---------------------------------------------------------------------------


def test_get_meta_does_not_write_into_empty_dir(tmp_path):
    empty_dir = tmp_path / "in-flight-clone"
    empty_dir.mkdir()

    meta = ProjectMetaManager.get_meta(empty_dir)
    assert meta["repo_name"] == "in-flight-clone"
    assert meta["repo_owner"] == "Local"
    assert meta["last_run_status"] == "NEVER_RUN"
    assert meta["saved_recipe"] is None
    assert not (empty_dir / META_FILENAME).exists()


def test_get_meta_synthesizes_and_persists_for_non_empty_dir(tmp_path):
    repo_dir = tmp_path / "populated-repo"
    git_dir = repo_dir / ".git"
    git_dir.mkdir(parents=True)
    (git_dir / "config").write_text(
        '[remote "origin"]\n\turl = https://github.com/org/populated-repo.git\n',
        encoding="utf-8",
    )

    meta = ProjectMetaManager.get_meta(repo_dir)
    assert meta["repo_name"] == "populated-repo"
    assert meta["repo_owner"] == "org"
    assert meta["last_run_status"] == "NEVER_RUN"
    assert (repo_dir / META_FILENAME).exists()

    persisted = json.loads((repo_dir / META_FILENAME).read_text(encoding="utf-8"))
    assert persisted["repo_owner"] == "org"


def test_get_meta_recovers_from_corrupt_json(tmp_path):
    repo_dir = tmp_path / "corrupt-meta-repo"
    repo_dir.mkdir()
    (repo_dir / "main.py").write_text("print(1)", encoding="utf-8")
    (repo_dir / META_FILENAME).write_text("{not valid json!!!", encoding="utf-8")

    meta = ProjectMetaManager.get_meta(repo_dir)
    assert meta["repo_name"] == "corrupt-meta-repo"
    assert meta["repo_owner"] == "Local"
    repaired = json.loads((repo_dir / META_FILENAME).read_text(encoding="utf-8"))
    assert repaired["repo_name"] == "corrupt-meta-repo"


def test_get_meta_marks_success_when_venv_exists(tmp_path):
    repo_dir = tmp_path / "venv-repo"
    (repo_dir / ".venv").mkdir(parents=True)

    meta = ProjectMetaManager.get_meta(repo_dir)
    assert meta["last_run_status"] == "SUCCESS"
    assert meta["last_run_at"] > 0


# ---------------------------------------------------------------------------
# save_meta
# ---------------------------------------------------------------------------


def test_save_meta_atomic_no_tmp_leftover_and_preserves_utf8(tmp_path):
    repo_dir = tmp_path / "utf8-repo"
    repo_dir.mkdir()
    payload = {
        "repo_name": "örnek-proje-şğüöçıİ",
        "repo_owner": "geliştirici",
        "saved_recipe": {
            "framework": "fastapi",
            "entrypoint": "çalıştır.py",
        },
    }

    ProjectMetaManager.save_meta(repo_dir, payload)

    meta_file = repo_dir / META_FILENAME
    tmp_file = repo_dir / f"{META_FILENAME}.tmp"
    assert meta_file.exists()
    assert not tmp_file.exists()

    raw = meta_file.read_text(encoding="utf-8")
    assert "örnek-proje-şğüöçıİ" in raw
    assert "çalıştır.py" in raw
    loaded = json.loads(raw)
    assert loaded == payload


# ---------------------------------------------------------------------------
# record_run_result
# ---------------------------------------------------------------------------


def test_record_run_result_success_saves_recipe_and_updates_owner_and_framework(tmp_path):
    repo_dir = tmp_path / "app-dir"
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text("pass", encoding="utf-8")

    meta = ProjectMetaManager.record_run_result(
        repo_dir=repo_dir,
        status="SUCCESS",
        recipe={
            "framework": "django",
            "install_command": "pip install -r requirements.txt",
            "run_command": "python manage.py runserver 0.0.0.0:8000",
            "port": 8000,
            "entrypoint": "manage.py",
            "is_standard": True,
        },
        repo_url="https://github.com/myorg/custom-app.git",
    )

    assert meta["last_run_status"] == "SUCCESS"
    assert meta["framework"] == "django"
    assert meta["repo_owner"] == "myorg"
    assert meta["repo_name"] == "custom-app"
    assert meta["saved_recipe"]["framework"] == "django"
    assert meta["saved_recipe"]["entrypoint"] == "manage.py"


@pytest.mark.parametrize("status", ["FAILED", "STOPPED"])
def test_record_run_result_failed_or_stopped_preserves_previous_saved_recipe(tmp_path, status):
    repo_dir = tmp_path / "sticky-recipe"
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text("pass", encoding="utf-8")

    ProjectMetaManager.record_run_result(
        repo_dir=repo_dir,
        status="SUCCESS",
        recipe={
            "framework": "flask",
            "install_command": "pip install -r requirements.txt",
            "run_command": "flask run --port 8000",
            "port": 8000,
        },
        repo_url="https://github.com/owner/sticky-recipe",
    )

    updated = ProjectMetaManager.record_run_result(repo_dir=repo_dir, status=status)
    assert updated["last_run_status"] == status
    assert updated["saved_recipe"] is not None
    assert updated["saved_recipe"]["framework"] == "flask"
    assert updated["saved_recipe"]["run_command"] == "flask run --port 8000"


# ---------------------------------------------------------------------------
# find_cached_recipe
# ---------------------------------------------------------------------------


def _seed_cached_repo(
    base_dir: Path,
    folder_name: str,
    *,
    repo_url: str,
    framework: str = "fastapi",
    status: str = "SUCCESS",
    last_run_at: float = 1000.0,
) -> Path:
    repo_dir = base_dir / folder_name
    repo_dir.mkdir(parents=True, exist_ok=True)
    (repo_dir / "app.py").write_text("pass", encoding="utf-8")
    meta = ProjectMetaManager.record_run_result(
        repo_dir=repo_dir,
        status=status,
        recipe={
            "framework": framework,
            "install_command": "pip install -r requirements.txt",
            "run_command": "uvicorn app:app --port 8000",
            "port": 8000,
        }
        if status == "SUCCESS"
        else None,
        repo_url=repo_url,
    )
    meta["last_run_at"] = last_run_at
    ProjectMetaManager.save_meta(repo_dir, meta)
    return repo_dir


def test_find_cached_recipe_direct_local_path(tmp_path):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    external_repo = _seed_cached_repo(
        tmp_path,
        "external-local",
        repo_url="",
        framework="flask",
        status="SUCCESS",
    )

    cached = ProjectMetaManager.find_cached_recipe(str(external_repo), workspace)
    assert cached is not None
    target_dir, recipe, _ = cached
    assert target_dir == external_repo
    assert recipe["framework"] == "flask"


def test_find_cached_recipe_skips_det_temp_dirs(tmp_path):
    _seed_cached_repo(
        tmp_path,
        "det_123456",
        repo_url="https://github.com/alice/my-app",
        framework="fastapi",
        status="SUCCESS",
    )

    assert ProjectMetaManager.find_cached_recipe("https://github.com/alice/my-app", tmp_path) is None


@pytest.mark.parametrize(
    ("framework", "status"),
    [
        ("generic_http", "SUCCESS"),
        ("unknown", "SUCCESS"),
        ("fastapi", "FAILED"),
    ],
)
def test_find_cached_recipe_ignores_generic_unknown_and_failed(tmp_path, framework, status):
    repo_dir = tmp_path / "ignored-app"
    repo_dir.mkdir()
    (repo_dir / "app.py").write_text("pass", encoding="utf-8")
    ProjectMetaManager.save_meta(
        repo_dir,
        {
            "repo_name": "ignored-app",
            "repo_owner": "alice",
            "repo_url": "https://github.com/alice/ignored-app",
            "last_run_at": 100.0,
            "last_run_status": status,
            "saved_recipe": {
                "framework": framework,
                "install_command": "echo install",
                "run_command": "echo run",
                "port": 8000,
            },
        },
    )

    assert ProjectMetaManager.find_cached_recipe("https://github.com/alice/ignored-app", tmp_path) is None


def test_find_cached_recipe_picks_most_recent_last_run_at(tmp_path):
    older = _seed_cached_repo(
        tmp_path,
        "older_demo",
        repo_url="https://github.com/alice/demo",
        framework="flask",
        last_run_at=100.0,
    )
    newer = _seed_cached_repo(
        tmp_path,
        "newer_demo",
        repo_url="https://github.com/alice/demo",
        framework="fastapi",
        last_run_at=500.0,
    )

    cached = ProjectMetaManager.find_cached_recipe("https://github.com/alice/demo", tmp_path)
    assert cached is not None
    target_dir, recipe, _ = cached
    assert target_dir == newer
    assert target_dir != older
    assert recipe["framework"] == "fastapi"


def test_find_cached_recipe_does_not_collide_different_owners(tmp_path):
    _seed_cached_repo(
        tmp_path,
        "demo",
        repo_url="https://github.com/alice/demo",
        framework="fastapi",
        last_run_at=200.0,
    )

    assert ProjectMetaManager.find_cached_recipe("https://github.com/bob/demo", tmp_path) is None


def test_find_cached_recipe_does_not_collide_url_prefix(tmp_path):
    _seed_cached_repo(
        tmp_path,
        "bar-v2",
        repo_url="https://github.com/foo/bar-v2",
        framework="fastapi",
        last_run_at=200.0,
    )

    assert ProjectMetaManager.find_cached_recipe("https://github.com/foo/bar", tmp_path) is None


def test_find_cached_recipe_normalizes_git_suffix_and_trailing_slash(tmp_path):
    repo_dir = _seed_cached_repo(
        tmp_path,
        "demo",
        repo_url="https://github.com/alice/demo.git/",
        framework="flask",
        last_run_at=200.0,
    )

    cached = ProjectMetaManager.find_cached_recipe("https://github.com/alice/demo", tmp_path)
    assert cached is not None
    assert cached[0] == repo_dir

    cached_slash = ProjectMetaManager.find_cached_recipe("https://github.com/alice/demo/", tmp_path)
    assert cached_slash is not None
    assert cached_slash[0] == repo_dir


def test_find_cached_recipe_matches_ssh_and_https_urls(tmp_path):
    repo_dir = _seed_cached_repo(
        tmp_path,
        "demo",
        repo_url="git@github.com:alice/demo.git",
        framework="fastapi",
        last_run_at=200.0,
    )

    cached = ProjectMetaManager.find_cached_recipe("https://github.com/alice/demo", tmp_path)
    assert cached is not None
    assert cached[0] == repo_dir


def test_find_cached_recipe_https_cached_matches_ssh_query(tmp_path):
    repo_dir = _seed_cached_repo(
        tmp_path,
        "demo",
        repo_url="https://github.com/alice/demo",
        framework="fastapi",
        last_run_at=200.0,
    )

    cached = ProjectMetaManager.find_cached_recipe("git@github.com:alice/demo.git", tmp_path)
    assert cached is not None
    assert cached[0] == repo_dir


def test_find_cached_recipe_does_not_collide_url_prefix_reverse(tmp_path):
    _seed_cached_repo(
        tmp_path,
        "bar",
        repo_url="https://github.com/foo/bar",
        framework="fastapi",
        last_run_at=200.0,
    )

    assert ProjectMetaManager.find_cached_recipe("https://github.com/foo/bar-v2", tmp_path) is None


def test_find_cached_recipe_selects_matching_owner_when_both_cached(tmp_path):
    _seed_cached_repo(
        tmp_path,
        "alice_demo",
        repo_url="https://github.com/alice/demo",
        framework="flask",
        last_run_at=999.0,
    )
    bob_dir = _seed_cached_repo(
        tmp_path,
        "bob_demo",
        repo_url="https://github.com/bob/demo",
        framework="fastapi",
        last_run_at=100.0,
    )

    cached = ProjectMetaManager.find_cached_recipe("https://github.com/bob/demo", tmp_path)
    assert cached is not None
    assert cached[0] == bob_dir
    assert cached[1]["framework"] == "fastapi"


def test_find_cached_recipe_matches_plain_repo_name_without_owner(tmp_path):
    repo_dir = _seed_cached_repo(
        tmp_path,
        "demo",
        repo_url="https://github.com/alice/demo",
        framework="django",
        last_run_at=200.0,
    )

    cached = ProjectMetaManager.find_cached_recipe("demo", tmp_path)
    assert cached is not None
    assert cached[0] == repo_dir
    assert cached[1]["framework"] == "django"


def test_find_cached_recipe_case_insensitive_owner_and_repo(tmp_path):
    repo_dir = _seed_cached_repo(
        tmp_path,
        "demo",
        repo_url="https://github.com/alice/demo",
        framework="fastapi",
        last_run_at=200.0,
    )

    cached = ProjectMetaManager.find_cached_recipe("https://github.com/Alice/Demo", tmp_path)
    assert cached is not None
    assert cached[0] == repo_dir


def test_find_cached_recipe_hashed_folder_respects_owner(tmp_path):
    _seed_cached_repo(
        tmp_path,
        "62481d6f_demo",
        repo_url="https://github.com/alice/demo",
        framework="fastapi",
        last_run_at=200.0,
    )

    assert ProjectMetaManager.find_cached_recipe("https://github.com/bob/demo", tmp_path) is None
