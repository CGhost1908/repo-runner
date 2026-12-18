"""Fix #164: `workspace:` bagimliliklari alt pakette cozulemez; kurulum workspace kokunde yapilir (sahte surec)."""
import json
from pathlib import Path

from backend.services.detector_node import workspace_protocol_install_root
from backend.services.env_manager import EnvManager


def _w(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _repo(tmp_path, root_pkg=None, ws_yaml=True, sub_deps=None, git=True):
    repo = tmp_path / "repo"
    if git:
        (repo / ".git").mkdir(parents=True)
    _w(repo / "package.json", root_pkg or {"packageManager": "pnpm@9.3.0"})
    if ws_yaml:
        _w(repo / "pnpm-workspace.yaml", "packages:\n  - 'apps/*'\n")
    sub = repo / "apps" / "web"
    _w(sub / "package.json", {"dependencies": sub_deps or {"@x/core": "workspace:*"}})
    return repo, sub


def _run(monkeypatch, repo_dir, cmd):
    calls = []
    em = EnvManager()
    monkeypatch.setattr(em, "_run_pip_cmd", lambda c, cwd, cb, run_id="": calls.append((c, Path(cwd))) or 0)
    monkeypatch.setattr("backend.services.env_manager.resolve_node_cmd", lambda t: list(t))
    logs = []
    assert em.install_dependencies(repo_dir, cmd, logs.append)
    return calls, logs


def test_subpackage_installs_at_root_with_pnpm(tmp_path, monkeypatch):
    repo, sub = _repo(tmp_path)
    calls, logs = _run(monkeypatch, sub, "npm install")
    assert calls == [(["pnpm", "install"], repo)]
    assert any("[WORKSPACE]" in m for m in logs)


def test_yarn_chosen_from_yarn_lock(tmp_path, monkeypatch):
    repo, sub = _repo(tmp_path, root_pkg={"workspaces": ["apps/*"]}, ws_yaml=False)
    _w(repo / "yarn.lock", "")
    calls, _ = _run(monkeypatch, sub, "npm install")
    assert calls == [(["yarn", "install"], repo)]


def test_npm_only_root_unchanged(tmp_path, monkeypatch):
    repo, sub = _repo(tmp_path, root_pkg={"workspaces": ["apps/*"]}, ws_yaml=False)
    _w(repo / "package-lock.json", "{}")
    calls, _ = _run(monkeypatch, sub, "npm install")
    assert calls == [(["npm", "install"], sub)]


def test_root_install_unchanged(tmp_path, monkeypatch):
    repo, _ = _repo(tmp_path)
    _w(repo / "package.json", {"packageManager": "pnpm@9.3.0", "dependencies": {"a": "workspace:*"}})
    calls, _ = _run(monkeypatch, repo, "pnpm install")
    assert calls == [(["pnpm", "install"], repo)]


def test_no_workspace_protocol_unchanged(tmp_path, monkeypatch):
    repo, sub = _repo(tmp_path, sub_deps={"react": "^18"})
    calls, _ = _run(monkeypatch, sub, "npm install")
    assert calls == [(["npm", "install"], sub)]


def test_other_install_command_unchanged(tmp_path, monkeypatch):
    repo, sub = _repo(tmp_path)
    calls, _ = _run(monkeypatch, sub, "npm install --legacy-peer-deps")
    assert calls == [(["npm", "install", "--legacy-peer-deps"], sub)]


def test_search_never_leaves_repo(tmp_path):
    outer = tmp_path / "outer"
    _w(outer / "pnpm-workspace.yaml", "packages: ['*']")
    _w(outer / "pnpm-lock.yaml", "")
    repo = outer / "repo"
    (repo / ".git").mkdir(parents=True)
    sub = repo / "pkg"
    _w(sub / "package.json", {"dependencies": {"a": "workspace:*"}})
    assert workspace_protocol_install_root(sub) is None


def test_no_git_boundary_means_no_search(tmp_path):
    repo, sub = _repo(tmp_path, git=False)
    assert workspace_protocol_install_root(sub) is None
