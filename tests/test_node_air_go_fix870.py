"""Fix #870: calisma alani uyesinin `dev` betigi `air` (Go canli yukleme araci) ise o uye `go run` ile, web ayri calisir."""
import json
import shutil
from pathlib import Path

import pytest

from backend.models import ServiceConfig
from backend.services.detector import StackDetector
from backend.services.node_air_go import air_main_target

GO_MAIN = 'package main\n\nimport "net/http"\n\nfunc main() {\n\t_ = http.ListenAndServe(":9277", nil)\n}\n'
AIR_TOML = '[build]\ncmd = "go build -o ./tmp/server.exe ./cmd/server"\nentrypoint = ["./tmp/server.exe"]\n'


@pytest.fixture(autouse=True)
def _docker_only(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "docker" if name == "docker" else None)


def _repo(root: Path, api_dev: str = "air", toml: str | None = AIR_TOML, cmds=("server",), gomod: bool = True,
          web_dev: str | None = "nuxt dev") -> list[dict]:
    files = {
        "package.json": json.dumps({"name": "mono", "private": True, "workspaces": ["apps/*"],
                                    "scripts": {"dev": 'pnpm -F "./apps/**" --parallel --stream run dev'}}),
        "pnpm-workspace.yaml": "packages:\n  - apps/*\n",
        "pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
        "apps/api/package.json": json.dumps({"name": "@apps/api", "scripts": {"dev": api_dev}}),
        "apps/web/package.json": json.dumps({"name": "web", "scripts": ({"dev": web_dev} if web_dev else {})}),
    }
    if gomod:
        files["apps/api/go.mod"] = "module example.test/api\n\ngo 1.22\n"
    if toml is not None:
        files["apps/api/.air.toml"] = toml
    for c in cmds:
        files[f"apps/api/cmd/{c}/main.go"] = GO_MAIN
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return StackDetector().analyze(root, 8301).services


def test_air_member_runs_as_go_service_and_web_stays_separate(tmp_path):
    services = _repo(tmp_path, cmds=("server", "migrate"))
    assert [s["working_dir"] for s in services] == ["apps/api", "."]
    go, web = services
    assert "go run ./cmd/server" in go["run_command"] and "migrate" not in go["run_command"]
    assert "-p 127.0.0.1:8302:" in go["run_command"] and " -p 8302:" not in go["run_command"]
    assert "docker.sock" not in go["run_command"] and "air" not in go["run_command"].split()
    assert web["run_command"] == "pnpm --filter web run dev --port 8301"
    assert go["port"] != web["port"]
    assert all(ServiceConfig(**s).run_command for s in services)


def test_single_cmd_scan_without_air_toml(tmp_path):
    go, _ = _repo(tmp_path, toml=None, cmds=("api",))
    assert "go run ./cmd/api" in go["run_command"]


def test_air_target_resolution(tmp_path):
    _repo(tmp_path, toml=None, cmds=("a", "b"))
    assert air_main_target(tmp_path / "apps/api") is None  # belirsiz: hic secilmez


@pytest.mark.parametrize("kw", [
    {"gomod": False},                 # go.mod yok
    {"api_dev": "tsx watch src/index.ts"},  # betik air degil
    {"web_dev": None},                # ayri web servisi yok
    {"toml": None, "cmds": ("a", "b")},     # main paketi belirsiz
])
def test_without_signal_behaviour_is_unchanged(tmp_path, kw):
    services = _repo(tmp_path, **kw)
    assert len(services) == 1 and services[0]["run_command"].startswith("pnpm run dev")
    assert "go run" not in services[0]["run_command"]
