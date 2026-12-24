"""Fix #471: Python surumu deponun kendi dagitim dosyalarindan; pre-requirements.txt once kurulur (mason369/AI-RVC)."""
import pytest

from backend.services.env_manager import EnvManager, hf_space_python

HF = '---\ntitle: AI-RVC\nsdk: gradio\nsdk_version: 5.49.1\npython_version: "3.10"\napp_file: app.py\n---\n\n# AI-RVC\n'
DOCKER = ("ARG PYTHON_IMAGE=python:3.10-slim-bookworm@sha256:68d9\nFROM node:22-bookworm-slim AS player\n"
          "FROM ${PYTHON_IMAGE} AS upstream\n")


@pytest.fixture
def mgr(monkeypatch):
    m = EnvManager()
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda d: None))
    return m


@pytest.mark.parametrize("files,expected", [
    ({"README_HF.md": HF}, "3.10"), ({"Dockerfile": DOCKER}, "3.10"),
    ({"README.md": HF, "Dockerfile": "FROM python:3.12\n"}, "3.10"),
    ({"README.md": HF, ".python-version": "3.11\n"}, "3.11"),
    ({"README.md": "---\npython_version: 3.10\n---\n"}, None),            # Space degil
    ({"Dockerfile": "FROM python:3.6\n"}, None), ({"Dockerfile": "FROM node:22\n"}, None),
    ({"Dockerfile": "FROM python:3.9\n", "pyproject.toml": '[project]\nname="x"\nrequires-python = ">=3.11"\n'}, None)])
def test_version_source_order(tmp_path, mgr, files, expected):
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    got = mgr.pick_python_version(tmp_path)
    assert got == expected or (expected is None and got not in ("3.6", "3.9", "3.10"))


def test_front_matter_only_at_the_top(tmp_path):
    (tmp_path / "README.md").write_text("# x\n" + HF, encoding="utf-8")
    assert hf_space_python(tmp_path) is None


@pytest.mark.parametrize("pre", [True, False])
def test_pre_requirements_run_before_the_requirements(tmp_path, mgr, monkeypatch, pre):
    (tmp_path / "requirements.txt").write_text("gradio==5.49.1\n", encoding="utf-8")
    if pre:
        (tmp_path / "pre-requirements.txt").write_text("pip==24.0\nsetuptools==69.5.1\nwheel\n", encoding="utf-8")
    py, cmds = tmp_path / "python.exe", []
    py.write_text("", encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda d: py)
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, *a, **k: cmds.append(cmd[-1]) or (1 if "pre-" in cmd[-1] else 0))
    assert mgr.install_dependencies(tmp_path, "pip install -r requirements.txt") is True
    assert cmds == (["pre-requirements.txt"] if pre else []) + ["requirements.txt"]
