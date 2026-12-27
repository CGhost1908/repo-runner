from backend.services.polyglot import _go_main_target, _go_module_short_name

HTTP = 'package main\nimport "net/http"\nfunc main() { http.ListenAndServe(":8080", nil) }\n'
PLAIN = "package main\nfunc main() {}\n"


def _pkg(root, rel, code=HTTP):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.go").write_text(code, encoding="utf-8")


def test_prefers_cmd_matching_gomod_module_on_tie(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproxy\n\ngo 1.22\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/alpha-worker")
    _pkg(tmp_path, "cmd/myproxy")
    assert _go_main_target(tmp_path) == "./cmd/myproxy"


def test_strips_major_version_suffix_from_module(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproxy/v2\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/alpha-worker")
    _pkg(tmp_path, "cmd/myproxy")
    assert _go_main_target(tmp_path) == "./cmd/myproxy"


def test_falls_back_to_repo_dir_name_when_no_gomod(tmp_path):
    repo = tmp_path / "myproxy"
    repo.mkdir()
    _pkg(repo, "cmd/alpha-worker")
    _pkg(repo, "cmd/myproxy")
    assert _go_main_target(repo) == "./cmd/myproxy"


def test_higher_server_score_always_beats_module_match(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproxy\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/server")
    _pkg(tmp_path, "cmd/myproxy")
    assert _go_main_target(tmp_path) == "./cmd/server"


def test_non_server_cmd_not_preferred_even_when_matching_module(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/myproxy-cli\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/alpha-cli", PLAIN)
    _pkg(tmp_path, "cmd/myproxy-cli", PLAIN)
    assert _go_main_target(tmp_path) == "./cmd/alpha-cli"


def test_alphabetical_order_preserved_when_no_module_match(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/acme/other\n", encoding="utf-8")
    _pkg(tmp_path, "cmd/zeta")
    _pkg(tmp_path, "cmd/alpha")
    assert _go_main_target(tmp_path) == "./cmd/alpha"


def test_empty_or_malformed_gomod_does_not_crash(tmp_path):
    repo = tmp_path / "myproxy"
    repo.mkdir()
    (repo / "go.mod").write_bytes(b"\xff\xfe\x00\x00module   \n")
    _pkg(repo, "cmd/alpha-worker")
    _pkg(repo, "cmd/myproxy")
    assert _go_module_short_name(repo) == "myproxy"
    assert _go_main_target(repo) == "./cmd/myproxy"

    (repo / "go.mod").write_text("", encoding="utf-8")
    assert _go_main_target(repo) == "./cmd/myproxy"
