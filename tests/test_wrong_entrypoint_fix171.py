"""Fix #171: ice aktarilmis create_app + __main__ korumasi olan Flask dosyasi betik olarak calistirilir."""
from backend.services.detector import StackDetector

MAIN = '\nif __name__ == "__main__":\n    main()\n'


def _run(tmp_path, files, port=8301):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=port)


def test_imported_factory_with_main_guard_runs_script_with_port_args(tmp_path):
    src = ("import argparse\nfrom src.webapp import create_app\n"
           "def main():\n    p = argparse.ArgumentParser()\n    p.add_argument('--host')\n    p.add_argument('--port')\n"
           "    app = create_app()\n" + MAIN)
    info = _run(tmp_path, {"requirements.txt": "flask\n", "app.py": src})
    assert info.run_command == "python app.py --host 0.0.0.0 --port 8301"
    assert info.framework == "flask"


def test_relative_import_in_package_uses_module_form(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "flask\n", "app/__init__.py": "",
                           "app/main.py": "from .factory import create_app\ndef main():\n    create_app()\n" + MAIN})
    assert info.run_command == "python -m app.main"


def test_relative_import_without_package_init_is_left_unchanged(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "flask\n",
                           "app/main.py": "from .factory import create_app\ndef main():\n    pass\n" + MAIN})
    assert info.run_command.startswith("flask --app app/main.py run")


def test_defined_factory_or_app_object_is_unchanged(tmp_path):
    a = _run(tmp_path / "a", {"requirements.txt": "flask\n",
                              "app.py": "from flask import Flask\ndef create_app():\n    return Flask(__name__)\n" + MAIN})
    b = _run(tmp_path / "b", {"requirements.txt": "flask\n",
                              "app.py": "from pkg import create_app\napp = create_app()\n" + MAIN})
    assert a.run_command == "flask --app app.py run --host=0.0.0.0 --port=8301"
    assert b.run_command == "flask --app app.py run --host=0.0.0.0 --port=8301"


def test_imported_factory_without_main_guard_is_unchanged(tmp_path):
    info = _run(tmp_path, {"requirements.txt": "flask\n", "app.py": "from pkg import create_app\n"})
    assert info.run_command == "flask --app app.py run --host=0.0.0.0 --port=8301"
