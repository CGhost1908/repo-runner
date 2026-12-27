from pathlib import Path

import pytest

from backend.services.polyglot import _plan
from backend.services.readme_args import binary_names, diagnose_early_exit, readme_cli_args

ECHO_README = """# http-echo

```
$ http-echo -text="hello world"
```
"""


def _readme(tmp_path, body):
    (tmp_path / "README.md").write_text(body, encoding="utf-8")


def test_extracts_quoted_text_arg(tmp_path):
    _readme(tmp_path, ECHO_README)
    args = readme_cli_args(tmp_path, ["http-echo"])
    assert args == "'-text=hello world'"
    import shlex
    assert shlex.split(args) == ["-text=hello world"]


def test_unprefixed_and_indented_blocks(tmp_path):
    _readme(tmp_path, "Run:\n\n    http-echo -text=hi\n")
    assert readme_cli_args(tmp_path, ["http-echo"]) == "-text=hi"
    _readme(tmp_path, "```sh\nhttp-echo -text=yo\n```\n")
    assert readme_cli_args(tmp_path, ["http-echo"]) == "-text=yo"


def test_listen_flag_rewritten_to_assigned_port(tmp_path):
    _readme(tmp_path, "```\n$ http-echo -listen=:5678 -text=hi\n```\n")
    assert readme_cli_args(tmp_path, ["http-echo"], port=8123) == "-listen=:8123 -text=hi"
    assert readme_cli_args(tmp_path, ["http-echo"]) == "-listen=:5678 -text=hi"


def test_spaced_port_flags(tmp_path):
    _readme(tmp_path, "```\nhttp-echo -listen :5678\n```\n")
    assert readme_cli_args(tmp_path, ["http-echo"], port=9000) == "-listen :9000"
    _readme(tmp_path, "```\nhttp-echo --port 80 -p=81\n```\n")
    assert readme_cli_args(tmp_path, ["http-echo"], port=9000) == "--port 9000 -p=9000"


@pytest.mark.parametrize("bad", [
    "http-echo -text=a; rm -rf /",
    "http-echo -text=a | sh",
    "http-echo -text=a > out",
    "http-echo -text=$(id)",
    "http-echo -text=`id`",
    "http-echo -text=<your text>",
    "http-echo -text=<text>",
    "http-echo -text=a & b",
])
def test_dangerous_lines_rejected(tmp_path, bad):
    _readme(tmp_path, f"```\n{bad}\n```\n")
    assert readme_cli_args(tmp_path, ["http-echo"]) == ""


def test_dangerous_line_skipped_for_next(tmp_path):
    _readme(tmp_path, "```\nhttp-echo -text=a; evil\nhttp-echo -text=ok\n```\n")
    assert readme_cli_args(tmp_path, ["http-echo"]) == "-text=ok"


def test_no_readme_returns_empty(tmp_path):
    assert readme_cli_args(tmp_path, ["http-echo"]) == ""


def test_binary_names(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/hashicorp/http-echo\n\ngo 1.20\n")
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "pkg"\n[[bin]]\nname = "tool"\n')
    names = binary_names(tmp_path)
    assert {tmp_path.name, "http-echo", "pkg", "tool"} <= set(names)


def test_go_plan_appends_args(tmp_path):
    (tmp_path / "go.mod").write_text("module github.com/hashicorp/http-echo\n")
    (tmp_path / "main.go").write_text("package main\nfunc main(){}\n")
    base = _plan(tmp_path, 8000)["run"]
    _readme(tmp_path, ECHO_README)
    run = _plan(tmp_path, 8000)["run"]
    assert run == base + " '-text=hello world'"


def test_cargo_plan_appends_args(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "http-echo"\n')
    base = _plan(tmp_path, 8000)["run"]
    _readme(tmp_path, ECHO_README)
    run = _plan(tmp_path, 8000)["run"]
    assert run == base + " -- '-text=hello world'"


def test_plans_unchanged_without_example(tmp_path):
    (tmp_path / "go.mod").write_text("module example.com/x\n")
    (tmp_path / "main.go").write_text("package main\nfunc main(){}\n")
    before = _plan(tmp_path, 8000)["run"]
    _readme(tmp_path, "# x\n\nNo examples here.\n")
    assert _plan(tmp_path, 8000)["run"] == before
    assert "--" not in before


@pytest.mark.parametrize("out", [
    "Missing -text option or ECHO_TEXT env var!",
    "error: the required flag --name was not set",
    "Usage: tool [OPTIONS]",
    "flag provided but not defined: -x",
    "MISSING --foo OPTION",
])
def test_diagnose_patterns(out):
    hint = diagnose_early_exit(out)
    assert hint and "zorunlu" in hint and "required argument" in hint


def test_diagnose_unrelated_is_none():
    assert diagnose_early_exit("panic: nil pointer dereference") is None
    assert diagnose_early_exit("") is None
