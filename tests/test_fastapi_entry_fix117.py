"""Fix #117: FastAPI nesnesinin gercek konumu ve eksik ASGI sunucusu."""
from backend.services.detector import StackDetector


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_app_defined_outside_candidate_names(tmp_path):
    # therealpan/scout: kokte main.py yok, nesne app/web.py icinde
    _w(tmp_path, "requirements.txt", "fastapi==0.135.2\nhttpx\n")
    _w(tmp_path, "app/web.py", "from fastapi import FastAPI\n\napp = FastAPI(title='x')\n")
    _w(tmp_path, "tests/test_web.py", "from fastapi import FastAPI\nbad = FastAPI()\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "fastapi"
    assert info.run_command == "uvicorn app.web:app --host 0.0.0.0 --port 8000"
    assert info.install_command == "pip install -r requirements.txt uvicorn"


def test_custom_variable_name_and_type_annotation(tmp_path):
    _w(tmp_path, "requirements.txt", "fastapi\nuvicorn[standard]\n")
    _w(tmp_path, "main.py", "import fastapi\napi: fastapi.FastAPI = fastapi.FastAPI()\n")
    info = StackDetector().analyze(tmp_path, port=9000)
    assert info.run_command == "uvicorn main:api --host 0.0.0.0 --port 9000"
    assert info.install_command == "pip install -r requirements.txt"


def test_candidate_without_app_object_is_skipped(tmp_path):
    _w(tmp_path, "requirements.txt", "fastapi[standard]\n")
    _w(tmp_path, "main.py", "print('cli helper')\n")
    _w(tmp_path, "server/api.py", "from fastapi import FastAPI\nserver = FastAPI()\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.run_command.startswith("uvicorn server.api:server ")
    assert info.entrypoint == "server/api.py"


def test_src_layout_uses_app_dir(tmp_path):
    _w(tmp_path, "requirements.txt", "fastapi\nhypercorn\n")
    _w(tmp_path, "src/shop/main.py", "from fastapi import FastAPI\napp = FastAPI()\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.run_command == "uvicorn shop.main:app --app-dir src --host 0.0.0.0 --port 8000"


def test_fallback_keeps_old_behaviour_when_no_object_found(tmp_path):
    _w(tmp_path, "requirements.txt", "fastapi\nuvicorn\n")
    _w(tmp_path, "main.py", "from routers import build\napp = build()\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.run_command == "uvicorn main:app --host 0.0.0.0 --port 8000"
