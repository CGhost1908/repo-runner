"""Fix #411: on yuz betigi localhost:P'ye baglaniyor ve compose P'yi yerel klasorden yayimliyorsa arka uc da acilir."""
import json
import shutil
from pathlib import Path

import pytest

from backend.models import ServiceConfig
from backend.services.detector import StackDetector

COMPOSE = """version: "3.7"
services:
  backend:
    build:
      context: ./backend
    ports:
      - "8080:8080"
    environment:
      - PORT=8080
    command: local
  client:
    build:
      context: ./frontend
    ports:
      - "3000:3000"
"""


@pytest.fixture(autouse=True)
def _docker_only(monkeypatch):
    """Yerel Go yok, docker var (deneme makinesi); hicbir komut calistirilmaz."""
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "docker" if name == "docker" else None)


def _repo(root: Path, compose: str = COMPOSE, dev: str = "API=http://localhost:8080 next dev --turbo") -> list[dict]:
    for rel, text in {
        "docker-compose.yml": compose,
        "backend/go.mod": "module backend\n\ngo 1.26.5\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.1\n)\n",
        "backend/go.sum": "",
        "backend/main.go": 'package main\n\nimport "github.com/gin-gonic/gin"\n\nfunc main() {\n\tr := gin.Default()\n\t_ = r.Run()\n}\n',
        "frontend/package-lock.json": "{}",
        "frontend/package.json": json.dumps({"name": "frontend", "scripts": {"dev": dev}, "dependencies": {"next": "^15.1.1"}}),
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return StackDetector().analyze(root, 8301).services


def test_backend_starts_first_on_the_port_the_frontend_expects(tmp_path):
    services = _repo(tmp_path)
    assert [(s["role"], s["port"], s["working_dir"]) for s in services] == [
        ("backend", 8080, "backend"), ("frontend", 8301, "frontend")]
    assert "-p 8080:8080" in services[0]["run_command"] and "go run ." in services[0]["run_command"]
    assert "docker.sock" not in services[0]["run_command"]
    assert all(ServiceConfig(**s).run_command for s in services)  # boru hattinin kullandigi model


@pytest.mark.parametrize("compose,dev", [
    (COMPOSE, "next dev --turbo"),  # betik yerel porta baglanmiyor
    (COMPOSE.replace('"8080:8080"', '"9090:8080"'), "API=http://localhost:8080 next dev"),  # port yayimlanmiyor
    (COMPOSE.replace("./backend", "../backend"), "API=http://localhost:8080 next dev"),  # depo disi klasor
    ("services: [", "API=http://localhost:8080 next dev"),  # bozuk compose
])
def test_missing_signal_keeps_frontend_only(tmp_path, compose, dev):
    assert [s["role"] for s in _repo(tmp_path, compose, dev)] == ["frontend"]
