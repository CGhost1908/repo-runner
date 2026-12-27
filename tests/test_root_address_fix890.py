"""Fix #890/#891/#892: kok adresi 404 donen "basarilar" (redirectioneaza, minimal-categorized, AngularWebpackVisualStudio)."""
import json

import httpx
import pytest

from backend.services import node_pm, own_address, polyglot, spa_in_project
from tools.trials import loop


def test_own_domain_follows_the_run_port(tmp_path):
    (tmp_path / ".env.example").write_text(
        "APEX_DOMAIN=localhost:8080\nAWS_COGNITO_DOMAIN=\nMAIL_DOMAIN=example.org\nDATABASE_HOST=localhost:5432\n", encoding="utf-8")
    assert own_address.moved_domains([tmp_path], 8308) == {"APEX_DOMAIN": "localhost:8308"}
    assert own_address.moved_domains([tmp_path], 8080) == {} == own_address.moved_domains([tmp_path], None)
    assert own_address.moved_domains([tmp_path], 8308, ["APEX_DOMAIN"]) == {}


def test_dotenv_wins_over_the_template(tmp_path):
    (tmp_path / ".env.example").write_text("APEX_DOMAIN=localhost:8080\n", encoding="utf-8")
    (tmp_path / ".env").write_text("APEX_DOMAIN=my.site.org\n", encoding="utf-8")
    assert own_address.moved_domains([tmp_path], 8308) == {}


@pytest.mark.parametrize("line, flag", [('baseurl: "/minimal-categorized" # x', True), ("baseurl: blog", True),
                                        ('baseurl: ""', False), ('baseurl: "" # e.g. /blog', False), ("baseurl: /", False), ("title: x", False)])
def test_jekyll_is_served_at_the_root(tmp_path, line, flag):
    (tmp_path / "Gemfile").write_text('gem "jekyll", "~> 4.3"\n', encoding="utf-8")
    (tmp_path / "_config.yml").write_text(f"url: x\n{line}\n", encoding="utf-8")
    assert polyglot._jekyll_root_flag(tmp_path) == (" --baseurl=" if flag else "")


def test_ui_build_uses_a_node_that_node_sass_supports(tmp_path, monkeypatch):
    app = tmp_path / "src" / "App"
    (app / "wwwroot").mkdir(parents=True)
    (app / "App.csproj").write_text("<Project/>", encoding="utf-8")
    (app / "package.json").write_text(json.dumps({"scripts": {"build": "webpack"}, "devDependencies": {"node-sass": "^5.0.0"}}), encoding="utf-8")
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    monkeypatch.setattr(node_pm, "required_node_major", lambda *_: 16)
    assert "node:15 sh" in spa_in_project.plan(tmp_path, "dotnet run --project src/App/App.csproj", None).commands[0]


def test_measured_root_uses_the_address_shown_to_the_user(monkeypatch):
    monkeypatch.setattr(loop.httpx, "get", lambda url, **_: httpx.Response(200 if "localhost" in url else 404))
    assert loop.root_statuses({"port": 8308}, 8308) == {"8308": 200}
    monkeypatch.setattr(loop.httpx, "get", lambda url, **_: httpx.Response(404))
    assert loop.root_statuses({"port": 8308}, 8308) == {"8308": 404}


def test_placeholder_own_url_becomes_the_run_address(tmp_path):
    """Fix #900 (reviactyl/panel): `/` kullaniciyi http://panel.example.com/auth/login adresine yolluyordu."""
    (tmp_path / ".env.example").write_text(
        "APP_URL=http://panel.example.com\nOAUTH_ISSUER=https://auth.example.com\nSITE_URL=https://real-site.dev\n", encoding="utf-8")
    assert own_address.moved_domains([tmp_path], 8308) == {"APP_URL": "http://localhost:8308"}
    assert own_address.moved_domains([tmp_path], 8308, ["APP_URL"]) == {}
