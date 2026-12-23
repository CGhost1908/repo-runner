"""Fix #240: EXPOSE'suz ve sunucu komutsuz Dockerfile kutuphane/CLI kararini engellemez (echo-ipfilter, vivliostyle-cli)."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.stack_info import dockerfile_serves


def _w(root: Path, name: str, text) -> None:
    f = root / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")


TEST_ONLY = "FROM golang:1.27-alpine AS base\nWORKDIR /src\nFROM base AS test\nRUN go test ./...\n"


def test_dockerfile_serves_signals(tmp_path):
    assert dockerfile_serves(tmp_path) is False  # Dockerfile yok
    _w(tmp_path, "Dockerfile", TEST_ONLY)
    assert dockerfile_serves(tmp_path) is False
    _w(tmp_path, "Dockerfile", 'FROM node:22\nENTRYPOINT [ "vivliostyle" ]\n')
    assert dockerfile_serves(tmp_path) is False
    _w(tmp_path, "Dockerfile", "FROM alpine\nEXPOSE 8080\n")
    assert dockerfile_serves(tmp_path) is True
    _w(tmp_path, "Dockerfile", 'FROM debian\nCMD ["clipboardwire", "serve"]\n')
    assert dockerfile_serves(tmp_path) is True
    _w(tmp_path, "Dockerfile", "FROM node\nCMD npm start\n")
    assert dockerfile_serves(tmp_path) is True


def test_go_library_with_test_only_dockerfile_is_out_of_scope(tmp_path):
    # crazy-max/echo-ipfilter: package ipfilter, Dockerfile yalniz test/lint
    _w(tmp_path, "go.mod", "module github.com/crazy-max/echo-ipfilter\n\ngo 1.22\n")
    _w(tmp_path, "ipfilter.go", "package ipfilter\n\nfunc F() {}\n")
    _w(tmp_path, "Dockerfile", TEST_ONLY)
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "library" and stack.run_command is None and not stack.services


def test_go_library_with_exposing_dockerfile_keeps_docker_path(tmp_path):
    _w(tmp_path, "go.mod", "module x\n\ngo 1.22\n")
    _w(tmp_path, "lib.go", "package lib\n")
    _w(tmp_path, "Dockerfile", "FROM golang:1\nEXPOSE 8080\nCMD [\"/app\"]\n")
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework != "library" and stack.run_command


def test_go_web_app_with_main_unchanged(tmp_path):
    _w(tmp_path, "go.mod", "module x\n\ngo 1.22\n")
    _w(tmp_path, "main.go", "package main\n\nfunc main() {}\n")
    _w(tmp_path, "Dockerfile", TEST_ONLY)
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework != "library" and stack.run_command


def test_node_cli_with_entrypoint_only_dockerfile_is_cli(tmp_path):
    # vivliostyle/vivliostyle-cli: bin + yalniz derleyici watch'u + ENTRYPOINT ["vivliostyle"], EXPOSE yok
    _w(tmp_path, "package.json", {"name": "@v/cli", "main": "dist/index.js", "bin": {"v": "dist/cli.js"},
                                  "scripts": {"dev": "tsdown --watch src", "build": "tsdown"}})
    _w(tmp_path, "Dockerfile", 'FROM node:22\nENTRYPOINT [ "vivliostyle" ]\n')
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "cli" and stack.run_command is None and not stack.services


def test_node_cli_with_exposing_dockerfile_keeps_docker_path(tmp_path):
    _w(tmp_path, "package.json", {"name": "x", "main": "dist/index.js", "scripts": {"dev": "tsdown --watch"}})
    _w(tmp_path, "Dockerfile", "FROM node:22\nEXPOSE 3000\nCMD [\"node\", \"dist/index.js\"]\n")
    stack = StackDetector().analyze(tmp_path, 8301)
    assert stack.framework == "dockerfile"
