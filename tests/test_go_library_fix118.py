"""Fix #118: main paketi olmayan Go repolari kutuphane (kapsam disi) sayilir."""
from backend.services import polyglot


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_sdk_with_main_only_in_examples_is_library(tmp_path):
    _w(tmp_path, "go.mod", "module github.com/openapi/openapi-go-sdk\n\ngo 1.22\n")
    _w(tmp_path, "client.go", "package openapi\n\nfunc New() {}\n")
    _w(tmp_path, "examples/api_calls/api_calls.go", "package main\n\nfunc main() {}\n")
    assert polyglot._go_library_reason(tmp_path)
    info = polyglot.analyze_polyglot(tmp_path, 8000, [], [])
    assert info.framework == "library" and info.run_command is None


def test_root_library_without_any_main(tmp_path):
    _w(tmp_path, "go.mod", "module github.com/x/monoscope-go\n")
    _w(tmp_path, "monoscope.go", "// Package monoscope\npackage monoscope\n")
    _w(tmp_path, "monoscope_test.go", "package main\n")
    assert polyglot._go_library_reason(tmp_path)


def test_cmd_server_is_not_library(tmp_path):
    _w(tmp_path, "go.mod", "module github.com/x/svc\n")
    _w(tmp_path, "pkg/api/api.go", "package api\n")
    _w(tmp_path, "cmd/server/main.go", "// comment\npackage main\n\nimport \"net/http\"\nfunc main() { http.ListenAndServe(\":8080\", nil) }\n")
    assert polyglot._go_library_reason(tmp_path) is None
    info = polyglot.analyze_polyglot(tmp_path, 8000, [], [])
    assert info.framework != "library"


def test_dockerfile_repo_is_left_alone(tmp_path):
    _w(tmp_path, "go.mod", "module github.com/x/lib\n")
    _w(tmp_path, "lib.go", "package lib\n")
    _w(tmp_path, "Dockerfile", "FROM golang:1\nEXPOSE 8000\n")  # Fix #240: yalniz sunucu sinyalli Dockerfile korunur
    info = polyglot.analyze_polyglot(tmp_path, 8000, [], [])
    assert info is None or info.framework != "library"


def test_repo_without_go_files_is_not_library(tmp_path):
    _w(tmp_path, "go.mod", "module github.com/x/empty\n")
    assert polyglot._go_library_reason(tmp_path) is None


def test_setup_helper_main_does_not_make_an_app(tmp_path):
    # goravel/gin: kok paket kutuphane, setup/setup.go yalniz paket kurulum yardimcisi
    _w(tmp_path, "go.mod", "module github.com/goravel/gin\n")
    _w(tmp_path, "route.go", "package gin\n")
    _w(tmp_path, "setup/setup.go", "package main\n\nfunc main() {}\n")
    assert polyglot._go_library_reason(tmp_path)
