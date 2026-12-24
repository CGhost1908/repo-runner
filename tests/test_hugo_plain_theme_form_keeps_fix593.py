"""Madde 10bf: #593 (jetsung/hugo-side) tema baglantisini yalniz ayar depo klasorunun USTUNU gosterince ekler.

Basarili biciim hugotex-dev/HugoTeX (kayit 1637, 920b55a, 19,7 sn): ayarda `themesDir` yok, komut
`ln -sfn /app /tmp/themes/hugotex` + `--themesDir /tmp/themes` ile calisti. Bu bicim #593'ten sonra birebir kalmali.
"""
import pytest

from backend.services import polyglot
from backend.services.detector import StackDetector


def _command(tmp_path, monkeypatch, name, config):
    monkeypatch.setattr(polyglot.shutil, "which", lambda n, *a, **k: n if n == "docker" else None)
    root = tmp_path / name
    for rel, text in {"theme.toml": 'name = "x"\n', "layouts/index.html": "x",
                      "exampleSite/config.toml": config}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return StackDetector().analyze(root, port=8308).run_command


def test_config_without_themesdir_keeps_the_plain_form(tmp_path, monkeypatch):
    command = _command(tmp_path, monkeypatch, "HugoTeX", 'theme = "hugotex"\nbaseURL = "/"\n')
    assert "ln -sfn /app /tmp/themes/hugotex" in command
    assert "--themesDir /tmp/themes" in command
    assert "ln -s /app /hugotex" not in command and "[ -e /hugotex ]" not in command


@pytest.mark.parametrize("config", ['theme = "hugotex"\nthemesDir = "themes"\n', 'theme = "hugotex"\nthemesDir = "../themes"\n'])
def test_inside_repo_themesdir_adds_no_extra_link(tmp_path, monkeypatch, config):
    command = _command(tmp_path, monkeypatch, "HugoTeX", config)
    assert "[ -e /hugotex ]" not in command


def test_config_pointing_above_the_repo_still_links_the_theme(tmp_path, monkeypatch):
    command = _command(tmp_path, monkeypatch, "hugo-side", 'theme = "hugo-side"\nthemesDir = "../.."\n')
    assert "ln -sfn /app /tmp/themes/hugo-side" in command
    assert "[ -e /hugo-side ] || ln -s /app /hugo-side" in command
