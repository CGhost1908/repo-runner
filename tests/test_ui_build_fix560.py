"""Fix #560/#561: arka ucun sunacagi derlenmemis arayuz (ASP.NET ici SPA, gomulu WebAssembly) deponun betigiyle derlenir."""
import asyncio
import json

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import command_risk, companion_frontend, node_pm, polyglot, rust_wasm_ui, spa_in_project

PACKAGE = {"scripts": {"build": "npm run webpack-dev", "webpack-dev": "webpack --env=dev"}}
RUN = 'dotnet run --project "src/Web/Web.csproj" --no-launch-profile'
BUILD_WEB = """#!/bin/bash
# Needs brotli (comment)
cargo build -p web --target wasm32-unknown-unknown
rm -rf "$DIST" && mkdir -p crates/web/dist/assets
wasm-bindgen --target web --out-dir "$DIST/tmp" target/web.wasm
wasm-opt -Oz -o a.wasm b.wasm
(cd ui && bun install --frozen-lockfile)
"""


def _write(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return root


def _dotnet(root, **changes):
    return _write(root, {"src/Web/Web.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>', "src/Web/package.json": PACKAGE,
                         "src/Web/wwwroot/favicon.ico": "", **changes})


def test_spa_in_the_running_project_is_found(tmp_path, monkeypatch):  # damienbod/AngularWebpackVisualStudio
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    monkeypatch.setattr(node_pm, "node_image_tag", lambda _dir, major: str(major))
    recent = spa_in_project.plan(_dotnet(tmp_path), RUN, "2026-01-01")
    assert (recent.rel, recent.commands) == ("src/Web", ("npm install", "npm run build"))
    old = spa_in_project.plan(tmp_path, RUN, "2019-01-01").commands
    assert len(old) == 1 and "-v /app/src/Web/node_modules -w /app/src/Web node:" in old[0]
    assert command_risk.gate(old, None) is None


@pytest.mark.parametrize("files", [
    {"src/Web/wwwroot/index.html": "<html>"},
    {"src/Web/package.json": {"scripts": {"test": "x"}}},
    {"src/Web/Web.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web"><Target><Exec Command="npm run build" /></Target></Project>'},
])
def test_ready_or_self_building_projects_are_left_alone(tmp_path, files):
    assert spa_in_project.plan(_dotnet(tmp_path, **files), RUN, None) is None


@pytest.mark.parametrize("built", [True, False])
def test_build_runs_after_the_backend_is_up(tmp_path, monkeypatch, built):
    _dotnet(tmp_path)
    commands, run_id = [], "t560"

    async def root_missing(_port):
        return not (built and len(commands) == 2)

    monkeypatch.setattr(companion_frontend, "root_is_missing", root_missing)
    monkeypatch.setattr(node_pm, "required_node_major", lambda *_a: None)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda d, cmd, *_a: commands.append((d.name, cmd)) or built)
    run = {"status": StatusEnum.RUNNING, "logs": [], "services": [{"run_command": RUN}]}
    routes.active_runs[run_id] = run
    try:
        opened = asyncio.run(routes._attach_frontend(
            run_id, RunRequest(local_path=str(tmp_path), port=8301), tmp_path, tmp_path, run["logs"].append))
    finally:
        routes.active_runs.pop(run_id, None)
    assert opened is built and commands[0] == ("Web", "npm install") and run["status"] == StatusEnum.RUNNING


def _rust(root, script=BUILD_WEB):
    return _write(root, {
        "Cargo.toml": '[package]\nname = "hub"\nversion = "0.1.0"\n[dependencies]\naxum = "0.8"\nrust-embed = "8"\n',
        "Cargo.lock": '[[package]]\nname = "wasm-bindgen"\nversion = "0.2.105"\n',
        "src/main.rs": '#[derive(rust_embed::Embed)]\n#[folder = "crates/web/dist/"]\nstruct A;\nfn main() { axum::serve(l, r); }\n',
        "crates/web/index.html": "<html>", "scripts/build-web.sh": script})


def test_wasm_ui_script_runs_before_cargo(tmp_path, monkeypatch):  # MateoCerquetella/agentum
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: name if name == "docker" else None)
    run = polyglot.analyze_polyglot(_rust(tmp_path), 8301, [], []).run_command
    pre, _, cargo = run.partition("cargo run")
    assert cargo and pre.index("mkdir -p crates/web/dist") < pre.index("bash scripts/build-web.sh")
    assert "binaryen" in pre and "&& n 24 &&" in pre and "brotli" not in pre and "npm install -g bun" in pre
    assert "wasm-bindgen-0.2.105-" in pre and command_risk.gate([run], None) is None


@pytest.mark.parametrize("script", ["echo wasm-bindgen\n", BUILD_WEB + "sudo cp a /usr/bin\n"])
def test_unrelated_or_risky_script_is_not_run(tmp_path, script):
    assert rust_wasm_ui.prelude(_rust(tmp_path, script), ["crates/web/dist"]) == ("", "")
