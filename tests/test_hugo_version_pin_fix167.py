"""Fix #167: bildirilen Hugo surumu imaj etiketini belirler. Ag, docker ve gercek alt surec yok."""
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from backend.services import polyglot
from backend.services.env_manager import EnvManager

DEFAULT = "hugomods/hugo:exts"


@pytest.fixture(autouse=True)
def fake_process(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError(f"alt surec cagrildi: {args!r}")

    for name in ("run", "Popen", "check_output", "call", "check_call"):
        monkeypatch.setattr(subprocess, name, _boom)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: "2026-01-01"))


def _write(root, files):
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return root


@pytest.mark.parametrize("files", [
    {"netlify.toml": 'HUGO_VERSION = "0.164.0"\n'},
    {".github/workflows/hugo.yml": "env:\n  HUGO_VERSION: 0.164.0\n"},
    {".github/workflows/gh.yaml": "with:\n  hugo-version: '0.164.0'\n"},
    {".hugo-version": "0.164.0\n"},
    {".hugoversion": "v0.164.0\n"},
    {".tool-versions": "hugo extended_0.164.0\n"},
    {"package.json": '{"devDependencies": {"hugo-extended": "^0.164.0"}}'},
    {"hugo.toml": '[module.hugoVersion]\nmin = "0.164.0"\n'},
    {"hugo.yaml": "module:\n  hugoVersion:\n    extended: true\n    min: 0.164.0\n"},
    {"hugo.json": '{"module": {"hugoVersion": {"min": "0.164.0"}}}'},
    {"config/_default/module.toml": '[hugoVersion]\nmin = "0.164.0"\n'},
    {"theme.toml": 'min_version = "0.164.0"\n'},
    {"config.toml": "theme = 'x'\n", "themes/x/theme.toml": 'min_version = "0.164.0"\n'},
])
def test_each_declaration_place(tmp_path, files):
    _write(tmp_path, files)
    assert polyglot._hugo_image(tmp_path) == "hugomods/hugo:0.164.0"


def test_priority_pin_then_config_then_theme(tmp_path):
    _write(tmp_path, {"hugo.toml": 'theme = "x"\n[module.hugoVersion]\nmax = "0.140.0"\n',
                      "themes/x/theme.toml": 'min_version = "0.160.0"\n'})
    assert polyglot._hugo_image(tmp_path) == "hugomods/hugo:exts-0.140.0"
    _write(tmp_path, {"netlify.toml": 'HUGO_VERSION = "0.147.3"\n'})
    assert polyglot._hugo_image(tmp_path) == "hugomods/hugo:exts-0.147.3"


@pytest.mark.parametrize("files", [
    {"hugo.toml": '[module.hugoVersion]\nmin = "0.92.0"\n'},
    {"hugo.yaml": "module:\n  hugoVersion:\n    min: '0.100'\n    max: '0.160.0'\n"},
    {"theme.toml": "min_version = 0.19\n"},
    {"netlify.toml": 'HUGO_VERSION = "0.154.5"\n'},
    {".hugo-version": "0.154\n"},
    {"hugo.toml": "baseURL = '/'\n"},
    {".github/workflows/a.yml": "hugo-version: ${{ vars.HUGO_VERSION }}\nHUGO_VERSION: latest\n"},
])
def test_covered_or_undeclared_keeps_default(tmp_path, files):
    _write(tmp_path, files)
    assert polyglot._hugo_image(tmp_path) == DEFAULT
    assert polyglot._hugo_version_note(tmp_path) is None


def test_old_commit_uses_declared_direction(tmp_path, monkeypatch):
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: "2021-01-01"))
    assert polyglot._hugo_image(tmp_path) == "hugomods/hugo:exts-0.111.3"
    _write(tmp_path, {"netlify.toml": 'HUGO_VERSION = "0.154.5"\n'})
    assert polyglot._hugo_image(tmp_path) == "hugomods/hugo:exts-0.154.5"


@pytest.mark.parametrize("version", ["0.167.1", "0.100.2", "1.0.0"])  # Fix #220: 0.167.0 ve 0.139.1 artik ghcr'de
def test_unpublished_version_keeps_default_with_note(tmp_path, version):
    _write(tmp_path, {"netlify.toml": f'HUGO_VERSION = "{version}"\n', "theme.toml": 'min_version = "0.164.0"\n'})
    assert polyglot._hugo_image(tmp_path) == DEFAULT
    assert "etiketi yok" in polyglot._hugo_version_note(tmp_path)


@pytest.mark.parametrize("files", [
    {"netlify.toml": 'HUGO_VERSION = "0.1x;rm"\n'},
    {".hugo-version": "abc\n"},
    {"hugo.toml": '[module.hugoVersion]\nmin = "0.1.2.3"\n'},
])
def test_bad_version_text(tmp_path, files):
    _write(tmp_path, files)
    assert polyglot._hugo_image(tmp_path) == DEFAULT
    assert "okunamadı" in polyglot._hugo_version_note(tmp_path)


def test_broken_toml_and_yaml_are_ignored(tmp_path):
    _write(tmp_path, {"hugo.toml": "[module\nmin=", "config.yaml": "module: [\n  : :", "netlify.toml": "[[[",
                      "theme.toml": "]["})
    assert polyglot._hugo_image(tmp_path) == DEFAULT


@pytest.mark.parametrize("pin,installed,framework", [
    ("0.164.0", "0.154.5", "hugo_docker"),
    ("0.164.0", "0.164.0", "hugo"),
    (None, "0.90.0", "hugo"),
])
def test_local_hugo_must_match(tmp_path, monkeypatch, pin, installed, framework):
    _write(tmp_path, {"hugo.toml": "baseURL = '/'\n", "content/a.md": "a", "layouts/a.html": "a"})
    if pin:
        _write(tmp_path, {"netlify.toml": f'HUGO_VERSION = "{pin}"\n'})
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/fake/{name}" if name in ("hugo", "docker") else None)
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=f"hugo v{installed}-abc+extended linux/amd64"))
    info = polyglot.analyze_polyglot(tmp_path, 8000, [], [])
    assert info.framework == framework
    if framework == "hugo_docker":
        assert " hugomods/hugo:0.164.0 sh -c " in info.run_command
