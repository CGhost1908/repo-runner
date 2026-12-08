"""Ekosistemler arası öncelik matrisi: StackDetector.analyze birden çok işaretleyici bir aradayken kimi seçer.

Sıra (backend/services/detector.py): backstage :51 → Node CLI :54 → Node kütüphane :59 → GAE :63 →
_analyze_raw (Python :301 → .NET :344 → polyglot :351 → Node :357 → frontend alt klasörü :400 →
static_html :415 → çıplak Dockerfile) → browser_extension :73 → Fix #75 cli :78 → Python kütüphane :85 →
Python cli :88 → node_era :91.

Ağ, docker ya da gerçek alt süreç yok: araç bulunurluğu (go/cargo/docker) ve Node sürümü sabitlenir,
subprocess çağrıları yakalanıp testin sonunda sıfır olduğu doğrulanır.
"""
import json
import subprocess

import pytest

from backend.services import node_pm
from backend.services.detector import StackDetector
from backend.services.env_manager import EnvManager

FAKE_TOOLS = {"go", "cargo", "docker"}

GO_MOD = "module example.com/x\n\ngo 1.22\n"
GO_MAIN = 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8080", nil) }\n'
CARGO_AXUM = (
    '[package]\nname = "x"\nversion = "0.1.0"\nedition = "2021"\n\n'
    '[dependencies]\naxum = "0.7"\ntokio = { version = "1", features = ["full"] }\n'
)
RUST_MAIN = "#[tokio::main]\nasync fn main() { let _app = axum::Router::new(); }\n"
EXPRESS_PKG = {"name": "x", "scripts": {"start": "node server.js"}, "dependencies": {"express": "^4.19.0"}}
FLASK_APP = "from flask import Flask\napp = Flask(__name__)\n"


@pytest.fixture(autouse=True)
def _hermetic(monkeypatch):
    calls = []

    def _no_subprocess(*args, **kwargs):
        calls.append(args[:1])
        raise AssertionError(f"gerçek alt süreç çağrıldı: {args[:1]}")

    monkeypatch.setattr("backend.services.polyglot.shutil.which",
                        lambda tool: f"/fake/bin/{tool}" if tool in FAKE_TOOLS else None)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 22)
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: None))
    for name in ("run", "Popen", "check_output", "call", "check_call"):
        monkeypatch.setattr(subprocess, name, _no_subprocess)
    yield
    assert calls == []


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")


def _tree(root, files):
    for rel, text in files.items():
        _w(root, rel, text)
    return root


# --- 1-3: yalnızca geliştirme/doküman aracı içeren requirements.txt depoyu Python'a çekiyor (Açık iş) ---

@pytest.mark.xfail(strict=True, reason="Açık iş: find_python_service_dir (stack_info.py:47-50) içeriğe bakmadan "
                   "requirements.txt'yi Python servisi sayar; detector.py:301 polyglot'tan (:351) önce döner")
def test_p01_go_main_with_docs_only_requirements_is_go(tmp_path):
    _tree(tmp_path, {"go.mod": GO_MOD, "main.go": GO_MAIN, "requirements.txt": "mkdocs\npre-commit\n"})
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework in ("go", "go_docker")
    assert "go run" in (info.run_command or "")


@pytest.mark.xfail(strict=True, reason="Açık iş: maturin/pytest-only requirements.txt Rust/axum deposunu "
                   "generic_python'a çeker (stack_info.py:47-50 → detector.py:301)")
def test_p02_rust_axum_with_maturin_pytest_requirements_is_rust(tmp_path):
    _tree(tmp_path, {"Cargo.toml": CARGO_AXUM, "src/main.rs": RUST_MAIN, "requirements.txt": "maturin\npytest\n"})
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework in ("rust", "rust_docker")
    assert "cargo run" in (info.run_command or "")


@pytest.mark.xfail(strict=True, reason="Açık iş: black-only requirements.txt Express deposunu generic_python "
                   "yapar, Node yalnızca ikinci servis olur (stack_info.py:47-50 → detector.py:301-336)")
def test_p03_express_with_black_only_requirements_is_node(tmp_path):
    _tree(tmp_path, {"package.json": EXPRESS_PKG, "server.js": "require('express')().listen(3000)\n",
                     "requirements.txt": "black\n"})
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "node"
    assert "npm start" in (info.run_command or "")


@pytest.mark.parametrize("files, framework, run_part", [
    ({"go.mod": GO_MOD, "main.go": GO_MAIN}, "go", "go run"),
    ({"Cargo.toml": CARGO_AXUM, "src/main.rs": RUST_MAIN}, "rust", "cargo run"),
    ({"package.json": EXPRESS_PKG, "server.js": "require('express')().listen(3000)\n"}, "node", "npm start"),
], ids=["go", "rust", "express"])
def test_p01_03_control_same_tree_without_requirements(tmp_path, files, framework, run_part):
    """Kontrol: 1-3'teki ağaçlar requirements.txt olmadan doğru algılanıyor; tek fark o dosya."""
    info = StackDetector().analyze(_tree(tmp_path, files), 8000)
    assert info.framework == framework
    assert run_part in (info.run_command or "")


# --- 4-14 ---

def test_p04_flask_backend_plus_vite_frontend_two_services(tmp_path):
    _tree(tmp_path, {
        "app.py": FLASK_APP + "\nif __name__ == '__main__':\n    app.run()\n",
        "requirements.txt": "flask\n",
        "frontend/package.json": {"name": "fe", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "^5.0.0"}},
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "flask"
    assert "flask --app app.py run" in info.run_command
    assert [(s["role"], s["framework"], s["working_dir"]) for s in info.services] == [
        ("backend", "flask", "."), ("frontend", "vite", "frontend")]
    assert "npm run dev" in info.services[1]["run_command"]


def test_p05_dotnet_web_csproj_beats_root_vite_package_json(tmp_path):
    _tree(tmp_path, {
        "Web.csproj": '<Project Sdk="Microsoft.NET.Sdk.Web">\n'
                      "<PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n</Project>\n",
        "Program.cs": "var app = WebApplication.Create(args);\napp.Run();\n",
        "package.json": {"name": "x", "private": True, "scripts": {"dev": "vite ClientApp"},
                         "devDependencies": {"vite": "^5.0.0"}},
        "ClientApp/index.html": "<html></html>\n",
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "dotnet"
    assert info.run_command.startswith('dotnet run --project "Web.csproj"')


def test_p06_go_beats_dockerfile(tmp_path):
    _tree(tmp_path, {
        "go.mod": GO_MOD, "main.go": GO_MAIN,
        "Dockerfile": 'FROM golang:1.22\nCOPY . .\nRUN go build -o /app .\nEXPOSE 8080\nCMD ["/app"]\n',
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework in ("go", "go_docker")
    assert "go run" in info.run_command and "docker build" not in info.run_command


def test_p07_bare_dockerfile_expose_3000(tmp_path):
    _tree(tmp_path, {"Dockerfile": 'FROM node:20\nCOPY . .\nEXPOSE 3000\nCMD ["node", "server.js"]\n'})
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "dockerfile"
    assert info.run_command.startswith("docker run") and "-p 8000:3000" in info.run_command


def test_p08_index_html_only_is_static_html(tmp_path):
    _tree(tmp_path, {"index.html": "<html><body>hi</body></html>\n"})
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "static_html"
    assert info.run_command == "python -m http.server 8000"


def test_p09_gae_python39_app_yaml_with_flask_stays_flask(tmp_path):
    """Tasarım kararı: python3x runtime'lı app.yaml modern GAE'dir, Flask yerelde çalışır → gae_platform değil."""
    _tree(tmp_path, {
        "app.yaml": "runtime: python39\nhandlers:\n- url: /.*\n  script: auto\n",
        "main.py": FLASK_APP, "requirements.txt": "flask\n",
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "flask"
    assert "flask --app main.py run" in info.run_command


def test_p09b_legacy_gae_python27_beats_flask(tmp_path):
    _tree(tmp_path, {
        "app.yaml": "runtime: python27\napi_version: 1\nthreadsafe: true\nhandlers:\n- url: /.*\n  script: main.app\n",
        "main.py": FLASK_APP, "requirements.txt": "flask\n",
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "gae_platform"
    assert info.run_command is None


def test_p10_node_cli_bin_beats_python_requirements(tmp_path):
    _tree(tmp_path, {
        "package.json": {"name": "x", "bin": {"xtool": "bin/x.js"}, "dependencies": {"commander": "^11.0.0"}},
        "bin/x.js": "#!/usr/bin/env node\n", "requirements.txt": "requests\n",
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "cli"
    assert info.run_command is None
    assert any(d.startswith("node_cli:") for d in info.detected_files)


def test_p11_backstage_beats_python_requirements(tmp_path):
    _tree(tmp_path, {
        "backstage.json": '{"version": "1.20.0"}\n', "yarn.lock": "",
        "app-config.yaml": "app:\n  title: x\nbackend:\n  baseUrl: http://localhost:7007\n",
        "package.json": {"name": "root", "private": True, "workspaces": {"packages": ["packages/*"]},
                         "scripts": {"dev": "backstage-cli repo start"},
                         "devDependencies": {"@backstage/cli": "^0.25.0"}},
        "requirements.txt": "mkdocs-techdocs-core\n",
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "backstage"
    assert info.run_command == "yarn dev"


def test_p12_mv3_manifest_with_vite_dev_is_browser_extension(tmp_path):
    _tree(tmp_path, {
        "manifest.json": {"manifest_version": 3, "name": "x", "version": "1", "action": {},
                          "permissions": ["storage"]},
        "package.json": {"name": "x", "private": True, "scripts": {"dev": "vite"},
                         "devDependencies": {"vite": "^5.0.0"}},
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "browser_extension"
    assert info.run_command is None
    assert "manifest_version=3" in info.detected_files[0]


def test_p13_pyproject_console_script_plus_go_mod_without_main_is_library(tmp_path):
    """Tasarım kararı (mevcut davranış sabitlendi): Python :301'de kazanır, main.go'suz go.mod hiç bakılmaz;
    console script'li ama giriş noktasız paket _is_python_library (:85) _is_python_cli'den (:88) önce
    geldiği için 'cli' değil 'library' olur. İkisi de koşturulmayan durum, kullanıcıya etkisi aynı."""
    _tree(tmp_path, {
        "pyproject.toml": '[project]\nname = "x"\nversion = "0.1"\ndependencies = ["requests"]\n\n'
                          '[project.scripts]\nx = "x.cli:main"\n',
        "x/__init__.py": "", "x/cli.py": "def main():\n    pass\n",
        "go.mod": GO_MOD,
    })
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "library"
    assert info.run_command is None
    assert info.detected_files == ["pyproject.toml"]


def test_p14_empty_folder_is_unknown_without_crash(tmp_path):
    info = StackDetector().analyze(tmp_path, 8000)
    assert info.framework == "unknown"
    assert info.run_command is None
    assert info.services == []
