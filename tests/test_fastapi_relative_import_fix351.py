"""Fix #351: giris dosyasi `from .x import y` yapiyorsa uvicorn paket adiyla ve --app-dir .. ile baslatilir (healthysync)."""
from backend.services.detector import StackDetector


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_relative_import_entry_is_package_qualified(tmp_path):
    svc = tmp_path / "backend"
    _w(svc, "requirements.txt", "fastapi\nuvicorn\n")
    _w(svc, "main.py", "from .app import create_app\n\napp = create_app()\n")
    _w(svc, "app.py", "from fastapi import FastAPI\n\ndef create_app():\n    return FastAPI()\n")
    info = StackDetector().analyze(svc, port=8000)
    assert info.run_command == "uvicorn backend.main:app --app-dir .. --host 0.0.0.0 --port 8000"


def test_absolute_imports_keep_plain_target(tmp_path):
    svc = tmp_path / "backend"
    _w(svc, "requirements.txt", "fastapi\nuvicorn\n")
    _w(svc, "main.py", "from fastapi import FastAPI\nfrom app import create_app\n\napp = FastAPI()\n")
    info = StackDetector().analyze(svc, port=8000)
    assert info.run_command == "uvicorn main:app --host 0.0.0.0 --port 8000"


def test_nested_package_entry_and_src_layout_unchanged(tmp_path):
    _w(tmp_path, "requirements.txt", "fastapi\nuvicorn\n")
    _w(tmp_path, "server/api.py", "from fastapi import FastAPI\nfrom .db import x\n\nserver = FastAPI()\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.run_command == "uvicorn server.api:server --host 0.0.0.0 --port 8000"
