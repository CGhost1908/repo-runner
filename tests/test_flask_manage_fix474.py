"""Fix #474: Django olmayan manage.py icin Click grubundaki sunucu komutu (opendatateam/udata gercek dosyalari)."""
from backend.services.detector import StackDetector

MANAGE = ('import os\n\nfrom udata.commands import cli\n\nif __name__ == "__main__":\n'
          '    os.environ["FLASK_DEBUG"] = "true"\n    cli(settings="udata.settings.Debug")\n')
SERVE = ('import click\nfrom udata.commands import cli\n\n@cli.command(short_help="Runs a development server.")\n'
         '@click.option("--host", "-h", default="127.0.0.1")\n@click.option("--port", "-p", default=7000)\n'
         'def serve(host, port):\n    pass\n')


def _repo(tmp_path, manage, serve):
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "udata"\ndependencies = ["flask>=3"]\n', encoding="utf-8")
    (tmp_path / "manage.py").write_text(manage, encoding="utf-8")
    pkg = tmp_path / "udata" / "commands"
    pkg.mkdir(parents=True)
    (tmp_path / "udata" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__init__.py").write_text("cli = None\n", encoding="utf-8")
    (pkg / "serve.py").write_text(serve, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8308)


def test_udata_uses_its_own_serve_command(tmp_path):
    info = _repo(tmp_path, MANAGE, SERVE)
    assert info.run_command == "python manage.py serve --host 0.0.0.0 --port 8308" and info.framework == "flask"


def test_real_django_and_unknown_groups_are_unchanged(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    django = 'import os\nfrom django.core.management import execute_from_command_line\nfrom udata.commands import cli\n'
    assert _repo(tmp_path / "a", django, SERVE).run_command == "python manage.py runserver 0.0.0.0:8308"
    assert _repo(tmp_path / "b", MANAGE, "import click\n").run_command == "python manage.py runserver 0.0.0.0:8308"
