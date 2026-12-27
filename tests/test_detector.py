from pathlib import Path
from backend.services.detector import StackDetector

def test_detect_fastapi_project(tmp_path):
    (tmp_path / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")

    detector = StackDetector()
    info = detector.analyze(tmp_path, port=8000)

    assert info.is_standard is True
    assert info.framework == "fastapi"
    assert "pip install -r requirements.txt" in info.install_command
    assert "--port 8000" in info.run_command

def test_detect_flask_project(tmp_path):
    (tmp_path / "requirements.txt").write_text("flask\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n", encoding="utf-8")

    detector = StackDetector()
    info = detector.analyze(tmp_path, port=5000)

    assert info.is_standard is True
    assert info.framework == "flask"
    assert "--port=5000" in info.run_command or "--port 5000" in info.run_command

def test_detect_unknown_project(tmp_path):
    (tmp_path / "main.rs").write_text("fn main() {}", encoding="utf-8")

    detector = StackDetector()
    info = detector.analyze(tmp_path, port=8000)

    assert info.is_standard is False
    assert info.framework == "unknown"

def test_detect_static_html_project(tmp_path):
    (tmp_path / "index.html").write_text("<h1>Hello World</h1>", encoding="utf-8")

    detector = StackDetector()
    info = detector.analyze(tmp_path, port=8000)

    assert info.is_standard is True
    assert info.framework == "static_html"
    assert "http.server 8000" in info.run_command


def test_detect_fullstack_backend_and_frontend_services(tmp_path):
    # Backend in root
    (tmp_path / "requirements.txt").write_text("fastapi\nuvicorn\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    # Frontend in frontend/ subfolder
    fe_dir = tmp_path / "frontend"
    fe_dir.mkdir()
    (fe_dir / "package.json").write_text(
        '{"name": "web", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^5.0.0"}}',
        encoding="utf-8"
    )

    detector = StackDetector()
    info = detector.analyze(tmp_path, port=8000)

    assert info.framework == "fastapi"
    assert len(info.services) == 2
    roles = {s["role"]: s for s in info.services}
    assert "backend" in roles
    assert "frontend" in roles
    assert roles["backend"]["port"] == 8000
    assert roles["frontend"]["working_dir"] == "frontend"
    assert roles["frontend"]["port"] == 5173
    assert "vite" in roles["frontend"]["framework"]


def test_detect_dotnet_multi_project_solution(tmp_path):
    (tmp_path / "eShopOnWeb.sln").write_text("", encoding="utf-8")
    web_dir = tmp_path / "src" / "Web"
    web_dir.mkdir(parents=True)
    (web_dir / "Web.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.Web">\n'
        '  <ItemGroup><ProjectReference Include="..\\BlazorAdmin\\BlazorAdmin.csproj" /></ItemGroup>\n'
        '</Project>\n',
        encoding="utf-8"
    )
    (web_dir / "Program.cs").write_text(
        "var builder = WebApplication.CreateBuilder(args);\nbuilder.Services.AddControllersWithViews();\n",
        encoding="utf-8"
    )

    blazor_dir = tmp_path / "src" / "BlazorAdmin"
    blazor_dir.mkdir(parents=True)
    (blazor_dir / "BlazorAdmin.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.BlazorWebAssembly"></Project>\n',
        encoding="utf-8"
    )

    api_dir = tmp_path / "src" / "PublicApi"
    api_dir.mkdir(parents=True)
    (api_dir / "PublicApi.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n',
        encoding="utf-8"
    )

    test_dir = tmp_path / "tests" / "UnitTests"
    test_dir.mkdir(parents=True)
    (test_dir / "UnitTests.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="xunit" /></ItemGroup></Project>\n',
        encoding="utf-8"
    )

    detector = StackDetector()
    info = detector.analyze(tmp_path, port=8000)

    assert info.is_standard is True
    assert info.framework == "dotnet"
    assert info.entrypoint == "src/Web/Web.csproj"
    assert len(info.services) == 2
    # working_dir is the repo root now; the csproj is addressed via --project
    assert info.services[0]["working_dir"] == "."
    assert '--project "src/Web/Web.csproj"' in info.services[0]["run_command"]
    assert info.services[0]["port"] == 8000
    assert info.services[1]["working_dir"] == "."
    assert '--project "src/PublicApi/PublicApi.csproj"' in info.services[1]["run_command"]
    assert info.services[1]["port"] == 8001


def test_detect_ai_and_ollama_models_with_commands(tmp_path):
    (tmp_path / "requirements.txt").write_text("fastapi\nollama\nchromadb\nlangchain-ollama\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
    (tmp_path / "config.py").write_text(
        'LLM_PROVIDER: str = "ollama"\n'
        'LLM_MODEL: str = "qwen3.5:latest"\n'
        'EMBEDDING_MODEL: str = "nomic-embed-text"\n',
        encoding="utf-8"
    )
    (tmp_path / "README.md").write_text(
        "# Setup\nRun:\n```bash\nollama pull llama3.2\nollama pull nomic-embed-text\n```\n",
        encoding="utf-8"
    )

    detector = StackDetector()
    info = detector.analyze(tmp_path, port=8000)

    assert info.ai_requirements is not None
    assert info.ai_requirements["is_ai_project"] is True
    assert info.ai_requirements["uses_ollama"] is True
    assert "ollama" in info.ai_requirements["ai_libraries"]
    assert "chromadb" in info.ai_requirements["ai_libraries"]

    models = {m["name"]: m for m in info.ai_requirements["ollama_models"]}
    assert "qwen3.5:latest" in models
    assert models["qwen3.5:latest"]["role"] == "llm"
    assert models["qwen3.5:latest"]["pull_command"] == "ollama pull qwen3.5:latest"
    assert "nomic-embed-text" in models
    assert models["nomic-embed-text"]["role"] == "embedding"
    assert models["nomic-embed-text"]["pull_command"] == "ollama pull nomic-embed-text"
    assert "llama3.2" in models
    assert "ollama pull qwen3.5:latest" in info.ai_requirements["combined_pull_command"]
    assert "ollama pull nomic-embed-text" in info.ai_requirements["combined_pull_command"]
