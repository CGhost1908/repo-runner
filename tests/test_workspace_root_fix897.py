"""Fix #897: yeni klonlar noktasiz koke yazilir (Express 5 / send gizli yolu 404 yapar); eski kok tasinmaz, yalniz acilir.
Agsiz; ev klasoru tmp_path."""
import pytest
from fastapi import HTTPException

from backend.config import Settings, default_workspace, legacy_workspace


def send_hides(path) -> bool:
    """`send` paketinin containsDotFile kurali (dotfiles: 'ignore'): yolun HERHANGI bir parcasi noktayla basliyorsa gizli.
    Kaynak: send/index.js `containsDotFile(parts)`: `part.length > 1 && part[0] === '.'`. Karar dosya adina degil bilesenlere bakar;
    streambridge'in en kucuk ornegi (noktasiz 200, `.repo-runner` altinda 404) bu kuraldan cikar."""
    return any(len(part) > 1 and part[0] == "." for part in str(path).replace("\\", "/").split("/"))


def snapshot(root):
    return sorted((str(p.relative_to(root)), p.read_bytes() if p.is_file() else None) for p in root.rglob("*"))


def _legacy_with_project(home):
    app = legacy_workspace(home) / "app"
    (app / ".git").mkdir(parents=True)
    (app / ".git" / "HEAD").write_text("ref: refs/heads/main")
    (app / "index.js").write_text("x")
    return app


def test_send_decides_by_path_component(tmp_path):
    assert send_hides("/home/u/.repo-runner/workspaces/app/public/configure.html")
    assert not send_hides("/home/u/repo-runner-workspaces/app/public/configure.html")
    assert not send_hides("/home/u/a/./b/c/x.html")  # tek '.' gizli degil (send yolu once normallestirir)


def test_old_default_root_was_hidden_for_existing_users(tmp_path):
    """#896 sonrasi bile: dolu eski klasor varsayilan olunca yeni klon yolu gizli sayiliyordu (kanit: ESKI kural)."""
    _legacy_with_project(tmp_path)
    old_rule = legacy_workspace(tmp_path)
    assert send_hides(old_rule / "newclone" / "public" / "index.html")
    assert not send_hides(default_workspace(tmp_path) / "newclone" / "public" / "index.html")


def test_new_root_has_no_dot_even_when_legacy_is_full(tmp_path):
    _legacy_with_project(tmp_path)
    root = default_workspace(tmp_path)
    assert root == tmp_path / "repo-runner-workspaces"
    assert not any(part.startswith(".") for part in root.relative_to(tmp_path).parts)


def test_env_root_is_used(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("REPO_RUNNER_WORKSPACE_DIR", str(tmp_path / "elsewhere"))
    assert Settings().workspace_dir == tmp_path / "elsewhere"
    monkeypatch.delenv("REPO_RUNNER_WORKSPACE_DIR")
    s = Settings()
    assert s.workspace_dir == tmp_path / "repo-runner-workspaces"
    assert s.legacy_workspace_dir == tmp_path / ".repo-runner" / "workspaces"


def test_legacy_project_is_found_and_opened(tmp_path, monkeypatch):
    from backend.api import projects
    app = _legacy_with_project(tmp_path)
    s = Settings(workspace_dir=tmp_path / "repo-runner-workspaces", legacy_workspace_dir=legacy_workspace(tmp_path))
    (s.workspace_dir).mkdir()
    assert s.workspace_roots == [s.workspace_dir, s.legacy_workspace_dir]
    monkeypatch.setattr(projects, "settings", s)
    assert projects._project_dir("app") == app.resolve()
    with pytest.raises(HTTPException) as e:
        projects._project_dir("nope")
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        projects._project_dir("../x")
    assert e.value.status_code == 400


def test_custom_root_does_not_pull_in_legacy_root(tmp_path):
    _legacy_with_project(tmp_path)
    s = Settings(workspace_dir=tmp_path / "mine", legacy_workspace_dir=legacy_workspace(tmp_path))
    assert s.workspace_roots == [tmp_path / "mine"]


def test_new_clone_reuses_legacy_clone_without_moving_it(tmp_path):
    from backend.services.repo_manager import RepoManager
    app = _legacy_with_project(tmp_path)
    s = Settings(workspace_dir=tmp_path / "repo-runner-workspaces", legacy_workspace_dir=legacy_workspace(tmp_path))
    s.workspace_dir.mkdir()
    assert RepoManager(s)._clone_repo("https://github.com/someone/app") == app


def test_nothing_is_moved_or_deleted(tmp_path, monkeypatch):
    from backend.api import projects
    _legacy_with_project(tmp_path)
    (tmp_path / ".repo-runner" / "tools").mkdir()
    (tmp_path / ".repo-runner" / "tools" / "t.txt").write_text("keep")
    before = snapshot(tmp_path)
    s = Settings(workspace_dir=tmp_path / "repo-runner-workspaces", legacy_workspace_dir=legacy_workspace(tmp_path))
    s.workspace_dir.mkdir()
    monkeypatch.setattr(projects, "settings", s)
    default_workspace(tmp_path)
    projects._project_dir("app")
    assert [x for x in snapshot(tmp_path) if not x[0].startswith("repo-runner-workspaces")] == before
    assert not any(s.workspace_dir.iterdir())
