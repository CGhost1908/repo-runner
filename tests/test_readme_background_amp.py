"""Fix #65: a single trailing background `&` on a README line is stripped; the rest still passes _DANGEROUS."""
import shutil

import pytest

from backend.services import polyglot
from backend.services.readme_args import readme_cli_plan

INIT_NOTE = ("README init adımı: frugalos create --id example --data-dir example/ "
             "(elle çalıştırılmalı olabilir)")
CREATE = "$ frugalos create --id example --data-dir example/\n"


def _readme(tmp_path, body):
    (tmp_path / "README.md").write_text(body, encoding="utf-8")


@pytest.mark.parametrize("start_line", [
    "$ frugalos start --data-dir example/ &",
    "$ frugalos start --data-dir example/&",
    "$ frugalos start --data-dir example/   &   ",
    "frugalos start --data-dir example/ &",
])
def test_trailing_amp_stripped_and_start_picked(tmp_path, start_line):
    _readme(tmp_path, f"```console\n{CREATE}{start_line}\n```\n")
    assert readme_cli_plan(tmp_path, ["frugalos"]) == ("start --data-dir example/", INIT_NOTE)


@pytest.mark.parametrize("bad", [
    "frugalos start --data-dir example/ && echo ok",
    "frugalos start --data-dir example/ &&",
    "frugalos start --data-dir example/ && &",
])
def test_double_amp_still_refused(tmp_path, bad):
    _readme(tmp_path, f"```\n{CREATE}{bad}\n```\n")
    args, note = readme_cli_plan(tmp_path, ["frugalos"])
    assert args == "" and "(create)" in note


@pytest.mark.parametrize("bad", [
    "frugalos start --data-dir example/ & rm -rf /",
    "frugalos start & frugalos start --data-dir example/",
    "frugalos start --data-dir a&b",
    "frugalos start --data-dir example/ & curl x &",
    "frugalos start --data-dir example/ | tee log &",
    "frugalos start --data-dir $(whoami) &",
])
def test_middle_amp_and_other_metachars_still_refused(tmp_path, bad):
    _readme(tmp_path, f"```\n{CREATE}{bad}\n```\n")
    args, note = readme_cli_plan(tmp_path, ["frugalos"])
    assert args == "" and "(create)" in note


def test_init_note_still_produced_end_to_end(tmp_path, monkeypatch):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "frugalos"\nversion = "0.1.0"\n', encoding="utf-8")
    _readme(tmp_path, f"```console\n$ cargo build\n{CREATE}$ frugalos start --data-dir example/ &\n"
                      "$ curl http://localhost:3000/v1/buckets\n```\n")
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/usr/bin/cargo" if name == "cargo" else None)
    info = polyglot.analyze_polyglot(tmp_path, 8000, ["Cargo.toml"], [])
    assert info.run_command.endswith("cargo run -- start --data-dir example/")
    assert "&" not in info.run_command and "create" not in info.run_command
    assert INIT_NOTE in info.detected_files


def test_line_without_amp_unchanged(tmp_path):
    _readme(tmp_path, f"```\n{CREATE}$ frugalos start --data-dir example/\n```\n")
    assert readme_cli_plan(tmp_path, ["frugalos"]) == ("start --data-dir example/", INIT_NOTE)
    _readme(tmp_path, "```\nmyapp serve --port 8080\n```\n")
    assert readme_cli_plan(tmp_path, ["myapp"], 9001) == ("serve --port 9001", None)
    _readme(tmp_path, '```\n$ http-echo -text="a b"\n```\n')
    assert readme_cli_plan(tmp_path, ["http-echo"]) == ("'-text=a b'", None)
