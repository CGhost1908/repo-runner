"""Fix #86: kökteki requirements.txt / pyproject.toml yalnız geliştirme/doküman aracı taşıyorsa ve kökte başka bir
ekosistem işareti varsa (go.mod, Cargo.toml, package.json ...) kök Python servisi sayılmaz.
Emin olunmayan her durumda (listede olmayan tek paket, Python giriş dosyası, [project] tablosu, bozuk TOML) eski
davranış: Python. Ağ, docker ya da alt süreç yok.
"""
import json
import subprocess

import pytest

from backend.services import node_pm
from backend.services.detector import StackDetector
from backend.services.env_manager import EnvManager
from backend.services.stack_info import (FIX86_NOTE_PREFIX, _requirement_names, _root_python_is_tooling_only,
                                         find_python_service_dir)

GO_MOD = "module example.com/x\n\ngo 1.22\n"
GO_MAIN = 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8080", nil) }\n'
FLASK_APP = "from flask import Flask\napp = Flask(__name__)\n\nif __name__ == '__main__':\n    app.run()\n"
EXPRESS_PKG = {"name": "x", "scripts": {"start": "node server.js"}, "dependencies": {"express": "^4.19.0"}}


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    calls = []

    def _no_subprocess(*args, **kwargs):
        calls.append(args[:1])
        raise AssertionError(f"gerçek alt süreç çağrıldı: {args[:1]}")

    monkeypatch.setattr("backend.services.polyglot.shutil.which",
                        lambda tool: f"/fake/bin/{tool}" if tool in {"go", "cargo", "docker"} else None)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 22)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: None))
    for name in ("run", "Popen", "check_output", "call", "check_call"):
        monkeypatch.setattr(subprocess, name, _no_subprocess)
    yield
    assert calls == []


def _tree(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            p.write_bytes(text)
        else:
            p.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return root


def test_go_with_config_only_pyproject_is_go(tmp_path):
    _tree(tmp_path, {"go.mod": GO_MOD, "main.go": GO_MAIN,
                     "pyproject.toml": "[tool.ruff]\nline-length = 100\n"})
    assert find_python_service_dir(tmp_path) is None
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework in ("go", "go_docker")
    assert "go run" in (info.run_command or "")
    assert any(d.startswith(FIX86_NOTE_PREFIX) and "paket yok" in d for d in info.detected_files)


def test_mixed_mkdocs_and_flask_requirements_stays_python(tmp_path):
    _tree(tmp_path, {"go.mod": GO_MOD, "main.go": GO_MAIN, "requirements.txt": "mkdocs\nflask>=2\n"})
    assert _root_python_is_tooling_only(tmp_path) is None
    assert find_python_service_dir(tmp_path) == "."
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework not in ("go", "go_docker")
    assert not any(d.startswith(FIX86_NOTE_PREFIX) for d in info.detected_files)


def test_black_requirements_with_root_flask_app_stays_python(tmp_path):
    _tree(tmp_path, {"package.json": EXPRESS_PKG, "server.js": "require('express')().listen(3000)\n",
                     "app.py": FLASK_APP, "requirements.txt": "black\n"})
    assert _root_python_is_tooling_only(tmp_path) is None
    assert find_python_service_dir(tmp_path) == "."
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.services[0]["role"] == "backend" and info.services[0]["working_dir"] == "."


def test_pytest_requirements_without_other_ecosystem_stays_python(tmp_path):
    _tree(tmp_path, {"requirements.txt": "pytest\n", "tool.py": "print('x')\n"})
    assert _root_python_is_tooling_only(tmp_path) is None
    assert find_python_service_dir(tmp_path) == "."
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework.startswith("generic_python") or info.framework in ("cli", "library")


def test_root_docs_requirements_backend_fastapi_wins(tmp_path):
    _tree(tmp_path, {"requirements.txt": "mkdocs\n", "backend/requirements.txt": "fastapi\nuvicorn\n",
                     "backend/main.py": "from fastapi import FastAPI\napp = FastAPI()\n",
                     "package.json": {"name": "fe", "private": True, "scripts": {"dev": "vite"},
                                      "devDependencies": {"vite": "^5.0.0"}}})
    assert find_python_service_dir(tmp_path) == "backend"
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.services and info.services[0]["working_dir"] == "backend"
    assert any(d.startswith(FIX86_NOTE_PREFIX) and "(mkdocs)" in d for d in info.detected_files)


def test_pyproject_with_project_table_and_go_mod_stays_python(tmp_path):
    _tree(tmp_path, {"go.mod": GO_MOD, "requirements.txt": "pytest\n",
                     "pyproject.toml": '[project]\nname = "x"\nversion = "0.1"\n'})
    assert _root_python_is_tooling_only(tmp_path) is None
    assert find_python_service_dir(tmp_path) == "."


@pytest.mark.parametrize("table", ["[build-system]\nrequires = ['setuptools']\n",
                                   "[tool.poetry]\nname = 'x'\n"])
def test_pyproject_build_system_or_poetry_stays_python(tmp_path, table):
    _tree(tmp_path, {"go.mod": GO_MOD, "main.go": GO_MAIN, "pyproject.toml": table})
    assert find_python_service_dir(tmp_path) == "."


def test_broken_pyproject_and_utf16_requirements_do_not_crash(tmp_path):
    broken = _tree(tmp_path / "a", {"go.mod": GO_MOD, "main.go": GO_MAIN,
                                    "pyproject.toml": "[tool.ruff\nline-length = = 1\n"})
    assert _root_python_is_tooling_only(broken) is None  # ayrıştırılamadı → güvenli taraf: Python
    assert find_python_service_dir(broken) == "."
    StackDetector().analyze(broken, 8000)

    utf16 = _tree(tmp_path / "b", {"go.mod": GO_MOD, "main.go": GO_MAIN,
                                   "requirements.txt": "mkdocs==1.5\r\nruff\r\n".encode("utf-16")})
    assert _root_python_is_tooling_only(utf16) == "mkdocs, ruff"
    info = StackDetector().analyze(utf16, 8000)
    assert info.framework in ("go", "go_docker")

    binary = _tree(tmp_path / "c", {"go.mod": GO_MOD, "requirements.txt": b"\x00\x01\x02 git+https://x/y.git\n"})
    assert _root_python_is_tooling_only(binary) is None


def test_requirement_line_parsing_strips_version_extras_comment():
    assert _requirement_names("mkdocs-material[imaging]>=9 # docs\n") == ["mkdocs-material"]
    text = ("# yorum\n\n-r dev.txt\n-e .\n--index-url https://x\nSphinx_RTD_Theme==1.0\n"
            "pytest-cov ; python_version >= '3.8'\npre-commit~=3.0\n")
    assert _requirement_names(text) == ["sphinx-rtd-theme", "pytest-cov", "pre-commit"]
    assert _requirement_names("git+https://github.com/x/y.git\n") is None


def test_helper_allow_list_and_empty_file(tmp_path):
    _tree(tmp_path, {"Cargo.toml": '[package]\nname = "x"\n', "requirements.txt": "# yalnız yorum\n"})
    assert _root_python_is_tooling_only(tmp_path) == ""
    (tmp_path / "requirements.txt").write_text("mkdocs-material[imaging]>=9 # docs\nflake8-bugbear\ntox\n")
    assert _root_python_is_tooling_only(tmp_path) == "mkdocs-material, flake8-bugbear, tox"
    (tmp_path / "requirements.txt").write_text("mkdocs\nrequests\n")
    assert _root_python_is_tooling_only(tmp_path) is None


def test_csproj_marker_counts_as_other_ecosystem(tmp_path):
    _tree(tmp_path, {"Web.csproj": "<Project Sdk=\"Microsoft.NET.Sdk.Web\"></Project>\n",
                     "requirements.txt": "codespell\nyamllint\n"})
    assert _root_python_is_tooling_only(tmp_path) == "codespell, yamllint"
    assert find_python_service_dir(tmp_path) is None
