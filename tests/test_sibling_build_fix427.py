"""Fix #427: sablondaki `/path/to/<sahip>/<depo>/dist` kardes deposu konteynerde derlenir (widget-backend)."""
import pytest

from backend.services import polyglot, sibling_build
from backend.services.detector import StackDetector
from tests.test_maven_modules_fix421 import _w

CONFIG = '''static:
  widget:
    root: "/path/to/penguin-statistics/widget-frontend/dist/"
  docs:
    root: "/path/to/penguin-statistics/widget-docs/dist/"
'''
DOCKERFILE = """FROM node:16-alpine AS webbuilderbase
RUN apk update && apk add git make gcc g++ yarn
FROM webbuilderbase AS docsbuilder
RUN git clone https://github.com/penguin-statistics/widget-docs /build/widget-docs && \\
    cd /build/widget-docs && \\
    git checkout $BUILD_DOCS_COMMIT
RUN yarn install && yarn build
FROM webbuilderbase AS frontendbuilder
RUN git clone https://github.com/penguin-statistics/widget-frontend /build/widget-frontend && \\
    cd /build/widget-frontend
RUN yarn install && yarn build
FROM golang:1.27.3-alpine AS base
EXPOSE 8010
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: "docker" if t == "docker" else None)
    _w(tmp_path, "go.mod", "module x\n\ngo 1.22\n")
    _w(tmp_path, "main.go", 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8010", nil) }\n')
    _w(tmp_path, "config.example.yml", CONFIG)
    _w(tmp_path, "Dockerfile", DOCKERFILE)
    return tmp_path


def test_both_siblings_are_built_at_the_configured_path_before_the_app(repo):
    stack = StackDetector().analyze(repo, 8301)
    script = stack.run_command.split(' sh -c "', 1)[1]
    for name in ("widget-frontend", "widget-docs"):
        step = f"git clone --depth 1 https://github.com/penguin-statistics/{name} /path/to/penguin-statistics/{name} && cd"
        assert step in script and script.index(step) < script.index("go run")
    assert "node-v16.20.2" in script and script.count("yarn install && yarn build") == 2
    assert "$" not in script and script.count('"') == 1
    assert any("Fix #427" in d for d in stack.detected_files)


@pytest.mark.parametrize("path,text", [
    ("config.example.yml", 'root: "/path/to/your/files"\n'),
    ("Dockerfile", "FROM node:16\nRUN yarn install && yarn build\nEXPOSE 80\n"),
    ("Dockerfile", DOCKERFILE.replace("penguin-statistics/", "someone-else/")),
    ("Dockerfile", DOCKERFILE.replace("yarn install && yarn build", "sh build.sh")),
])
def test_missing_evidence_changes_nothing(repo, path, text):
    _w(repo, path, text)
    assert sibling_build.sibling_prelude(repo) == ("", "")
