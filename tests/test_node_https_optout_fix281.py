"""Fix #281: vite'in varsayilan acik yerel HTTPS eklentisi, projenin kendi kapatma degiskeniyle kapatilir."""
import json
from pathlib import Path

import pytest

from backend.services.detector import StackDetector
from backend.services.node_https_optout import https_optout_var, with_https_optout

OFF = "plugins: [sveltekit(), ...(process.env.DISABLE_HTTPS ? [] : [mkcert()])]"


def _analyze(tmp_path: Path, config: str | None, name: str = "vite.config.ts"):
    (tmp_path / "package.json").write_text(json.dumps(
        {"name": "w", "devDependencies": {"vite": "^5"}, "scripts": {"dev": "vite dev --port 5174"}}), encoding="utf-8")
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    if config is not None:
        (tmp_path / name).write_text(config, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_env_gated_mkcert_gets_optout_var(tmp_path):
    info = _analyze(tmp_path, OFF)
    assert info.run_command.startswith("DISABLE_HTTPS=1 ")
    assert [s["port"] for s in info.services] == [5174]  # #262 literal port korunur


@pytest.mark.parametrize("cfg,expect", [
    ("x(process.env.NO_SSL ? [] : [basicSsl()])", "NO_SSL"),
    ("x(!process.env.SKIP_TLS ? [mkcert()] : [])", "SKIP_TLS"),
])
def test_other_gating_shapes(tmp_path, cfg, expect):
    (tmp_path / "vite.config.js").write_text(cfg, encoding="utf-8")
    assert https_optout_var(tmp_path) == expect


@pytest.mark.parametrize("cfg", [
    "plugins: [mkcert()]",                                           # kapatma yolu yok
    "process.env.USE_HTTPS ? [mkcert()] : []",                       # degisken ACAR, kapatmaz
    "process.env.PORT ? [] : [mkcert()]",                            # ad HTTPS/DISABLE icermiyor
    "// ...(process.env.DISABLE_HTTPS ? [] : [mkcert()])\nplugins: []",  # yorum satiri
    "plugins: [sveltekit()]",
])
def test_no_signal_keeps_command(tmp_path, cfg):
    (tmp_path / "vite.config.ts").write_text(cfg, encoding="utf-8")
    assert with_https_optout(tmp_path, "npm run dev") == "npm run dev"


def test_unaffected_projects_identical(tmp_path):
    info = _analyze(tmp_path, "plugins: [sveltekit()]")
    assert "DISABLE_HTTPS" not in info.run_command


def test_compound_and_existing_var_untouched(tmp_path):
    (tmp_path / "vite.config.ts").write_text(OFF, encoding="utf-8")
    assert with_https_optout(tmp_path, "(npm run build || echo x) && npm run dev") == "(npm run build || echo x) && npm run dev"
    assert with_https_optout(tmp_path, "DISABLE_HTTPS=0 npm run dev") == "DISABLE_HTTPS=0 npm run dev"
    assert with_https_optout(tmp_path, None) is None
