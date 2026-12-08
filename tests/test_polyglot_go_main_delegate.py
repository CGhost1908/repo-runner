from pathlib import Path

from backend.services.polyglot import _go_main_target, _go_pkg_score

HTTP = 'package main\nimport "net/http"\nfunc main() { http.ListenAndServe(":8080", nil) }\n'
PLAIN = 'package main\nimport "fmt"\nfunc main() { fmt.Println("ok") }\n'


def _pkg(root: Path, rel: str, code: str) -> Path:
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.go").write_text(code, encoding="utf-8")
    return d


def test_kyverno_like_local_webhooks_import_ties_and_module_wins(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproj\n\ngo 1.22\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/cleanup-controller", HTTP)
    _pkg(
        tmp_path,
        "cmd/myproj",
        'package main\nimport (\n\t"fmt"\n\t"github.com/acme/myproj/pkg/webhooks"\n)\nfunc main() { _ = fmt.Sprint(webhooks.Run) }\n',
    )
    assert _go_main_target(tmp_path) == "./cmd/myproj"


def test_local_internal_server_import_gives_plus4_and_wins(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproj\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/alpha", PLAIN)
    myproj = _pkg(
        tmp_path,
        "cmd/myproj",
        'package main\nimport "github.com/acme/myproj/internal/server"\nfunc main() { server.Start() }\n',
    )
    assert _go_pkg_score(myproj, "github.com/acme/myproj") == 4
    assert _go_main_target(tmp_path) == "./cmd/myproj"


def test_plain_fmt_myproj_loses_to_direct_http_server(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproj\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/myproj", PLAIN)
    _pkg(tmp_path, "cmd/server", HTTP)
    assert _go_main_target(tmp_path) == "./cmd/server"


def test_non_server_penalty_still_applies_with_local_server_import(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproj\n", encoding="utf-8")
    cli_pkg = _pkg(
        tmp_path,
        "cmd/myproj-cli",
        'package main\nimport "github.com/acme/myproj/internal/server"\nfunc main() { server.Start() }\n',
    )
    assert _go_pkg_score(cli_pkg, "github.com/acme/myproj") == 1


def test_direct_http_and_local_server_import_not_stacked(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproj\n", encoding="utf-8")
    both = _pkg(
        tmp_path,
        "cmd/myproj",
        'package main\nimport (\n\t"net/http"\n\t"github.com/acme/myproj/internal/server"\n)\nfunc main() { _ = http.ErrBodyNotAllowed; server.Start() }\n',
    )
    assert _go_pkg_score(both, "github.com/acme/myproj") == 4


def test_third_party_and_comment_server_imports_not_counted(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproj\n", encoding="utf-8")
    pkg = _pkg(
        tmp_path,
        "cmd/myproj",
        (
            "package main\n"
            "// import \"github.com/acme/myproj/internal/server\"\n"
            "import (\n"
            "\t// \"github.com/acme/myproj/pkg/webhooks\"\n"
            "\t/* \"github.com/acme/myproj/pkg/apiserver\" */\n"
            "\t\"sigs.k8s.io/controller-runtime/pkg/metrics/server\"\n"
            ")\n"
            "func main() { _ = server.Options{} }\n"
        ),
    )
    assert _go_pkg_score(pkg, "github.com/acme/myproj") == 0


def test_malformed_or_unreadable_go_file_does_not_crash(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproj\n", encoding="utf-8")
    broken = tmp_path / "cmd/broken"
    broken.mkdir(parents=True)
    (broken / "main.go").write_bytes(b"\xff\xfe\x00\x00\x80\x81import ( broken\n")
    assert _go_pkg_score(broken, "github.com/acme/myproj") == 0

    orig_open = Path.open

    def _boom(self, *args, **kwargs):
        if self.name == "unreadable.go":
            raise OSError("permission denied")
        return orig_open(self, *args, **kwargs)

    (broken / "unreadable.go").write_text("package main\n", encoding="utf-8")
    monkeypatch.setattr(Path, "open", _boom)
    assert _go_pkg_score(broken, "github.com/acme/myproj") == 0
