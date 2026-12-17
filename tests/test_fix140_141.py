"""Fix #140 (FastAPI hayalet hedefi), Fix #141 (python -m http.server portu), izleyici kalibi (Fix #138 eki)."""
import json

from backend.services import late_health
from backend.services.detector import StackDetector
from backend.services.detector_node import _http_server_port


def test_fastapi_dependency_with_gradio_entry_is_not_uvicorn(tmp_path):
    # mason369/AI-RVC
    (tmp_path / "requirements.txt").write_text("fastapi\ngradio\n", encoding="utf-8")
    (tmp_path / "app.py").write_text('from ui.app import launch\nif __name__ == "__main__":\n    launch(port=7860)\n',
                                     encoding="utf-8")
    info = StackDetector().analyze(tmp_path, 8000)
    assert not (info.run_command or "").startswith("uvicorn")


def test_fastapi_entry_still_detected(tmp_path):
    (tmp_path / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napi = FastAPI()\n", encoding="utf-8")
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "fastapi" and "main:api" in info.run_command


def _pkg(tmp_path, body):
    pkg = tmp_path / "package.json"
    pkg.write_text(json.dumps({"scripts": {"serve": body}}), encoding="utf-8")
    return pkg


def test_http_server_gets_positional_port(tmp_path):
    # unytics/bi-components
    pkg = _pkg(tmp_path, "python -m http.server")
    out = _http_server_port(pkg, {"run_command": "npm run serve -- --port 8315", "port": 8315})
    assert out["run_command"] == "npm run serve -- 8315"
    pkg = _pkg(tmp_path, "python3 -m http.server 8080 --directory dist")
    assert _http_server_port(pkg, {"run_command": "npm run serve -- --port 8315", "port": 8315})["run_command"] \
        == "npm run serve"
    pkg = _pkg(tmp_path, "vite preview")
    assert _http_server_port(pkg, {"run_command": "npm run serve -- --port 1", "port": 1})["run_command"] \
        == "npm run serve -- --port 1"


def test_dev_runner_exit_waiting_is_crash():
    assert late_health.crash_line(["[dev] server exited (code=1, signal=null); waiting for file changes..."])
    assert late_health.crash_line(["server exited (code=0); waiting for file changes"]) is None
