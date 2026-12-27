"""Fix #294: ENV.fetch('APP_HOST') (varsayilansiz, gizli olmayan host anahtari) icin yerel localhost varsayilani."""
from pathlib import Path

from backend.services import polyglot
from backend.services.local_host_env import local_host_env


def _rails(tmp_path: Path, app_rb: str, env_example: str = "") -> Path:
    (tmp_path / "config").mkdir(parents=True)
    (tmp_path / "config" / "application.rb").write_text(app_rb, encoding="utf-8")
    (tmp_path / "Gemfile").write_text("source 'https://rubygems.org'\ngem 'rails'\n", encoding="utf-8")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "rails").write_text("#!/usr/bin/env ruby\n", encoding="utf-8")
    if env_example:
        (tmp_path / ".env.example").write_text(env_example, encoding="utf-8")
    return tmp_path


def test_required_app_host_gets_localhost(tmp_path):
    repo = _rails(tmp_path, "domain: ENV.fetch('APP_HOST'),\n")
    assert local_host_env(repo) == ("APP_HOST=localhost",)


def test_key_defined_by_repo_default_or_secret_like_names_are_untouched(tmp_path):
    assert local_host_env(_rails(tmp_path / "a", "x = ENV.fetch('APP_HOST', 'example.com')\n")) == ()
    assert local_host_env(_rails(tmp_path / "b", "x = ENV.fetch('APP_HOST')\n", "APP_HOST=my.test\n")) == ()
    secrets = "a = ENV.fetch('STRIPE_API_KEY')\nb = ENV.fetch('DB_HOST')\nc = ENV.fetch('SECRET_KEY_BASE')\n"
    assert local_host_env(_rails(tmp_path / "c", secrets)) == ()


def test_plan_passes_env_into_container(tmp_path, monkeypatch):
    repo = _rails(tmp_path, "domain: ENV.fetch(\"APP_HOST\")\n")
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "docker" if n == "docker" else None)
    info = polyglot.analyze_polyglot(repo, 8315, [], [])
    assert "-e APP_HOST=localhost" in info.services[0]["run_command"]
