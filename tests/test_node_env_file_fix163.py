"""Fix #163: zorunlu okunan ama olmayan env dosyasi baslatmadan once olusturulur."""
import json
from pathlib import Path

from backend.api.routes import _sync_env_vars_to_files
from backend.services.env_manager import _required_env_files, provision_required_env_files


def _pkg(d: Path, scripts: dict) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(json.dumps({"scripts": scripts}), encoding="utf-8")
    return d


def test_missing_file_created_empty(tmp_path):
    _pkg(tmp_path, {"start": "node --env-file=.env dist/main"})
    logs = []
    out = provision_required_env_files(tmp_path, logs.append, tmp_path)
    assert out == [tmp_path / ".env"] and (tmp_path / ".env").read_text() == ""
    assert any("Created required env file '.env'" in m and "empty" in m for m in logs)


def test_template_types_copied(tmp_path):
    for i, tpl in enumerate((".env.example", ".env.sample", ".env.template")):
        d = _pkg(tmp_path / f"p{i}", {"dev": "tsx watch --env-file .env src/a.ts"})
        (d / tpl).write_text("A=1\nSECRET_KEY=\n", encoding="utf-8")
        logs = []
        provision_required_env_files(d, logs.append, tmp_path)
        assert (d / ".env").read_text() == "A=1\nSECRET_KEY=\n"  # gizli alan doldurulmaz
        assert any(tpl in m for m in logs)


def test_existing_file_preserved(tmp_path):
    _pkg(tmp_path, {"start": "node --env-file=.env x.js"})
    (tmp_path / ".env").write_text("KEEP=1", encoding="utf-8")
    (tmp_path / ".env.example").write_text("OTHER=2", encoding="utf-8")
    assert provision_required_env_files(tmp_path, None, tmp_path) == []
    assert (tmp_path / ".env").read_text() == "KEEP=1"


def test_if_exists_variant_ignored(tmp_path):
    _pkg(tmp_path, {"start": "node --env-file-if-exists=.env x.js"})
    assert _required_env_files(tmp_path) == []
    assert provision_required_env_files(tmp_path, None, tmp_path) == []
    assert not (tmp_path / ".env").exists()


def test_dotenv_and_env_cmd_and_chain(tmp_path):
    _pkg(tmp_path, {
        "build": "dotenv -e .env.build -- tsup",
        "start": "yarn build && env-cmd -f cfg/.env.run node dist/main",
    })
    assert set(_required_env_files(tmp_path)) == {".env.build", "cfg/.env.run"}
    (tmp_path / "cfg").mkdir()
    provision_required_env_files(tmp_path, None, tmp_path)
    assert (tmp_path / ".env.build").exists() and (tmp_path / "cfg" / ".env.run").exists()


def test_npm_run_redirect(tmp_path):
    _pkg(tmp_path, {"dev": "npm run serve", "serve": "node --env-file=.env.dev app.js"})
    assert _required_env_files(tmp_path) == [".env.dev"]


def test_unsafe_paths_rejected(tmp_path):
    repo = tmp_path / "repo"
    _pkg(repo, {"a": "x", "start": "node --env-file=../outside.env a.js && node --env-file=/etc/x.env b.js "
                                   "&& node --env-file='$HOME/.env' c.js"})
    logs = []
    assert provision_required_env_files(repo, logs.append, repo) == []
    assert not (tmp_path / "outside.env").exists()
    assert any("unsafe" in m for m in logs)


def test_symlinked_parent_outside_repo_rejected(tmp_path):
    repo = tmp_path / "repo"
    outside = tmp_path / "out"
    outside.mkdir()
    _pkg(repo, {"start": "node --env-file=link/.env a.js"})
    try:
        (repo / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        return  # symlink izni yok
    assert provision_required_env_files(repo, None, repo) == []
    assert not (outside / ".env").exists()


def test_sync_flow_creates_and_logs(tmp_path):
    _pkg(tmp_path, {"start": "node --env-file=.env.local main.js"})
    logs = []
    _sync_env_vars_to_files([tmp_path], {}, log_cb=logs.append, repo_root=tmp_path)
    assert (tmp_path / ".env.local").exists()
    assert any("Synchronizing" in m for m in logs) and any("Created required env file" in m for m in logs)
