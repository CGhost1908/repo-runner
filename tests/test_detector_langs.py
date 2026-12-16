"""Tests for LanguageAnalyzeMixin (backend/services/detector_langs.py) via StackDetector.analyze."""
import pytest

from backend.services.detector import StackDetector


def test_python_requirements_root_vs_backend_working_dir(tmp_path):
    root_repo = tmp_path / "root_repo"
    root_repo.mkdir()
    (root_repo / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    (root_repo / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    root_info = StackDetector().analyze(root_repo, port=8000)
    assert root_info.services[0]["working_dir"] == "."
    # Fix #117: gereksinimlerde ASGI sunucusu yok -> uvicorn ayni pip komutuyla kurulur
    assert root_info.install_command == "pip install -r requirements.txt uvicorn"

    sub_repo = tmp_path / "sub_repo"
    (sub_repo / "backend").mkdir(parents=True)
    (sub_repo / "backend" / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    (sub_repo / "backend" / "app.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    sub_info = StackDetector().analyze(sub_repo, port=8000)
    assert sub_info.framework == "fastapi"
    assert sub_info.entrypoint == "app.py"
    assert sub_info.services[0]["working_dir"] == "backend"


def test_pyproject_only_project_detected(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "mylib"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )

    info = StackDetector().analyze(tmp_path, port=8000)
    # Without an entrypoint or web dependency, _is_python_library classifies pyproject-only repos as library.
    assert info.framework == "library"
    assert info.is_standard is True
    assert info.install_command is None
    assert info.run_command is None


def test_pyproject_with_entrypoint_uses_pip_install_dot(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "myapp"\nversion = "0.1.0"\n',
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text("print('hello')\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "generic_python"
    assert info.is_standard is True
    assert info.install_command == "pip install ."
    assert info.run_command == "python main.py"


@pytest.mark.parametrize(
    ("req_line", "entry_name", "entry_code", "port", "expected_fw", "expected_cmd"),
    [
        (
            "fastapi\nuvicorn\n",
            "main.py",
            "from fastapi import FastAPI\napp = FastAPI()\n",
            8123,
            "fastapi",
            "uvicorn main:app --host 0.0.0.0 --port 8123",
        ),
        (
            "flask\n",
            "app.py",
            "from flask import Flask\napp = Flask(__name__)\n",
            5050,
            "flask",
            "flask --app app.py run --host=0.0.0.0 --port=5050",
        ),
        (
            "django\n",
            "manage.py",
            "import sys\n",
            8001,
            "django",
            "python manage.py runserver 0.0.0.0:8001",
        ),
    ],
)
def test_python_web_frameworks_port_and_run_command(
    tmp_path, req_line, entry_name, entry_code, port, expected_fw, expected_cmd
):
    (tmp_path / "requirements.txt").write_text(req_line, encoding="utf-8")
    (tmp_path / entry_name).write_text(entry_code, encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=port)
    assert info.framework == expected_fw
    assert info.is_standard is True
    assert info.run_command == expected_cmd
    assert info.services[0]["port"] == port


def test_split_requirements_base_txt_recognized(tmp_path):
    req_dir = tmp_path / "requirements"
    req_dir.mkdir()
    (req_dir / "base.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "fastapi"
    assert info.install_command == "pip install -r requirements/base.txt"
    assert info.run_command == "uvicorn main:app --host 0.0.0.0 --port 8000"


def test_dotnet_root_single_web_csproj_uses_project_and_urls(tmp_path):
    (tmp_path / "WebApp.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n',
        encoding="utf-8",
    )
    (tmp_path / "Program.cs").write_text(
        "var builder = WebApplication.CreateBuilder(args);\n",
        encoding="utf-8",
    )

    info = StackDetector().analyze(tmp_path, port=7070)
    assert info.framework == "dotnet"
    assert info.is_standard is True
    assert info.entrypoint == "WebApp.csproj"
    assert info.install_command == 'dotnet build "WebApp.csproj"'
    assert info.run_command == 'dotnet run --project "WebApp.csproj" --no-launch-profile --urls http://0.0.0.0:7070'
    assert info.services[0]["working_dir"] == "."
    assert info.services[0]["port"] == 7070
