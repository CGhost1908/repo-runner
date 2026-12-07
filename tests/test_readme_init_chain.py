"""Fix #52: README init command + later server command -> run uses the server args, init goes into a note."""
import shutil

from backend.services import polyglot
from backend.services.readme_args import init_server_chain, readme_cli_args, readme_cli_plan

INIT_NOTE = "README init adımı: frugalos create --id a --data-dir d (elle çalıştırılmalı olabilir)"


def _readme(tmp_path, body):
    (tmp_path / "README.md").write_text(body, encoding="utf-8")


def test_frugalos_create_then_start(tmp_path):
    _readme(tmp_path, "```console\n$ frugalos create --id a --data-dir d\n$ frugalos start --data-dir d\n```\n")
    assert readme_cli_plan(tmp_path, ["frugalos"]) == ("start --data-dir d", INIT_NOTE)


def test_reversed_order(tmp_path):
    _readme(tmp_path, "```\nfrugalos start --data-dir d\nfrugalos create --id a --data-dir d\n```\n")
    assert readme_cli_plan(tmp_path, ["frugalos"]) == ("start --data-dir d", INIT_NOTE)


def test_init_only_keeps_setup_only_behaviour(tmp_path):
    _readme(tmp_path, "```\nfrugalos init\n```\n")
    args, note = readme_cli_plan(tmp_path, ["frugalos"])
    assert args == ""
    assert note == "README yalnız kurulum alt komutu gösteriyor (init); çalıştırma argümanı eklenmedi"


def test_lone_serve_unchanged(tmp_path):
    _readme(tmp_path, "```\nmyapp serve --port 8080\n```\n")
    assert readme_cli_plan(tmp_path, ["myapp"]) == ("serve --port 8080", None)
    assert readme_cli_plan(tmp_path, ["myapp"], 9001) == ("serve --port 9001", None)


def test_lone_run_unchanged(tmp_path):
    _readme(tmp_path, "```\nmyapp run\n```\n")
    assert readme_cli_plan(tmp_path, ["myapp"]) == ("run", None)


def test_metacharacter_lines_are_refused(tmp_path):
    _readme(tmp_path, "```\nfrugalos create --id a; rm -rf /\nfrugalos init `whoami`\n"
                      "frugalos create --id a && echo x\nfrugalos start --data-dir d\n```\n")
    assert readme_cli_plan(tmp_path, ["frugalos"]) == ("start --data-dir d", None)
    _readme(tmp_path, "```\nfrugalos create --id a --data-dir d\nfrugalos start --data-dir d | tee log\n```\n")
    args, note = readme_cli_plan(tmp_path, ["frugalos"])
    assert args == "" and "(create)" in note and "tee" not in note


def test_http_echo_regression(tmp_path):
    _readme(tmp_path, "```\n$ http-echo -text=hello\n```\n")
    assert readme_cli_plan(tmp_path, ["http-echo"]) == ("-text=hello", None)
    assert readme_cli_args(tmp_path, ["http-echo"], port=8123) == "-text=hello"


def test_chain_requires_same_binary():
    assert init_server_chain([("a", ["create"]), ("b", ["start"])]) is None
    assert init_server_chain([("a", ["create", "--x"]), ("a", ["up"])]) == (["up"], "a create --x")
    assert init_server_chain([("a", [])]) is None


def test_frugalos_like_analyze_polyglot_note(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "frugalos"\nversion = "0.1.0"\n', encoding="utf-8")
    _readme(tmp_path, "```\n$ frugalos create --id a --data-dir d\n$ frugalos start --data-dir d\n```\n")
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/usr/bin/cargo" if name == "cargo" else None)
    info = polyglot.analyze_polyglot(tmp_path, 8000, ["Cargo.toml"], [])
    assert info.run_command.endswith("cargo run -- start --data-dir d")
    assert "create" not in info.run_command
    assert INIT_NOTE in info.detected_files
    assert info.install_command in (None, "cargo build")
