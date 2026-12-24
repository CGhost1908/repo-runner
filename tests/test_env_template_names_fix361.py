"""Fix #361: `template.env` / `example.env` / `sample.env` / `env.*` count as the sample for the real .env."""
import pytest

from backend.api.routes import _sync_env_vars_to_files
from backend.services.detector import StackDetector
from backend.services.env_manager import provision_required_env_files
from backend.services.env_template_names import ENV_TEMPLATE_FILES

BODY = 'DATABASE_URL="postgresql://postgres:pw@localhost/postgres"\nAPI_PORT=8080\n'


def test_dot_prefixed_names_keep_priority():
    assert ENV_TEMPLATE_FILES[:3] == (".env.example", ".env.sample", ".env.template")
    assert {"template.env", "example.env", "sample.env", "env.example", "env.sample", "env.template"} <= set(ENV_TEMPLATE_FILES)


@pytest.mark.parametrize("name", ["template.env", "example.env", "sample.env", "env.example", "env.sample", "env.template"])
def test_env_is_seeded_from_the_template(tmp_path, name):
    (tmp_path / name).write_text(BODY, encoding="utf-8")
    logs: list[str] = []
    _sync_env_vars_to_files([tmp_path], {}, log_cb=logs.append, repo_root=tmp_path)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == BODY
    assert any(name in line for line in logs)


def test_dot_env_example_still_wins_over_template_env(tmp_path):
    (tmp_path / ".env.example").write_text("A=1\n", encoding="utf-8")
    (tmp_path / "template.env").write_text("A=2\n", encoding="utf-8")
    _sync_env_vars_to_files([tmp_path], {}, repo_root=tmp_path)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "A=1\n"


def test_existing_env_is_never_overwritten(tmp_path):
    (tmp_path / ".env").write_text("KEEP=1\n", encoding="utf-8")
    (tmp_path / "template.env").write_text(BODY, encoding="utf-8")
    _sync_env_vars_to_files([tmp_path], {}, repo_root=tmp_path)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "KEEP=1\n"


def test_required_env_file_is_copied_from_template(tmp_path):
    import json
    (tmp_path / "package.json").write_text(json.dumps(
        {"name": "x", "scripts": {"dev": "node --env-file=.env index.js"}}), encoding="utf-8")
    (tmp_path / "template.env").write_text(BODY, encoding="utf-8")
    created = provision_required_env_files(tmp_path)
    assert [p.name for p in created] == [".env"]
    assert (tmp_path / ".env").read_text(encoding="utf-8") == BODY


def test_scan_reports_keys_from_template_env(tmp_path):
    (tmp_path / "package.json").write_text('{"name":"x","scripts":{"dev":"node index.js"}}', encoding="utf-8")
    (tmp_path / "template.env").write_text("MY_SETTING=\nDATABASE_URL=postgresql://u:p@localhost/db\n", encoding="utf-8")
    keys = StackDetector().analyze(tmp_path, port=8301).env_vars
    names = {k if isinstance(k, str) else k.get("key") for k in (keys.keys() if isinstance(keys, dict) else keys)}
    assert "DATABASE_URL" in names
