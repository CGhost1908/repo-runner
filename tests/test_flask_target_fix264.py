"""Fix #264: `flask --app app.py` hedefi diskte yoksa yalniz var olan tek ve kesin Flask modulu secilir."""
from backend.services.detector import StackDetector
from backend.services.flask_target import NOTE, existing_flask_target

INSTANCE = "from flask import Flask\napp = Flask(__name__)\n"
FACTORY = "from flask import Flask\ndef create_app():\n    return Flask(__name__)\n"


def _repo(root, files):
    (root / "requirements.txt").write_text("flask>=3.0\n", encoding="utf-8")
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return StackDetector().analyze(root, port=8315)


def test_single_instance_file_is_selected(tmp_path):
    info = _repo(tmp_path, {"svc/web/server_app.py": INSTANCE, "svc/web/util.py": "X = 1\n"})
    assert info.framework == "flask"
    assert info.run_command.startswith("flask --app svc/web/server_app.py run")
    assert NOTE in info.detected_files


def test_factory_used_only_when_no_instance_file(tmp_path):
    info = _repo(tmp_path, {"pkg/factory.py": FACTORY})
    assert info.run_command.startswith("flask --app pkg/factory.py run")
    info2 = _repo(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path,
                  {"pkg/factory.py": FACTORY, "pkg/inst.py": INSTANCE})
    assert info2.run_command.startswith("flask --app pkg/inst.py run")


def test_ambiguous_candidates_keep_old_behaviour(tmp_path):
    info = _repo(tmp_path, {"a/x.py": INSTANCE, "b/y.py": INSTANCE})
    assert info.run_command.startswith("flask --app app.py run")
    assert NOTE not in (info.detected_files or [])


def test_factory_with_required_args_and_function_local_flask_are_not_candidates(tmp_path):
    files = {"a/f.py": "def create_app(config):\n    pass\n",
             "a/g.py": "from flask import Flask\ndef build():\n    return Flask(__name__, static_folder=None)\n"}
    assert existing_flask_target(_write(tmp_path, files)) is None
    info = _repo(tmp_path / "r", files) if (tmp_path / "r").mkdir() is None else None
    assert info.run_command.startswith("flask --app app.py run")


def _write(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def test_test_dirs_are_ignored_and_existing_app_py_unchanged(tmp_path):
    _write(tmp_path, {"tests/t.py": INSTANCE, "test_x.py": INSTANCE})
    assert existing_flask_target(tmp_path) is None
    info = _repo(tmp_path / "o", {"app.py": INSTANCE, "other/z.py": INSTANCE}) if (tmp_path / "o").mkdir() is None else None
    assert info.entrypoint == "app.py"
    assert NOTE not in (info.detected_files or [])
