"""Fix #220: hugomods'ta etiketi olmayan Hugo surumu icin resmi imaj (ghcr.io/gohugoio/hugo:v<surum>).

rladies/rladiesguide: netlify.toml HUGO_VERSION 0.167.0, hugomods'ta yok -> eskiden varsayilan 0.154.5 ile
`.Site.Language.Locale` hatasi. Ag, docker ve gercek alt surec yok; etiket varligi 2026-12-23 `docker manifest
inspect` / ghcr tags/list sonucuna gore tabloda sabit.
"""
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from backend.services import polyglot
from backend.services.env_manager import EnvManager

DEFAULT = "hugomods/hugo:exts"
GHCR = "ghcr.io/gohugoio/hugo"


@pytest.fixture(autouse=True)
def fake_process(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError(f"alt surec cagrildi: {args!r}")

    for name in ("run", "Popen", "check_output", "call", "check_call"):
        monkeypatch.setattr(subprocess, name, _boom)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: "2026-01-01"))


def _pin(root, version):
    (root / "netlify.toml").write_text(f'[build.environment]\n  HUGO_VERSION = "{version}"\n', encoding="utf-8")
    return root


@pytest.mark.parametrize("version,tag", [
    ("0.167.0", f"{GHCR}:v0.167.0"),      # rladiesguide: hugomods'ta yok, ghcr'de var
    ("0.173.0", f"{GHCR}:v0.173.0"),
    ("0.139.1", f"{GHCR}:v0.139.1"),      # hugomods exts-0.139.1 yok, ghcr'de var
    ("0.166", f"{GHCR}:v0.166.0"),        # iki parcali surum .0 sayilir
])
def test_ghcr_used_when_hugomods_has_no_tag(tmp_path, version, tag):
    _pin(tmp_path, version)
    assert polyglot._hugo_image(tmp_path) == tag
    assert tag in polyglot._hugo_version_note(tmp_path)
    assert "Fix #220" in polyglot._hugo_version_note(tmp_path)


@pytest.mark.parametrize("version,expected", [
    ("0.165.0", "hugomods/hugo:0.165.0"),
    ("0.164.0", "hugomods/hugo:0.164.0"),
    ("0.147.3", "hugomods/hugo:exts-0.147.3"),
    ("0.120.4", "hugomods/hugo:exts-0.120.4"),
])
def test_hugomods_tag_still_preferred(tmp_path, version, expected):
    _pin(tmp_path, version)
    assert polyglot._hugo_image(tmp_path) == expected
    assert "Fix #220" not in (polyglot._hugo_version_note(tmp_path) or "")


@pytest.mark.parametrize("version", ["0.100.2", "0.110.0", "0.167.1", "0.173.1", "0.111.0", "1.0.0"])
def test_no_tag_anywhere_keeps_default_and_never_picks_nearest_patch(tmp_path, version):
    """coredns.io (0.100.2): ne hugomods ne ghcr var; 0.167.1 yok -> 0.167.0 SECILMEZ (tahmin yasak)."""
    _pin(tmp_path, version)
    assert polyglot._hugo_ghcr_tag(version) is None
    assert polyglot._hugo_image(tmp_path) == DEFAULT
    assert "etiketi yok" in polyglot._hugo_version_note(tmp_path)


@pytest.mark.parametrize("files", [
    {},                                                        # surum bildirmeyen (now-playing, the-secret-bit)
    {"netlify.toml": 'HUGO_VERSION = "0.154.5"\n'},            # donem imajini kapsiyor
    {"hugo.toml": '[module.hugoVersion]\nmin = "0.92.0"\n'},   # adrianmoreno: aralik kapsiyor
    {"netlify.toml": 'HUGO_VERSION = "latest"\n'},
])
def test_undeclared_or_covered_projects_unchanged(tmp_path, files):
    for name, body in files.items():
        (tmp_path / name).write_text(body, encoding="utf-8")
    assert polyglot._hugo_image(tmp_path) == DEFAULT
    assert polyglot._hugo_version_note(tmp_path) is None


def test_ghcr_table_is_consistent():
    table = polyglot._HUGO_GHCR_PATCHES
    assert min(table) == 135 and max(table) == 173
    assert all(list(v) == sorted(set(v)) for v in table.values())
    assert 1 in table[139] and 0 not in table[140]  # v0.140.0 yayimlanmamis


def _site(root, version=None):
    for name, body in {"hugo.toml": "baseURL = '/'\n", "content/a.md": "a", "layouts/a.html": "a"}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    if version:
        _pin(root, version)


def _analyze(tmp_path, monkeypatch, installed="0.100.0"):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: f"/fake/{name}" if name in ("hugo", "docker") else None)
    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=f"hugo v{installed}-abc+extended linux/amd64"))
    return polyglot.analyze_polyglot(tmp_path, 8000, [], [])


def test_ghcr_command_overrides_entrypoint(tmp_path, monkeypatch):
    _site(tmp_path, "0.167.0")
    info = _analyze(tmp_path, monkeypatch)
    assert info.framework == "hugo_docker"
    assert f" --user root --entrypoint sh {GHCR}:v0.167.0 -c " in info.run_command
    assert " sh -c " not in info.run_command
    assert "hugo server --bind 0.0.0.0 --port" in info.run_command


def test_hugomods_command_is_byte_identical_to_before(tmp_path, monkeypatch):
    _site(tmp_path, "0.164.0")
    info = _analyze(tmp_path, monkeypatch)
    assert " -w /app hugomods/hugo:0.164.0 sh -c \"hugo server --bind 0.0.0.0 --port " in info.run_command
    assert "--entrypoint" not in info.run_command and "--user" not in info.run_command


def test_undeclared_site_command_unchanged(tmp_path, monkeypatch):
    _site(tmp_path)
    info = _analyze(tmp_path, monkeypatch, installed="0.154.5")
    assert info.framework == "hugo"  # yerel hugo yeterli: konteyner yolu yok
    _site(tmp_path, "latest")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="hugo v0.1.0"))
    assert _analyze(tmp_path, monkeypatch).framework == "hugo"
