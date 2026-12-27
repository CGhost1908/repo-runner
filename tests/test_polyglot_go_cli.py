"""Go CLI araclari kapsam disi siniflamasi testleri (Fix #59). Ag/Docker/canli calistirma yok."""
from pathlib import Path

from backend.services import polyglot
from backend.services.polyglot import analyze_polyglot


def _mk_go_repo(tmp_path: Path, go_mod: str, files: dict[str, str]) -> Path:
    (tmp_path / "go.mod").write_text(go_mod, encoding="utf-8")
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp_path


def _force_go_tool(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda cmd: "/usr/bin/go" if cmd == "go" else None)


def test_cobra_cli_classified_as_cli(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module example.com/mycli\n\ngo 1.22\n\nrequire github.com/spf13/cobra v1.8.0\n",
        {"main.go": 'package main\nimport "github.com/spf13/cobra"\nfunc main() { _ = cobra.Command{} }\n'},
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "cli"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None
    assert info.services == []
    assert any("spf13/cobra" in f for f in info.detected_files)


def test_urfave_cli_classified_as_cli(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module example.com/ucli\n\ngo 1.22\n\nrequire github.com/urfave/cli/v2 v2.27.0\n",
        {"cmd/ucli/main.go": 'package main\nimport "github.com/urfave/cli/v2"\nfunc main() { _ = cli.App{} }\n'},
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "cli"
    assert info.services == []
    assert any("urfave/cli" in f for f in info.detected_files)


def test_alecthomas_kong_classified_as_cli(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module example.com/kcli\n\ngo 1.22\n\nrequire github.com/alecthomas/kong v0.9.0\n",
        {"main.go": 'package main\nimport "github.com/alecthomas/kong"\nfunc main() { _ = kong.Parse }\n'},
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "cli"
    assert info.services == []


def test_cobra_hybrid_with_listen_and_serve_stays_go(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module example.com/hybrid\n\ngo 1.22\n\nrequire github.com/spf13/cobra v1.8.0\n",
        {
            "main.go": 'package main\nfunc main() {}\n',
            "cmd/serve.go": 'package cmd\nimport "net/http"\nfunc serve() { _ = http.ListenAndServe(":8080", nil) }\n',
        },
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "go"
    assert len(info.services) == 1


def test_net_http_echo_like_stays_go(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module github.com/hashicorp/http-echo\n\ngo 1.21\n",
        {"main.go": 'package main\nimport "net/http"\nfunc main() { http.HandleFunc("/", nil); _ = http.ListenAndServe(":5678", nil) }\n'},
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "go"


def test_gin_or_echo_web_server_stays_go(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module example.com/webapi\n\ngo 1.22\n\nrequire (\n\tgithub.com/spf13/cobra v1.8.0\n\tgithub.com/gin-gonic/gin v1.9.1\n)\n",
        {"main.go": 'package main\nfunc main() {}\n'},
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "go"


def test_grpc_new_server_stays_go(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module example.com/grpcsvc\n\ngo 1.22\n\nrequire github.com/spf13/cobra v1.8.0\n",
        {"cmd/daemon.go": 'package main\nimport "google.golang.org/grpc"\nfunc run() { _ = grpc.NewServer() }\n'},
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "go"


def test_cobra_with_dockerfile_expose_stays_go(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(
        tmp_path,
        "module example.com/svc\n\ngo 1.22\n\nrequire github.com/spf13/cobra v1.8.0\n",
        {
            "main.go": "package main\nfunc main() {}\n",
            "Dockerfile": "FROM golang:1.22\nEXPOSE 8080\nCMD [\"./svc\"]\n",
        },
    )
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "go"


def test_empty_or_corrupt_go_mod_is_safe(tmp_path, monkeypatch):
    _force_go_tool(monkeypatch)
    repo = _mk_go_repo(tmp_path, "\x00\xff\xfe", {})
    info = analyze_polyglot(repo, 8000, ["go.mod"], [])
    assert info is not None
    assert info.framework == "go"
