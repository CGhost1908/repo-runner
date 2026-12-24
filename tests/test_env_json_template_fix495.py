"""Fix #495: `.env.sample.json` listesindeki zorunlu ve degeri yazili degiskenlerden `.env`."""
import json

from backend.services import env_json_template, env_manager

# safe-global/safe-client-gateway .env.sample.json kesiti
ITEMS = [
    {"name": "ALLOW_CORS", "defaultValue": False, "required": False},
    {"name": "AUTH_TOKEN", "defaultValue": "dummy-auth-token", "required": True},
    {"name": "AUTH0_CLIENT_SECRET", "defaultValue": None, "required": True},
    {"name": "POSTGRES_SSL_ENABLED", "defaultValue": True, "required": True},
    {"name": "RELAY_RULES", "defaultValue": '[{"balanceMin":"0", "limit":0}]', "required": True},
    {"name": "BAD NAME", "defaultValue": "x", "required": True},
]


def _repo(tmp_path, data):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"start": "yarn build && node --env-file=.env dist/src/main"}}), encoding="utf-8")
    (tmp_path / ".env.sample.json").write_text(json.dumps(data), encoding="utf-8")
    return tmp_path


def test_required_defaults_are_written_and_null_is_not_invented(tmp_path):
    logs = []
    env_manager.provision_required_env_files(_repo(tmp_path, ITEMS), logs.append)
    assert (tmp_path / ".env").read_text(encoding="utf-8").splitlines() == [
        "AUTH_TOKEN=dummy-auth-token", "POSTGRES_SSL_ENABLED=true", "RELAY_RULES='[{\"balanceMin\":\"0\", \"limit\":0}]'"]
    assert ".env.sample.json" in logs[0] and "dummy" not in logs[0]


def test_other_json_shape_stays_an_empty_file(tmp_path):
    env_manager.provision_required_env_files(_repo(tmp_path, {"AUTH_TOKEN": "x"}))
    assert (tmp_path / ".env").read_text(encoding="utf-8") == ""


def test_plain_template_still_wins(tmp_path):
    repo = _repo(tmp_path, ITEMS)
    (repo / ".env.sample").write_text("A=1\n", encoding="utf-8")
    env_manager.provision_required_env_files(repo)
    assert (repo / ".env").read_text(encoding="utf-8") == "A=1\n"


def test_multiline_value_is_skipped(tmp_path):
    path = tmp_path / "x.json"
    path.write_text(json.dumps([{"name": "K", "defaultValue": "a\nB=2", "required": True}]), encoding="utf-8")
    assert env_json_template.render(path) == ""
