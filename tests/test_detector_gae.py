from backend.services.detector import StackDetector


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_google_appengine_import(tmp_path):
    _w(tmp_path, "core/platform/x.py", "from google.appengine.ext import ndb\n")
    info = StackDetector().analyze(tmp_path)
    assert info.framework == "gae_platform" and info.run_command is None and info.services == []
    assert any("google.appengine" in d for d in info.detected_files)


def test_dev_appserver_script(tmp_path):
    _w(tmp_path, "scripts/start.py", "os.system('dev_appserver.py app_dev.yaml')\n")
    assert StackDetector().analyze(tmp_path).framework == "gae_platform"


def test_python27_app_yaml(tmp_path):
    _w(tmp_path, "app.yaml", "runtime: python27\napi_version: 1\nthreadsafe: true\n")
    assert StackDetector().analyze(tmp_path).framework == "gae_platform"


def test_modern_flask_app_yaml_is_not_gae(tmp_path):
    _w(tmp_path, "app.yaml", "runtime: python311\nentrypoint: gunicorn main:app\n")
    _w(tmp_path, "main.py", "from flask import Flask\napp = Flask(__name__)\n")
    _w(tmp_path, "requirements.txt", "flask\ngunicorn\n")
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "gae_platform"
    assert "flask" in info.framework.lower()


def test_no_app_yaml_unaffected(tmp_path):
    _w(tmp_path, "main.py", "from flask import Flask\napp = Flask(__name__)\n")
    _w(tmp_path, "requirements.txt", "flask\n")
    info = StackDetector().analyze(tmp_path)
    assert info.framework != "gae_platform"
