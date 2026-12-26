"""Fix #875: kökte manage.py olmayan pakette `example/` projesinin README'sinde belgelenen sunucu komutu (dj-bolt/django-bolt), ağ yok."""
from backend.services.detector import StackDetector
from backend.services.example_manage import example_serve_command

PYPROJECT = ('[project]\nname = "django-bolt"\nversion = "1"\ndependencies = ["Django>=5"]\n'
             'classifiers = ["Topic :: Software Development :: Libraries :: Application Frameworks"]\n')
LIB = {"pyproject.toml": PYPROJECT, "python/django_bolt/__init__.py": "x = 1\n"}
README = "## Setup\n\n```bash\npython manage.py migrate\npython manage.py runbolt --host 127.0.0.1 --port 8001 --processes 1\n```\n"


def analyze(tmp_path, files, port=8301, base=LIB):
    for rel, text in {**base, **files}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=port)


def test_documented_example_serve_command_is_used_with_our_port(tmp_path):
    info = analyze(tmp_path, {"python/example/manage.py": "x=1\n", "python/example/README.md": README})
    assert info.run_command == "python python/example/manage.py runbolt --host 127.0.0.1 --port 8301 --processes 1"
    assert info.framework == "django" and info.entrypoint == "python/example/manage.py"
    assert any("Fix #875" in m for m in info.detected_files)
    assert "0.0.0.0" not in info.run_command and "8001" not in info.run_command


def test_runserver_gets_a_loopback_address_only(tmp_path):
    readme = "```\npython manage.py runserver 0.0.0.0:8000\n```\n"
    cmd, rel = example_serve_command(_write(tmp_path, {"example/manage.py": "x=1\n", "example/README.md": readme}), 8305)
    assert cmd == "python example/manage.py runserver 127.0.0.1:8305" and rel == "example"


def test_command_without_port_flag_is_not_invented(tmp_path):
    readme = "```\npython manage.py runbolt --dev\n```\n"
    assert example_serve_command(_write(tmp_path, {"example/manage.py": "x=1\n", "example/README.md": readme}), 8301) is None


def test_worker_and_shell_chain_lines_are_rejected(tmp_path):
    readme = "```\npython manage.py runworker --port 9\npython manage.py runbolt --port 8001; rm -rf x\n```\n"
    assert example_serve_command(_write(tmp_path, {"example/manage.py": "x=1\n", "example/README.md": readme}), 8301) is None


def test_no_example_means_same_behaviour(tmp_path):
    info = analyze(tmp_path, {})
    assert info.framework == "library"
    assert example_serve_command(tmp_path, 8301) is None


def test_example_without_documented_serve_command_changes_nothing(tmp_path):
    info = analyze(tmp_path, {"example/manage.py": "x=1\n", "example/README.md": "Run pytest.\n"})
    assert info.framework == "library" and info.run_command is None


def test_root_manage_py_keeps_the_ordinary_django_plan(tmp_path):
    info = analyze(tmp_path, {"manage.py": "import django\n", "requirements.txt": "django\n",
                              "example/manage.py": "x=1\n", "example/README.md": README}, base={})
    assert info.run_command == "python manage.py runserver 0.0.0.0:8301"


def test_node_workspace_with_example_dir_is_untouched(tmp_path):
    files = {"package.json": '{"name":"w","scripts":{"dev":"vite --port 3000"},"devDependencies":{"vite":"5"}}',
             "example/manage.py": "x=1\n", "example/README.md": README}
    info = analyze(tmp_path, files, base={})
    assert info.framework != "django" and "manage.py" not in (info.run_command or "")


def _write(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path
