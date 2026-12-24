"""Fix #625: README'nin `cp .env_simple .env` adimi (opendatacube/datacube-ows 4c206d0)."""
import pytest

from backend.api import routes

# README.rst:144-148
README = """.. code-block:: console

    cp .env_simple .env # for a single ows config file setup
    cp .env_ows_root .env # for multi-file ows config with ows_root_cfg.py
    docker compose up
"""


def _sync(repo, **files):
    for name, text in {"README.rst": README, ".env_ows_root": "DATACUBE_OWS_CFG=root\n", **files}.items():
        (repo / name).write_text(text, encoding="utf-8")
    log = []
    routes._sync_env_vars_to_files([repo], {}, log_cb=log.append, repo_root=repo)
    env = repo / ".env"
    return (env.read_text(encoding="utf-8") if env.exists() else None), log


def test_first_documented_copy_becomes_the_root_env(tmp_path):
    text, log = _sync(tmp_path, **{".env_simple": "DATACUBE_OWS_CFG=config.ows_test_cfg.ows_cfg\nTLS_CERT=/path/to/cert.pem\n"})
    assert "DATACUBE_OWS_CFG=config.ows_test_cfg.ows_cfg" in text and "# TLS_CERT" in text
    assert any(".env_simple" in line for line in log) and not any("ows_test_cfg" in line for line in log)


@pytest.mark.parametrize(("files", "expected"), [
    ({".env_simple": "A=1\n", ".env": "MINE=1\n"}, "MINE=1\n"),
    ({".env_simple": "A=1\n", ".env.example": "KNOWN=1\n"}, "KNOWN=1\n"),  # bilinen sablon once gelir
    ({"README.rst": "    cp .env_production .env\n", ".env_production": "A=1\n"}, None),
    ({"README.rst": "    cp settings.py .env\n", "settings.py": "A=1\n"}, None),
])
def test_other_cases_keep_their_behaviour(tmp_path, files, expected):
    assert _sync(tmp_path, **files)[0] == expected
