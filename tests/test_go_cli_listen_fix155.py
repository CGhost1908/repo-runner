"""Fix #155: kullanim metnini basip cikan Go araclari. CLI karari secilen main paketi ve yerel paketleri uzerinden verilir;
yalniz gercek dinleme cagrilari sunucu sinyalidir. Ag/Docker/canli calistirma yok."""
from backend.services import polyglot

MOD = "module github.com/x/tool\n\ngo 1.22\n"
GIN_MOD = MOD + "\nrequire github.com/gin-gonic/gin v1.9.1\n"
FLAG_MAIN = 'package main\n\nimport "flag"\n\nfunc main() { flag.Parse() }\n'


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _repo(root, mod, files):
    _w(root, "go.mod", mod)
    for rel, text in files.items():
        _w(root, rel, text)
    return root


def _analyze(root, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda cmd: "/usr/bin/go" if cmd == "go" else None)
    return polyglot.analyze_polyglot(root, 8000, ["go.mod"], [])


def _is_cli(root):
    return polyglot._go_cli_reason(root) is not None


# ---- olumlu: CLI / kod uretici -------------------------------------------------------------------------------

def test_flag_only_tool_with_web_framework_in_gomod_is_cli(tmp_path, monkeypatch):
    # go.mod'da gin var (kod uretici sablon bagimliligi) ama main paketi dinlemiyor
    _repo(tmp_path, GIN_MOD, {"main.go": FLAG_MAIN})
    info = _analyze(tmp_path, monkeypatch)
    assert info.framework == "cli" and info.run_command is None
    assert any("Fix #155" in f for f in info.detected_files)


def test_os_args_main_with_local_cli_package_is_cli(tmp_path):
    # mockzilla-codegen: main yerel pkg/cli'yi cagirir, README'de net/http sablonlari var
    _repo(tmp_path, MOD, {
        "cmd/tool/main.go": 'package main\n\nimport (\n\t"os"\n\n\t"github.com/x/tool/pkg/cli"\n)\n\nfunc main() { cli.Run(os.Args[1:]) }\n',
        "pkg/cli/cli.go": 'package cli\n\nimport "flag"\n\nfunc Run(a []string) { _ = flag.NewFlagSet("gen", 0) }\n',
        "pkg/client/c.go": 'package client\n\nimport "net/http"\n\nfunc Get() { http.ListenAndServe(":1", nil) }\n',  # main'e baglanmiyor
    })
    assert _is_cli(tmp_path)


def test_kingpin_tool_with_gin_in_gomod_is_cli(tmp_path):
    # mikkeloscar/gin-swagger: kingpin + gin yalniz uretilen kod icin bagimlilik
    _repo(tmp_path, GIN_MOD, {"main.go": 'package main\n\nimport "github.com/alecthomas/kingpin/v2"\n\nfunc main() { kingpin.Parse() }\n'})
    assert _is_cli(tmp_path)


def test_cobra_generator_with_echo_in_gomod_is_cli(tmp_path):
    _repo(tmp_path, MOD + "\nrequire (\n\tgithub.com/spf13/cobra v1.8.0\n\tgithub.com/labstack/echo/v4 v4.11.0\n)\n", {
        "cmd/gen-cli/main.go": 'package main\n\nimport "github.com/x/tool/cmd/gen-cli/generator"\n\nfunc main() { generator.New().Execute() }\n',
        "cmd/gen-cli/generator/g.go": 'package generator\n\nimport "github.com/spf13/cobra"\n\nfunc New() *cobra.Command {\n\treturn &cobra.Command{Use: "gen", Run: func(c *cobra.Command, a []string) { c.Run(c, a) }}\n}\n',
    })
    assert _is_cli(tmp_path)


def test_cobra_run_field_and_cmd_run_are_not_server_signals(tmp_path):
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nimport "github.com/spf13/cobra"\n\nfunc main() {\n\troot := &cobra.Command{Use: "x", Run: func(c *cobra.Command, a []string) {}}\n\troot.Run(root, nil)\n\t_ = root.Start\n}\n'})
    assert _is_cli(tmp_path)


def test_listen_and_serve_in_comment_or_template_string_is_ignored(tmp_path):
    _repo(tmp_path, GIN_MOD, {"main.go": (
        'package main\n\nimport "flag"\n\n// Generated code calls http.ListenAndServe(":8080", nil)\n/* net.Listen("tcp", ":1") */\n'
        'const tpl = `package main\nfunc main() { http.ListenAndServe(":80", nil); r := gin.Default(); r.Run() }`\n'
        'func main() { flag.Parse(); _ = "grpc.NewServer()" }\n')})
    assert _is_cli(tmp_path)


def test_listen_only_in_test_file_unlinked_dir_or_submodule_is_ignored(tmp_path):
    _repo(tmp_path, GIN_MOD, {
        "main.go": FLAG_MAIN,
        "main_test.go": 'package main\n\nimport "net/http"\n\nfunc TestX() { http.ListenAndServe(":1", nil) }\n',
        "_example/server.go": 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":1", nil) }\n',
        "examples/sub/go.mod": "module example.com/ex\n",
        "examples/sub/main.go": 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":1", nil) }\n',
        "other/ignored.go": '//go:build ignore\n\npackage main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":1", nil) }\n',
    })
    assert _is_cli(tmp_path)


def test_http_client_use_only_is_cli(tmp_path):
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nimport (\n\t"flag"\n\t"net/http"\n)\n\nfunc main() { flag.Parse(); http.Get("http://x") }\n'})
    assert _is_cli(tmp_path)


# ---- olumsuz: sunucu kalir -----------------------------------------------------------------------------------

def test_root_main_go_server_stays_server(tmp_path, monkeypatch):
    _repo(tmp_path, GIN_MOD, {"main.go": 'package main\n\nimport (\n\t"flag"\n\t"net/http"\n)\n\nfunc main() { flag.Parse(); http.ListenAndServe(":8080", nil) }\n'})
    assert not _is_cli(tmp_path)
    assert _analyze(tmp_path, monkeypatch).framework == "go"


def test_cmd_server_stays_server(tmp_path):
    _repo(tmp_path, MOD, {"cmd/server/main.go": 'package main\n\nimport (\n\t"flag"\n\t"net"\n)\n\nfunc main() { flag.Parse(); net.Listen("tcp", ":1") }\n'})
    assert not _is_cli(tmp_path)


def test_server_in_non_main_named_file_stays_server(tmp_path):
    _repo(tmp_path, MOD, {"app.go": 'package main\n\nimport (\n\t"flag"\n\t"net/http"\n)\n\nfunc main() { flag.Parse(); srv := &http.Server{}; srv.ListenAndServe() }\n'})
    assert not _is_cli(tmp_path)


def test_serve_subcommand_stays_server(tmp_path):
    # go.mod'da web catisi var (Fix #59 kurali devre disi); serve alt komutu yeni kurali da engeller
    _repo(tmp_path, GIN_MOD + "\nrequire github.com/spf13/cobra v1.8.0\n", {
        "main.go": 'package main\n\nimport "github.com/x/tool/cmd"\n\nfunc main() { cmd.Execute() }\n',
        "cmd/root.go": 'package cmd\n\nimport "github.com/spf13/cobra"\n\nfunc Execute() { c := &cobra.Command{Use: "serve [flags]"}; _ = c }\n',
    })
    assert not _is_cli(tmp_path)


def test_switch_case_and_kong_serve_stay_server(tmp_path):
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nimport "os"\n\nfunc main() { switch os.Args[1] { case "serve": run() } }\n'})
    assert not _is_cli(tmp_path)
    kong = tmp_path / "k"
    _repo(kong, MOD, {"main.go": 'package main\n\nimport "github.com/alecthomas/kong"\n\nvar CLI struct {\n\tServe ServeCmd `cmd:""`\n}\n\nfunc main() { kong.Parse(&CLI) }\n'})
    assert not _is_cli(kong)


def test_listen_in_transitive_local_package_stays_server(tmp_path):
    _repo(tmp_path, MOD, {
        "main.go": 'package main\n\nimport (\n\t"flag"\n\n\t"github.com/x/tool/internal/app"\n)\n\nfunc main() { flag.Parse(); app.Run() }\n',
        "internal/app/app.go": 'package app\n\nimport "github.com/x/tool/internal/web"\n\nfunc Run() { web.Up() }\n',
        "internal/web/web.go": 'package web\n\nimport "net/http"\n\nfunc Up() { http.ListenAndServe(":1", nil) }\n',
    })
    assert not _is_cli(tmp_path)


def test_framework_run_call_stays_server(tmp_path):
    _repo(tmp_path, GIN_MOD, {
        "main.go": 'package main\n\nimport (\n\t"flag"\n\n\t"github.com/x/tool/router"\n)\n\nfunc main() { flag.Parse(); r := router.New(); r.Run(":8080") }\n',
        "router/r.go": 'package router\n\nimport "github.com/gin-gonic/gin"\n\nfunc New() *gin.Engine { return gin.Default() }\n',
    })
    assert not _is_cli(tmp_path)


def test_grpc_new_server_and_fiber_listen_stay_server(tmp_path):
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nimport (\n\t"flag"\n\t"google.golang.org/grpc"\n)\n\nfunc main() { flag.Parse(); _ = grpc.NewServer() }\n'})
    assert not _is_cli(tmp_path)
    fib = tmp_path / "f"
    _repo(fib, MOD, {"main.go": 'package main\n\nimport (\n\t"flag"\n\t"github.com/gofiber/fiber/v2"\n)\n\nfunc main() { flag.Parse(); fiber.New().Listen(":3000") }\n'})
    assert not _is_cli(fib)


def test_dockerfile_expose_or_serve_cmd_stays_server(tmp_path):
    _repo(tmp_path, GIN_MOD, {"main.go": FLAG_MAIN, "Dockerfile": "FROM golang:1\nEXPOSE 8080\n"})
    assert not _is_cli(tmp_path)
    cmd = tmp_path / "c"
    _repo(cmd, GIN_MOD, {"main.go": FLAG_MAIN, "Dockerfile": 'FROM golang:1\nCMD ["/app/tool", "serve"]\n'})
    assert not _is_cli(cmd)


def test_unresolvable_local_import_keeps_todays_result(tmp_path):
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nimport (\n\t"flag"\n\n\t"github.com/x/tool/missing"\n)\n\nfunc main() { flag.Parse(); missing.Run() }\n'})
    assert not _is_cli(tmp_path)


def test_import_from_nested_module_keeps_todays_result(tmp_path):
    _repo(tmp_path, MOD, {
        "main.go": 'package main\n\nimport (\n\t"flag"\n\n\t"github.com/x/tool/sub"\n)\n\nfunc main() { flag.Parse(); sub.Run() }\n',
        "sub/go.mod": "module github.com/x/tool/sub\n",
        "sub/s.go": 'package sub\n\nfunc Run() {}\n',
    })
    assert not _is_cli(tmp_path)


def test_external_server_package_keeps_todays_result(tmp_path):
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nimport (\n\t"flag"\n\n\t"github.com/acme/framework/server"\n)\n\nfunc main() { flag.Parse(); server.Main() }\n'})
    assert not _is_cli(tmp_path)


def test_no_cli_evidence_keeps_todays_result(tmp_path):
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nfunc main() { work() }\n'})
    assert not _is_cli(tmp_path)


def test_scan_limit_keeps_todays_result(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot, "_GO_MAX_FILES", 2)
    _repo(tmp_path, MOD, {"main.go": FLAG_MAIN, "a/a.go": "package a\n", "b/b.go": "package b\n", "c/c.go": "package c\n"})
    assert not _is_cli(tmp_path)


def test_closure_size_limit_keeps_todays_result(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot, "_GO_CLOSURE_MAX_BYTES", 10)
    _repo(tmp_path, MOD, {"main.go": FLAG_MAIN})
    assert not _is_cli(tmp_path)


def test_legacy_fix59_cobra_cli_still_cli_without_main_scan(tmp_path):
    _repo(tmp_path, MOD + "\nrequire github.com/spf13/cobra v1.8.0\n", {"main.go": 'package main\nfunc main() {}\n'})
    assert _is_cli(tmp_path)  # go.mod'daki CLI catisi kurali (Fix #59) degismedi


def test_dep_repo_without_go_mod_is_untouched(tmp_path):
    _w(tmp_path, "Gopkg.toml", "")
    _w(tmp_path, "main.go", FLAG_MAIN)
    assert polyglot._go_cli_reason(tmp_path) is None


def test_import_lines_inside_raw_string_templates_are_not_imports(tmp_path):
    # abdussamadbello/echonext: sablon dizgelerinde `import "github.com/labstack/echo/v5"` gecer
    _repo(tmp_path, MOD + "\nrequire github.com/spf13/cobra v1.8.0\ngithub.com/labstack/echo/v5 v5.3.1\n", {"main.go": (
        'package main\n\nimport (\n\t"os"\n\n\t"github.com/spf13/cobra"\n)\n\n'
        'const tpl = `package main\n\nimport "github.com/labstack/echo/v5"\n\nfunc main() { e := echo.New(); e.Start(":8080") }`\n\n'
        'func main() { _ = os.Args; _ = cobra.Command{} }\n')})
    assert _is_cli(tmp_path)


def test_generator_option_named_server_is_not_a_subcommand(tmp_path):
    # mockzilla-codegen: `Name: "server"` bir sablon bolumu adi, alt komut degil
    _repo(tmp_path, MOD, {"main.go": 'package main\n\nimport "flag"\n\nvar sections = []struct{ Name string }{{Name: "server"}}\n\nfunc main() { flag.Parse(); _ = sections }\n'})
    assert _is_cli(tmp_path)


def test_urfave_cli_named_serve_command_stays_server(tmp_path):
    _repo(tmp_path, GIN_MOD, {"main.go": 'package main\n\nimport "github.com/urfave/cli/v2"\n\nfunc main() { _ = cli.Command{Name: "serve"} }\n'})
    assert not _is_cli(tmp_path)
