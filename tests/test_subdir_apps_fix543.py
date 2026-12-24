"""Fix #543: kokunde uygulama olmayan depoda arka uc ve arayuz alt klasorlerden secilir."""
import json

from backend.services.detector import StackDetector
from backend.services.subdir_apps import role_of

VITE = json.dumps({"name": "web", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "7", "react": "19"}})
DJANGO = "import os\nos.environ.setdefault('DJANGO_SETTINGS_MODULE', 'x.settings')\n"
FASTAPI = "from fastapi import FastAPI\napp = FastAPI()\n"


def _repo(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def _summary(info):
    return [(s["role"], s["working_dir"], s["port"]) for s in info.services]


def test_role_comes_from_a_word_of_the_directory_name():
    assert [role_of(n) for n in ("ai-pic-backend", "estela-web", "api", "website", "mobile", "web-api")] == [
        "backend", "frontend", "backend", None, None, None]


def test_monorepo_packages_api_and_web(tmp_path):  # TruePPM/trueppm
    info = _repo(tmp_path, {"packages/api/manage.py": DJANGO, "packages/api/requirements.txt": "django\n",
                            "packages/web/package.json": VITE, "packages/website/package.json": VITE,
                            "packages/mobile/package.json": VITE, "docker-compose.yml": "services: {}\n"})
    assert info.framework == "django" and info.is_standard
    assert _summary(info) == [("backend", "packages/api", 8301), ("frontend", "packages/web", 5173)]
    assert info.run_command == "python manage.py runserver 0.0.0.0:8301"


def test_prefixed_names_and_nested_click_group(tmp_path):  # yfge/ai-video-studio
    manage = ('import click\n@click.group(invoke_without_command=True)\ndef manage(): pass\n@manage.group()\ndef server(): pass\n'
              '@server.command()\n@click.option("--host")\n@click.option("--port")\ndef run(host, port): pass\n')
    info = _repo(tmp_path, {"ai-pic-backend/manage.py": manage, "ai-pic-backend/requirements.txt": "click\n",
                            "ai-pic-frontend/package.json": VITE})
    assert info.run_command == "python manage.py server run --host 0.0.0.0 --port 8301"
    assert [s["working_dir"] for s in info.services] == ["ai-pic-backend", "ai-pic-frontend"]


def test_framework_named_directories(tmp_path):  # davidefiocco/streamlit-fastapi-model-serving
    info = _repo(tmp_path, {"fastapi/server.py": FASTAPI, "fastapi/requirements.txt": "fastapi\n",
                            "streamlit/ui.py": "import streamlit as st\n", "streamlit/requirements.txt": "streamlit\n"})
    assert _summary(info) == [("backend", "fastapi", 8301), ("frontend", "streamlit", 5173)]


def test_frontend_without_a_known_backend_is_not_chosen(tmp_path):  # shiroyk/crdt-editor: mikroservisler
    info = _repo(tmp_path, {"editor-frontend/package.json": VITE, "editor-auth/go.mod": "module a\n",
                            "editor-auth/main.go": "package main\nfunc main() {}\n"})
    assert info.run_command is None


def test_two_backends_are_ambiguous(tmp_path):
    info = _repo(tmp_path, {f"{d}/{f}": t for d in ("user-api", "order-api")
                            for f, t in (("main.py", FASTAPI), ("requirements.txt", "fastapi\n"))})
    assert info.run_command is None


def test_port_given_on_the_command_line_wins_over_the_default_in_code(tmp_path):  # Fix #605: yfge/ai-video-studio
    manage = ('import click, uvicorn\n@click.group()\ndef manage(): pass\n@manage.command()\n@click.option("--host")\n'
              '@click.option("--port", default=8000)\ndef run(host, port): uvicorn.run("app:app", port=port)\n'
              '@manage.command()\ndef dev(): uvicorn.run("app:app", port=8000)\n')
    info = _repo(tmp_path, {"x-backend/manage.py": manage, "x-backend/requirements.txt": "click\nuvicorn\n",
                            "x-frontend/package.json": VITE})
    assert info.run_command.endswith("--port 8301")
    assert _summary(info) == [("backend", "x-backend", 8301), ("frontend", "x-frontend", 5173)]
