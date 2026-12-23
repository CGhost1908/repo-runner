"""Fix #154: `go run .` -> `is not a main package`. Hedef secimi ve kutuphane karari ayni aday taramasini kullanir.

Ag/Docker/canli calistirma yok; yalniz gecici klasorlerde dosya olusturulur."""
from backend.services import polyglot

MOD = "module github.com/x/svc\n\ngo 1.22\n"
SERVER = 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8080", nil) }\n'


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _analyze(root, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda cmd: "/usr/bin/go" if cmd == "go" else None)
    return polyglot.analyze_polyglot(root, 8000, ["go.mod"], [])


# ---- olumlu: gercek sunucular degismez -----------------------------------------------------------------------

def test_root_main_go_server_keeps_dot(tmp_path, monkeypatch):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "main.go", SERVER)
    assert polyglot._go_main_target(tmp_path) == "."
    assert polyglot._go_library_reason(tmp_path) is None
    info = _analyze(tmp_path, monkeypatch)
    assert info.framework != "library" and info.run_command.endswith(" .")


def test_cmd_server_is_selected(tmp_path, monkeypatch):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "svc.go", "package svc\n")
    _w(tmp_path, "cmd/server/main.go", SERVER)
    assert polyglot._go_main_target(tmp_path) == "./cmd/server"
    assert polyglot._go_library_reason(tmp_path) is None
    assert "./cmd/server" in _analyze(tmp_path, monkeypatch).run_command


def test_root_main_in_non_main_go_file_keeps_dot(tmp_path, monkeypatch):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "app.go", SERVER)  # dosya adi main.go degil
    assert polyglot._go_main_target(tmp_path) == "."
    assert polyglot._go_library_reason(tmp_path) is None
    assert _analyze(tmp_path, monkeypatch).framework != "library"


def test_sub_main_in_non_main_go_file_is_selected(tmp_path, monkeypatch):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "package svc\n")
    _w(tmp_path, "cmd/svcd/run.go", SERVER)
    assert polyglot._go_main_target(tmp_path) == "./cmd/svcd"
    assert polyglot._go_library_reason(tmp_path) is None
    assert "./cmd/svcd" in _analyze(tmp_path, monkeypatch).run_command


def test_deeper_main_without_main_go_name_is_selected(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "package svc\n")
    _w(tmp_path, "apps/web/serve.go", SERVER)
    assert polyglot._go_main_target(tmp_path) == "./apps/web"
    assert polyglot._go_library_reason(tmp_path) is None


def test_main_go_named_dir_beats_other_named_main(tmp_path):
    # eski oncelik korunur: main.go adli dosya, adi farkli main dosyasindan once gelir
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "cmd/alpha/tool.go", "package main\nfunc main() {}\n")
    _w(tmp_path, "cmd/zeta/main.go", "package main\nfunc main() {}\n")
    assert polyglot._go_main_target(tmp_path) == "./cmd/zeta"


def test_serve_subcommand_tool_keeps_dot(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "main.go", 'package main\n\nfunc main() { switch cmd { case "serve": serve() } }\n')
    assert polyglot._go_main_target(tmp_path) == "."
    assert polyglot._go_library_reason(tmp_path) is None


def test_server_in_local_package_main_still_dot(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "main.go", 'package main\n\nimport "github.com/x/svc/internal/server"\n\nfunc main() { server.Run() }\n')
    _w(tmp_path, "internal/server/server.go", 'package server\n\nimport "net/http"\n\nfunc Run() { http.ListenAndServe(":80", nil) }\n')
    assert polyglot._go_main_target(tmp_path) == "."
    assert polyglot._go_library_reason(tmp_path) is None


# ---- olumsuz: kutuphane ya da yanlis hedef --------------------------------------------------------------------

def test_main_only_in_underscore_example_is_library(tmp_path, monkeypatch):
    # appleboy/gin-jwt: kokte paket gin-jwt/v3, `_example/*` altinda main
    _w(tmp_path, "go.mod", "module github.com/appleboy/gin-jwt/v3\n")
    _w(tmp_path, "auth_jwt.go", "package jwt\n")
    _w(tmp_path, "_example/basic/server.go", SERVER)
    _w(tmp_path, "_example/authorization/main.go", SERVER)
    assert polyglot._go_main_target(tmp_path) != "./_example/authorization"
    assert polyglot._go_library_reason(tmp_path)
    info = _analyze(tmp_path, monkeypatch)
    assert info.framework == "library" and info.run_command is None


def test_underscore_dir_main_is_never_a_target(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "_example/main.go", SERVER)  # `*/main.go` eskiden bunu seciyordu
    _w(tmp_path, "cmd/real/main.go", SERVER)
    assert polyglot._go_main_target(tmp_path) == "./cmd/real"


def test_dot_dir_main_is_not_evidence(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "package svc\n")
    _w(tmp_path, ".tools/main.go", SERVER)
    assert polyglot._go_library_reason(tmp_path)


def test_nested_module_main_is_not_a_root_target(tmp_path, monkeypatch):
    # darkweak/souin: kokteki main.go `package souin`, eklenti ornekleri kendi go.mod'lu alt modullerde
    _w(tmp_path, "go.mod", "module github.com/darkweak/souin\n")
    _w(tmp_path, "main.go", "package souin\n")
    _w(tmp_path, "plugins/gin/go.mod", "module github.com/darkweak/souin/plugins/gin\n")
    _w(tmp_path, "plugins/gin/examples/main.go", SERVER)
    _w(tmp_path, "tool/go.mod", "module github.com/darkweak/souin/tool\n")
    _w(tmp_path, "tool/main.go", SERVER)
    assert polyglot._go_library_reason(tmp_path)
    info = _analyze(tmp_path, monkeypatch)
    assert info.framework == "library"


def test_root_main_go_with_non_main_package_is_not_a_main(tmp_path):
    _w(tmp_path, "go.mod", "module github.com/darkweak/souin\n")
    _w(tmp_path, "main.go", "package souin\n")
    _w(tmp_path, "pkg/api/main.go", "package api\n")
    assert polyglot._go_library_reason(tmp_path)


def test_build_ignore_main_is_not_evidence(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "package svc\n")
    _w(tmp_path, "gen.go", "//go:build ignore\n\npackage main\n\nfunc main() {}\n")
    _w(tmp_path, "tools/old.go", "// +build ignore\n\npackage main\n\nfunc main() {}\n")
    _w(tmp_path, "cmd/gen2/main.go", "//go:build ignore\n\npackage main\nfunc main() {}\n")
    assert polyglot._go_library_reason(tmp_path)
    assert polyglot._go_main_target(tmp_path) == "."  # aday yok; kutuphane karari repoyu eler


def test_build_ignore_does_not_hide_real_main(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "gen.go", "//go:build ignore\n\npackage main\nfunc main() {}\n")
    _w(tmp_path, "main.go", SERVER)
    assert polyglot._go_main_target(tmp_path) == "."
    assert polyglot._go_library_reason(tmp_path) is None


def test_test_file_package_main_is_not_evidence(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "package svc\n")
    _w(tmp_path, "svc_test.go", "package main\n")
    _w(tmp_path, "cmd/x/x_test.go", "package main\n")
    assert polyglot._go_library_reason(tmp_path)


def test_testdata_main_is_not_evidence(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "package svc\n")
    _w(tmp_path, "testdata/app/main.go", SERVER)
    assert polyglot._go_library_reason(tmp_path)


def test_listen_and_serve_in_comment_does_not_make_an_app(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "// Package svc: http.ListenAndServe(\":80\", nil) is up to you.\n// package main\npackage svc\n")
    assert polyglot._go_library_reason(tmp_path)


def test_example_dirs_still_excluded_from_apps(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "lib.go", "package svc\n")
    _w(tmp_path, "examples/basic/main.go", SERVER)
    assert polyglot._go_library_reason(tmp_path)


# ---- korunan davranislar -------------------------------------------------------------------------------------

def test_dep_repo_without_go_mod_keeps_legacy_dot(tmp_path):
    _w(tmp_path, "Gopkg.toml", "")
    _w(tmp_path, "lib.go", "package svc\n")
    assert polyglot._go_main_target(tmp_path) == "."
    _w(tmp_path, "_example/main.go", SERVER)  # go.mod'suz: eski glob davranisi (`*/main.go`)
    assert polyglot._go_main_target(tmp_path) == "./_example"


def test_test_only_dockerfile_repo_is_library(tmp_path, monkeypatch):
    # crazy-max/echo-ipfilter: Dockerfile yalniz test/lint asamali (EXPOSE ve sunucu komutu yok) -> Fix #240 ile
    # kutuphane (Fix #154'un onceki "Dockerfile'a dokunma" karari yalniz sunucu sinyalli Dockerfile icin gecerli)
    _w(tmp_path, "go.mod", "module github.com/crazy-max/echo-ipfilter/v2\n")
    _w(tmp_path, "ipfilter.go", "package ipfilter\n")
    _w(tmp_path, "Dockerfile", "FROM golang:1.22 AS test\nRUN go test ./...\n")
    info = _analyze(tmp_path, monkeypatch)
    assert info is not None and info.framework == "library" and not info.run_command


def test_serving_dockerfile_repo_is_not_made_library(tmp_path, monkeypatch):
    _w(tmp_path, "go.mod", "module github.com/x/y\n")
    _w(tmp_path, "ipfilter.go", "package ipfilter\n")
    _w(tmp_path, "Dockerfile", "FROM golang:1.22\nEXPOSE 8080\n")
    info = _analyze(tmp_path, monkeypatch)
    assert info is None or info.framework != "library"


def test_scan_limit_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot, "_GO_MAX_FILES", 3)
    _w(tmp_path, "go.mod", MOD)
    for i in range(6):
        _w(tmp_path, f"p{i}/f.go", "package p\n")
    assert polyglot._go_scan_packages(tmp_path).truncated is True


def test_hugo_decision_unchanged_by_scan(tmp_path):
    # Fix #151: gercek Go uygulamasi (package main) Hugo yoluna dusmez; `_example` icindeki main saymaz
    _w(tmp_path, "go.mod", "module github.com/x/theme\n")
    _w(tmp_path, "theme.toml", "name = 'x'\n")
    _w(tmp_path, "_example/main.go", SERVER)
    assert polyglot._go_app_scan(tmp_path) == (False, False)
    _w(tmp_path, "cmd/app/main.go", SERVER)
    assert polyglot._go_app_scan(tmp_path)[1] is True
