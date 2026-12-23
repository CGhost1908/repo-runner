"""Fix #249: workspace alt paketinin zorunlu okudugu env dosyasi (sablon varsa) olusturulur (plotwist)."""
import json
from pathlib import Path

from backend.api.routes import _sync_env_vars_to_files
from backend.services.env_manager import provision_workspace_env_files


def _root(tmp: Path, workspaces=("apps/*",)) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "package.json").write_text(json.dumps({"name": "r", "workspaces": list(workspaces),
                                                  "scripts": {"dev": "turbo dev"}}), encoding="utf-8")
    return tmp


def _sub(root: Path, name: str, scripts: dict) -> Path:
    d = root / "apps" / name
    d.mkdir(parents=True)
    (d / "package.json").write_text(json.dumps({"name": name, "scripts": scripts}), encoding="utf-8")
    return d


def test_root_template_copied_to_sub_package(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "backend", {"dev": "tsx watch --env-file=.env src/main.ts"})
    (root / ".env.example").write_text("DATABASE_URL=postgres://localhost/dev\nSECRET=\n", encoding="utf-8")
    logs = []
    out = provision_workspace_env_files(root, logs.append)
    assert out == [sub / ".env"]
    assert (sub / ".env").read_text() == "DATABASE_URL=postgres://localhost/dev\nSECRET=\n"  # kopya, uydurma yok
    assert any("workspace env file" in m and ".env.example" in m for m in logs)


def test_package_template_preferred_over_root(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "api", {"start": "node --env-file=.env x.js"})
    (root / ".env.example").write_text("ROOT=1", encoding="utf-8")
    (sub / ".env.sample").write_text("PKG=1", encoding="utf-8")
    provision_workspace_env_files(root)
    assert (sub / ".env").read_text() == "PKG=1"


def test_no_template_creates_nothing(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "backend", {"dev": "tsx --env-file=.env a.ts"})
    assert provision_workspace_env_files(root) == []
    assert not (sub / ".env").exists()


def test_existing_file_preserved(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "backend", {"dev": "tsx --env-file=.env a.ts"})
    (sub / ".env").write_text("KEEP=1", encoding="utf-8")
    (root / ".env.example").write_text("X=2", encoding="utf-8")
    assert provision_workspace_env_files(root) == []
    assert (sub / ".env").read_text() == "KEEP=1"


def test_script_without_env_file_untouched(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "web", {"dev": "vite"})
    (root / ".env.example").write_text("X=2", encoding="utf-8")
    assert provision_workspace_env_files(root) == []
    assert not (sub / ".env").exists()


def test_if_exists_variant_ignored(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "backend", {"dev": "node --env-file-if-exists=.env a.js"})
    (root / ".env.example").write_text("X=2", encoding="utf-8")
    assert provision_workspace_env_files(root) == []
    assert not (sub / ".env").exists()


def test_root_template_only_used_for_dot_env(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "backend", {"dev": "dotenv -e .env.local -- tsx a.ts"})
    (root / ".env.example").write_text("X=2", encoding="utf-8")
    assert provision_workspace_env_files(root) == []


def test_dotenv_cli_in_sub_package(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "api", {"dev": "dotenv -e .env -- nest start"})
    (root / ".env.template").write_text("A=1", encoding="utf-8")
    provision_workspace_env_files(root)
    assert (sub / ".env").read_text() == "A=1"


def test_unsafe_path_skipped(tmp_path):
    root = _root(tmp_path)
    _sub(root, "backend", {"dev": "tsx --env-file=../../outside.env a.ts"})
    (root / ".env.example").write_text("X=2", encoding="utf-8")
    assert provision_workspace_env_files(root) == []
    assert not (tmp_path.parent / "outside.env").exists()


def test_repo_without_workspaces_unchanged(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"dev": "vite"}}), encoding="utf-8")
    assert provision_workspace_env_files(tmp_path) == []
    assert provision_workspace_env_files(tmp_path / "nonexistent") == []


def test_sync_creates_sub_env_and_keeps_root_behaviour(tmp_path):
    root = _root(tmp_path)
    sub = _sub(root, "backend", {"dev": "tsx --env-file=.env src/main.ts"})
    (root / ".env.example").write_text("A=1\n", encoding="utf-8")
    logs = []
    _sync_env_vars_to_files([root], {}, logs.append, root)
    assert (root / ".env").read_text() == "A=1\n"
    assert (sub / ".env").read_text() == "A=1\n"
