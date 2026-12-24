"""Fix #562: API ile duz HTML arayuzu ayni imajda sunan kok Dockerfile, yalniz API'yi acan komuta tercih edilir."""
import pytest

from backend.services import command_risk, polyglot
from backend.services.detector import StackDetector

DOCKERFILE = """FROM python:3.15-alpine AS builder
COPY api/requirements.txt .
FROM python:3.15-alpine
RUN apk add --no-cache nginx tini bash
COPY --from=builder /install /usr/local
COPY nginx.conf /etc/nginx/http.d/default.conf
COPY api /filesync/api
COPY --chown=nginx:nginx web /filesync/web
EXPOSE 80
CMD ["/usr/local/bin/entrypoint.sh"]
"""
FILES = {"Dockerfile": DOCKERFILE, "nginx.conf": "server { listen 80; }", "web/index.html": "<html>",
         "api/requirements.txt": "fastapi\nuvicorn\n", "api/main.py": "from fastapi import FastAPI\napp = FastAPI()\n"}


def _analyze(root, monkeypatch, **changes):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: name if name == "docker" else None)
    for rel, text in {**FILES, **changes}.items():
        if text is None:
            continue
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(root, port=8301)


def test_image_that_serves_api_and_ui_is_chosen(tmp_path, monkeypatch):  # polius/FileSync
    info = _analyze(tmp_path, monkeypatch)
    assert info.framework == "dockerfile" and "-p 8301:80" in info.run_command
    assert any("Fix #562" in note for note in info.detected_files)
    assert command_risk.gate([info.install_command, info.run_command], None) is None


@pytest.mark.parametrize("changes", [
    {"Dockerfile": None},
    {"Dockerfile": DOCKERFILE.replace("COPY --chown=nginx:nginx web /filesync/web\n", "")},    # arayuz kopyalanmiyor
    {"Dockerfile": DOCKERFILE.replace("nginx", "x")},                                           # web sunucusu yok
    {"web/index.html": None},
    {"web/package.json": '{"scripts": {"dev": "vite"}}'},                                       # derlenen arayuz: #555
    {"api/main.py": FILES["api/main.py"] + "from fastapi.responses import RedirectResponse\n"},  # kok zaten yanitli
])
def test_detection_is_unchanged_otherwise(tmp_path, monkeypatch, changes):
    assert not any("Fix #562" in note for note in _analyze(tmp_path, monkeypatch, **changes).detected_files)
