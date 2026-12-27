"""Fix #549-#554: komutsuz biten depoda kapsam disi kaniti; komutu olan ya da kuskulu depo etiketlenmez."""
import json

import pytest

from backend.services.detector import StackDetector
from backend.services.runnability import classify

SETUP = 'from setuptools import setup\nsetup(name="%s", version="1", install_requires=[%s]%s)\n'
LIB = json.dumps({"name": "x", "main": "dist/index.js", "exports": {}, "scripts": {"build": "tsc", "test": "vitest"}})
CSPROJ = '<Project Sdk="Microsoft.NET.Sdk%s"><PropertyGroup><OutputType>Exe</OutputType>%s</PropertyGroup></Project>'


def _analyze(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


CASES = {
    "streamlit-authenticator": ("library", {
        "setup.py": SETUP % ("streamlit-authenticator", '"streamlit"', ""), "streamlit_authenticator/a.py": "import streamlit\n"}),
    "djangorestframework-gis": ("library", {
        "setup.py": SETUP % ("djangorestframework-gis", '"django"', ""), "Dockerfile": "FROM python:3\nCOPY . .\n",
        "rest_framework_gis/a.py": "x=1\n"}),
    "openwisp-network-topology": ("library", {
        "setup.py": SETUP % ("openwisp-network-topology", '"django"', ""), "topology/apps.py": "", "tests/manage.py": "x=1\n"}),
    "zappa": ("cli", {
        "setup.py": SETUP % ("zappa", "", ', keywords=["flask", "django"], entry_points={"console_scripts": ["zappa=z:h"]}'),
        "z.py": "def h(): pass\n"}),
    "gorl": ("library", {"go.mod": "module github.com/a/gorl\n\ngo 1.22\n", "gorl.go": "package gorl\n",
                         "requirements-docs.txt": "mkdocs-material\n"}),
    "dotnet-pilot": ("cli", {
        "mcp/src/Pilot.Mcp/Pilot.Mcp.csproj": CSPROJ % ("", "<PackAsTool>true</PackAsTool>"),
        "mcp/src/Pilot.Mcp/Program.cs": "await server.RunAsync();", "samples/Api/Api.csproj": CSPROJ % (".Web", ""),
        "samples/Api/Program.cs": "var b = WebApplication.CreateBuilder(args);"}),
    "markdown book": ("no_web_entry", {"README.md": "# Book", "01-intro.md": "text", "google0123456789abcdef.html": "google"}),
    "documentation": ("no_web_entry", {"README.md": "# Docs", "tools/build_plans.py": "print(1)\n", "guides/a.md": "a"}),
    "parsers": ("library", {f"parser-{n}/{f}": t for n in ("curly", "icu") for f, t in (("package.json", LIB), ("index.ts", ""))}),
    "kratos-transport": ("library", {
        **{f"transport/{n}/{n}.go": f"package {n}\n" for n in ("amqp", "nats", "kafka")},
        **{f"transport/{n}/go.mod": f"module a/{n}\n" for n in ("amqp", "nats", "kafka")},
        "transport/nats/cmd/demo/main.go": "package main\nfunc main() {}\n"}),
    "scalatra": ("library", {"build.sbt": "lazy val core = project\n", "publishing.sbt": "ThisBuild / publishTo := None\n",
                             "core/A.scala": "class A"}),
    "zenshin": ("desktop", {
        "Electron/app/package.json": json.dumps({"scripts": {"dev": "electron-vite dev"}, "devDependencies": {"electron": "31"}}),
        "Electron/app/src/main/index.js": ""}),
    "pinokio": ("no_web_entry", {"pinokio.js": "module.exports = {}", "install.js": "module.exports = {}", "README.md": ""}),
    "book samples": ("no_web_entry", {f"chapter{n}/sample.py": "print(1)\n" for n in range(1, 5)}),
    "submodules": ("no_web_entry", {
        ".gitmodules": "".join(f'[submodule "{n}"]\n\tpath = {n}\n\turl = https://x/{n}.git\n' for n in "abc"),
        "demo/notes.py": "print(1)\n"}),
    "profile": ("no_web_entry", {".git/config": '[remote "origin"]\n\turl = https://github.com/Ahmer/ahmer.git\n',
                                 "README.md": "hi", "projects/x/case.html": "<html>"}),
    "seo-agent-tools": ("no_web_entry", {
        "README.md": "# tools",
        "package.json": json.dumps({"private": True, "scripts": {"test": "npm --prefix tools test"}}),
        "tools/package.json": json.dumps({"dependencies": {"next": "15"}, "scripts": {"typecheck": "tsc"}}),
        "tools/src/app/seo/page.tsx": ""}),
    "NOEMA": ("system_service", {
        "install.sh": 'if [ "$EUID" -ne 0 ]; then exit 1; fi\nsystemctl daemon-reload\n', "rbrowser.service": "[Unit]\n",
        "gateway/node.py": "import RNS\n"}),
    "crdt-editor": ("kubernetes", {
        "README.md": "Install docker, minikube and `kubectl`, then `./scripts/start.sh`", "k8s/editor/a.yaml": "kind: Deployment\n",
        "services/doc/index.ts": "export {}\n"}),
}


@pytest.mark.parametrize("name", CASES)
def test_reason_is_recorded(tmp_path, name):
    framework, files = CASES[name]
    info = _analyze(tmp_path, files)
    assert (info.framework, info.run_command) == (framework, None), info.detected_files
    assert classify(info)["verdict"] == "out_of_scope"


@pytest.mark.parametrize("files", [
    {"README.md": "# App", "src/server.zig": "pub fn main() void {}"},                                    # kaynak var
    {"README.md": "# Docs", "mkdocs.yml": "site_name: x\n", "docs/a.md": "a"},                             # belge sitesi
    {"README.md": "# T", "tools/serve.py": "import http.server\n"},                                        # sunucu acan betik
    {".git/config": '[remote "origin"]\n\turl = https://github.com/grafana/grafana\n', "a/main.lua": "x"},  # kurulus projesi
    {"README.md": "kubectl apply -f k8s", "k8s/a.yaml": "", "x.lua": "", "docker-compose.dev.yml": "services:\n  a:\n    build: ./a\n"},
    {"install.sh": "sudo apt install nginx\n", "x.lua": ""},
    {"chapter1/a.lua": "", "chapter2/a.lua": ""},
])
def test_uncertain_repo_stays_unknown(tmp_path, files):
    assert classify(_analyze(tmp_path, files))["verdict"] != "out_of_scope"


def test_runnable_streamlit_app_with_extension_name_is_kept(tmp_path):
    info = _analyze(tmp_path, {"setup.py": SETUP % ("streamlit-demo", '"streamlit"', ""), "app.py": "import streamlit as st\nst.write(1)\n"})
    assert info.run_command and info.framework == "streamlit"
