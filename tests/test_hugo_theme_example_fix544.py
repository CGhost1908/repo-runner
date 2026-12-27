"""Fix #544 (go.mod'suz Hugo temasi)."""
import pytest

from backend.services import polyglot
from backend.services.detector import StackDetector


@pytest.fixture(autouse=True)
def _docker_on_path(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: name if name == "docker" else None)


def _repo(tmp_path, files, name="repo"):
    root = tmp_path / name
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(root, port=8301)


THEME = {"theme.toml": 'name = "HugoTeX"\nmin_version = "0.158.0"\n', "layouts/index.html": "{{ .Title }}"}


def test_theme_named_in_example_config(tmp_path):  # jetsung/hugo-side
    info = _repo(tmp_path, {**THEME, "exampleSite/config.toml": 'theme = "hugo-side"\nthemesDir = "../.."\n'}, "hugo-side")
    assert info.framework == "hugo_docker"
    assert "ln -sfn /app /tmp/themes/hugo-side" in info.run_command
    assert "--source exampleSite" in info.run_command and "--themesDir /tmp/themes" in info.run_command
    assert "--theme " not in info.run_command


def test_theme_missing_from_example_config_is_passed(tmp_path):  # hugotex-dev/HugoTeX
    info = _repo(tmp_path, {**THEME, "exampleSite/hugo.toml": 'title = "HugoTeX"\n'}, "HugoTeX")
    assert "--theme hugotex" in info.run_command and "/tmp/themes/hugotex" in info.run_command


def test_theme_without_example_site_is_a_library(tmp_path):
    assert _repo(tmp_path, THEME).framework == "library"
