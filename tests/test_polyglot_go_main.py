from backend.services.polyglot import _go_main_target

CLI = 'package main\nimport ("flag";"fmt")\nfunc main() { flag.Usage = func() { fmt.Println("usage") }; flag.Parse() }\n'
GRPC = 'package main\nimport ("net";"google.golang.org/grpc")\nfunc main() { l, _ := net.Listen("tcp", ":8080"); s := grpc.NewServer(); s.Serve(l) }\n'


def _pkg(root, rel, code):
    d = root / rel
    d.mkdir(parents=True)
    (d / "main.go").write_text(code, encoding="utf-8")


def test_picks_server_over_cli_and_generic(tmp_path):
    _pkg(tmp_path, "cmd/charonctl", CLI)
    _pkg(tmp_path, "cmd/charond", GRPC)
    _pkg(tmp_path, "cmd/charong", "package main\nfunc main() {}\n")
    assert _go_main_target(tmp_path) == "./cmd/charond"


def test_single_cmd(tmp_path):
    _pkg(tmp_path, "cmd/only", CLI)
    assert _go_main_target(tmp_path) == "./cmd/only"


def test_root_main_wins(tmp_path):
    (tmp_path / "main.go").write_text(CLI, encoding="utf-8")
    _pkg(tmp_path, "cmd/charond", GRPC)
    assert _go_main_target(tmp_path) == "."


def test_all_cli_alphabetical_first(tmp_path):
    _pkg(tmp_path, "cmd/zeta", CLI)
    _pkg(tmp_path, "cmd/alpha", CLI)
    assert _go_main_target(tmp_path) == "./cmd/alpha"
