"""Fix #166: kodda sabit port ya da port ortam degiskeni olan python betikleri."""
from backend.services.detector import StackDetector


def _run(tmp_path, main, reqs="nicegui\n", port=8308):
    (tmp_path / "requirements.txt").write_text(reqs, encoding="utf-8")
    (tmp_path / "main.py").write_text(main, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=port)


def test_literal_port_is_used_for_service(tmp_path):
    main = "from nicegui import ui\nui.run(title='x', port=8000)\n"
    info = _run(tmp_path, main)
    assert info.run_command == "python main.py"
    assert info.services[0]["port"] == 8000
    assert any("Fix #166" in n for n in info.detected_files)
    assert (tmp_path / "main.py").read_text(encoding="utf-8") == main


def test_env_port_is_set_instead_of_literal(tmp_path):
    info = _run(tmp_path, "import os\nfrom nicegui import ui\nui.run(port=int(os.getenv('APP_PORT', 8000)))\n")
    assert info.run_command == "APP_PORT=8308 python main.py"
    assert info.services[0]["port"] == 8308


def test_environ_subscript_and_unrelated_variable(tmp_path):
    info = _run(tmp_path, "import os\nfrom nicegui import ui\ndb = os.getenv('DB_PORT')\n"
                          "ui.run(port=int(os.environ['PORT']))\n")
    assert info.run_command == "PORT=8308 python main.py"


def test_no_port_unchanged(tmp_path):
    info = _run(tmp_path, "from nicegui import ui\nui.run()\n")
    assert info.run_command == "python main.py"
    assert info.services[0]["port"] == 8308
    assert not any("Fix #166" in n for n in info.detected_files)


def test_protected_port_is_not_used(tmp_path):
    info = _run(tmp_path, "from nicegui import ui\nui.run(port=7001)\n")
    assert info.services[0]["port"] == 8308


def test_broken_file_unchanged(tmp_path):
    info = _run(tmp_path, "from nicegui import ui\nui.run(port=8000\n")
    assert info.services[0]["port"] == 8308


def test_fastapi_command_unchanged(tmp_path):
    info = _run(tmp_path, "from fastapi import FastAPI\nimport uvicorn\napp = FastAPI()\n"
                          "uvicorn.run(app, port=8000)\n", reqs="fastapi\n")
    assert info.run_command == "uvicorn main:app --host 0.0.0.0 --port 8308"
    assert info.services[0]["port"] == 8308
