"""Fix #469: pyproject betiginin kaynaginda `start` yoksa `<betik> start` uretilmez (django-bolt cli.py gercek icerik)."""
from backend.services.console_script_start import has_start_command
from backend.services.detector import StackDetector

CLI = '''from __future__ import annotations

import importlib.metadata

import click


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
def main():
    """Django-Bolt command line interface."""


@main.command()
def version():
    """Show Django-Bolt version."""
    click.echo(f"Django-Bolt version: {importlib.metadata.version('django-bolt')}")
'''


def _repo(tmp_path, cli, **extra):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "django-bolt"\ndependencies = ["django>=4.2"]\n\n'
        '[project.scripts]\ndjango-bolt = "django_bolt.cli:main"\n', encoding="utf-8")
    pkg = tmp_path / "python" / "django_bolt"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "cli.py").write_text(cli, encoding="utf-8")
    for name, text in extra.items():
        (pkg / f"{name}.py").write_text(text, encoding="utf-8")
    return tmp_path


def test_django_bolt_has_no_invented_start(tmp_path):
    info = StackDetector().analyze(_repo(tmp_path, CLI), port=8000)
    assert "start" not in (info.run_command or "")


def test_start_defined_in_the_module_or_an_imported_one_is_kept(tmp_path):
    repo = _repo(tmp_path, "from .commands import server\n", commands="def start():\n    pass\n")
    assert has_start_command(repo, "django-bolt")
    assert StackDetector().analyze(repo, port=8000).run_command == "django-bolt start"


def test_unknown_module_keeps_the_old_behaviour(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project.scripts]\nx = "elsewhere.cli:main"\n', encoding="utf-8")
    assert has_start_command(tmp_path, "x") and has_start_command(tmp_path, "yok")
