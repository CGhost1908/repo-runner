"""Fix #42: when a README shows the same binary several times, the server subcommand wins over one-shot ones."""
import shutil

import pytest

from backend.services import polyglot
from backend.services.readme_args import readme_cli_args, readme_cli_plan

NOTE_PREFIX = "README yalnız kurulum alt komutu gösteriyor"


def _readme(tmp_path, body):
    (tmp_path / "README.md").write_text(body, encoding="utf-8")


def test_create_then_start_picks_start(tmp_path):
    _readme(tmp_path, "```\n$ x create --id a --data-dir d/\n$ x start --data-dir d/\n```\n")
    assert readme_cli_args(tmp_path, ["x"]) == "start --data-dir d/"


def test_start_first_still_start(tmp_path):
    _readme(tmp_path, "```\nx start --data-dir d/\nx create --id a --data-dir d/\n```\n")
    assert readme_cli_args(tmp_path, ["x"]) == "start --data-dir d/"


def test_server_beats_flags_only(tmp_path):
    _readme(tmp_path, "```\nx --verbose\nx serve --port 80\n```\n")
    assert readme_cli_args(tmp_path, ["x"], port=9000) == "serve --port 9000"


def test_only_init_gives_no_args_and_note(tmp_path):
    _readme(tmp_path, "```\nx init\n```\n")
    args, note = readme_cli_plan(tmp_path, ["x"])
    assert args == ""
    assert note == f"{NOTE_PREFIX} (init); çalıştırma argümanı eklenmedi"
    assert readme_cli_args(tmp_path, ["x"]) == ""


def test_flags_only_unchanged(tmp_path):
    _readme(tmp_path, '```\n$ http-echo -text="hello world"\n$ http-echo -text=second\n```\n')
    assert readme_cli_plan(tmp_path, ["http-echo"]) == ("'-text=hello world'", None)


@pytest.mark.parametrize("sub", ["help", "version", "completion"])
def test_help_version_never_chosen(tmp_path, sub):
    _readme(tmp_path, f"```\nx {sub}\nx --flag\n```\n")
    assert readme_cli_args(tmp_path, ["x"]) == "--flag"
    _readme(tmp_path, f"```\nx {sub}\n```\n")
    args, note = readme_cli_plan(tmp_path, ["x"])
    assert args == "" and note and f"({sub})" in note


FRUGALOS_README = """# frugalos

```console
$ cargo build
$ frugalos create --id example --data-dir example/
$ frugalos start --data-dir example/
```
"""


def _frugalos_like(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "frugalos"\nversion = "0.1.0"\n\n[workspace]\nmembers = []\n', encoding="utf-8")
    _readme(tmp_path, FRUGALOS_README)


def _cargo_only(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: "/usr/bin/cargo" if name == "cargo" else None)


def test_frugalos_like_run_command_uses_start(tmp_path, monkeypatch):
    _frugalos_like(tmp_path)
    _cargo_only(monkeypatch)
    info = polyglot.analyze_polyglot(tmp_path, 8000, ["Cargo.toml"], [])
    run = info.run_command
    assert "start" in run and "create" not in run
    assert run.endswith("cargo run -- start --data-dir example/")
    assert not any(NOTE_PREFIX in f for f in info.detected_files)


def test_real_frugalos_start_with_ampersand_is_filtered(tmp_path):
    # The real frugalos README has `frugalos start ... &`; Fix #65 strips the single trailing background `&`,
    # so `start` is picked and `create` goes into the Fix #52 init note (was: no args + setup-only note).
    _readme(tmp_path, "```\n$ frugalos create --id example --data-dir example/\n"
                      "$ frugalos start --data-dir example/ &\n```\n")
    args, note = readme_cli_plan(tmp_path, ["frugalos"])
    assert args == "start --data-dir example/" and "frugalos create" in note


def test_frugalos_like_setup_only_note_in_detected_files(tmp_path, monkeypatch):
    _frugalos_like(tmp_path)
    _readme(tmp_path, "```\n$ frugalos create --id example --data-dir example/\n```\n")
    _cargo_only(monkeypatch)
    info = polyglot.analyze_polyglot(tmp_path, 8000, ["Cargo.toml"], [])
    assert "create" not in info.run_command and " -- " not in info.run_command
    assert f"{NOTE_PREFIX} (create); çalıştırma argümanı eklenmedi" in info.detected_files


@pytest.mark.parametrize("flag", ["--version", "-V", "--help", "-h"])
def test_info_flag_never_chosen_fix300(tmp_path, flag):
    """Fix #300: `bin --version` listed first must not become the start args; no-arg run / a real flag line wins."""
    _readme(tmp_path, f"```\nx {flag}\nx --port 80\n```\n")
    assert readme_cli_args(tmp_path, ["x"], port=9000) == "--port 9000"
    _readme(tmp_path, f"```\nx {flag}\n```\n")
    args, note = readme_cli_plan(tmp_path, ["x"])
    assert args == "" and note and f"({flag})" in note


def test_info_flag_with_other_args_unchanged_fix300(tmp_path):
    """A flags-only line that merely contains --help among other args keeps rank 1 (behavior unchanged)."""
    _readme(tmp_path, "```\nx --config a.toml --help\n```\n")
    assert readme_cli_args(tmp_path, ["x"]) == "--config a.toml --help"
