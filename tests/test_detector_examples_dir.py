"""Fix #68: örnek/doküman klasöründeki .NET proje dosyası kök ekosistemi ezmesin (relatedb/relate)."""
import json
from pathlib import Path

from backend.services.detector import StackDetector

EXE_CSPROJ = ('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
              '<TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>')
WEB_CSPROJ = '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>'
LIB_CSPROJ = '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>'


def _w(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _notes(info):
    return [d for d in info.detected_files if d.startswith("Fix #68")]


def test_relate_like_rust_workspace_beats_docs_examples_csproj(tmp_path):
    _w(tmp_path, "Cargo.toml", '[workspace]\nresolver = "2"\nmembers = ["a"]\n')
    _w(tmp_path, "a/Cargo.toml", '[package]\nname = "a"\nversion = "0.1.0"\nedition = "2021"\n')
    _w(tmp_path, "a/src/main.rs", "fn main() {}\n")
    _w(tmp_path, "Dockerfile", "FROM rust:1\nCOPY . .\nRUN cargo build --release\nEXPOSE 7474\nCMD [\"a\"]\n")
    _w(tmp_path, "docs/api/dotnet/examples/X.csproj", EXE_CSPROJ)
    _w(tmp_path, "docs/api/dotnet/examples/Program.cs", "Console.WriteLine(1);\n")
    # relate'teki gibi örneğin başvurduğu kütüphane istemcisi de var (çalıştırılabilir değil)
    _w(tmp_path, "clients/dotnet/src/Lib/Lib.csproj", LIB_CSPROJ)
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework in ("rust", "rust_docker")
    notes = _notes(info)
    assert notes and "docs/api/dotnet/examples/X.csproj" in notes[0] and "Cargo.toml" in notes[0]


def test_root_express_package_json_beats_examples_csproj(tmp_path):
    _w(tmp_path, "package.json", json.dumps({
        "name": "svc", "private": True, "scripts": {"start": "node server.js"},
        "dependencies": {"express": "^4.18.0"}}))
    _w(tmp_path, "server.js", "require('express')().listen(process.env.PORT)\n")
    _w(tmp_path, "examples/Demo.csproj", EXE_CSPROJ)
    _w(tmp_path, "examples/Program.cs", "Console.WriteLine(1);\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "node"
    assert info.services and info.services[0]["working_dir"] == "."
    assert any("examples/Demo.csproj" in n and "package.json" in n for n in _notes(info))


def test_samples_only_web_project_stays_dotnet(tmp_path):
    _w(tmp_path, "samples/Web/Web.csproj", WEB_CSPROJ)
    _w(tmp_path, "samples/Web/Program.cs", "var b = WebApplication.CreateBuilder(args);\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "samples/Web/Web.csproj"
    assert not _notes(info)


def test_sln_src_web_preferred_over_samples(tmp_path):
    _w(tmp_path, "App.sln", "")
    _w(tmp_path, "src/Web/Web.csproj", WEB_CSPROJ)
    _w(tmp_path, "src/Web/Program.cs", "var b = WebApplication.CreateBuilder(args);\n")
    _w(tmp_path, "samples/X.csproj", WEB_CSPROJ)
    _w(tmp_path, "samples/Program.cs", "var b = WebApplication.CreateBuilder(args);\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "src/Web/Web.csproj"


def test_src_csproj_next_to_root_dockerfile_unchanged(tmp_path):
    # Fix öncesi (HEAD 2bc8d0b) davranış: dotnet, src/Api/Api.csproj, --urls ile çalıştırma.
    _w(tmp_path, "Dockerfile", "FROM mcr.microsoft.com/dotnet/aspnet:8.0\nEXPOSE 8080\n")
    _w(tmp_path, "src/Api/Api.csproj", WEB_CSPROJ)
    _w(tmp_path, "src/Api/Program.cs", "var b = WebApplication.CreateBuilder(args);\n")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "src/Api/Api.csproj"
    assert info.run_command == 'dotnet run --project "src/Api/Api.csproj" --no-launch-profile --urls http://0.0.0.0:8000'
    assert not _notes(info)


def test_broken_csproj_does_not_crash(tmp_path):
    _w(tmp_path, "Cargo.toml", '[package]\nname = "a"\nversion = "0.1.0"\n')
    _w(tmp_path, "src/main.rs", "fn main() {}\n")
    (tmp_path / "examples").mkdir()
    (tmp_path / "examples" / "Bad.csproj").write_bytes(b"\xff\xfe<Project \x00\x00 broken")
    _w(tmp_path, "samples/Half.csproj", "<Project Sdk=")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework in ("rust", "rust_docker")


def test_broken_csproj_alone_does_not_crash(tmp_path):
    (tmp_path / "Bad.csproj").write_bytes(b"\xff\xfe\x00<<<")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
