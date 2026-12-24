"""Fix #329: dize/docstring icindeki `app = FastAPI(` ornegi gercek ASGI hedefi sayilmaz (VibeDoc bicimi)."""
from backend.services.detector import StackDetector


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_sample_code_in_string_is_not_the_asgi_target(tmp_path):
    # VibeDoc bicimi: kok app.py `app = create_app()` (fabrika), paket icinde ornek kodu dize olarak tutan modul
    _w(tmp_path, "requirements.txt", "fastapi\nuvicorn\n")
    _w(tmp_path, "app.py", "from pkg.web import create_app\n\napp = create_app()\n")
    _w(tmp_path, "pkg/__init__.py", "")
    _w(tmp_path, "pkg/samples.py",
       'SAMPLE = """\nfrom fastapi import FastAPI\n\napp = FastAPI(title="Billing")\n"""\n')
    info = StackDetector().analyze(tmp_path, port=8308)
    assert info.run_command == "uvicorn app:app --host 0.0.0.0 --port 8308"


def test_real_toplevel_app_is_still_found(tmp_path):
    # kural hedefi (#117) korunur: nesne aday olmayan dosyada ust duzey tanimli
    _w(tmp_path, "requirements.txt", "fastapi\n")
    _w(tmp_path, "app/web.py", '"""doc"""\nfrom fastapi import FastAPI\n\napp = FastAPI()\n')
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.run_command == "uvicorn app.web:app --host 0.0.0.0 --port 8000"


def test_unparsable_file_keeps_regex_behaviour(tmp_path):
    _w(tmp_path, "requirements.txt", "fastapi\n")
    _w(tmp_path, "main.py", "from fastapi import FastAPI\napp = FastAPI(\n  def\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.run_command.startswith("uvicorn main:app ")
