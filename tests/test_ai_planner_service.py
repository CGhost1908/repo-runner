"""AIPlanner.plan servis birim testleri (agsiz, alt-surecsiz, tmp_path tabanli).

Not: backend/services/ai_planner.py kural tabanli bir planlayicidir (LLM/HTTP/SDK cagrisi yok).
Mevcut tests/test_ai_planner_parse.py icindeki testleri tekrarlamadan repo tarama/budama,
katman onceligi, Node/Python/Docker/STATIC_PAGE_DIRS dallari ve komut/gunluk tutarliligini sinar.
"""
import pytest

from backend.services.ai_planner import AIPlanner, STATIC_PAGE_DIRS


def _write_files(root, files: dict[str, str]) -> None:
    for rel, content in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


# --- 1. Repo tarama ve budama ---------------------------------------------------------------------

@pytest.mark.parametrize(
    "skip_dir",
    ["node_modules", ".git", ".venv", "test", "tests", "docs", "dist", "build"],
)
def test_csproj_scan_skips_repo_skip_dirs_and_test_dir(tmp_path, skip_dir):
    _write_files(tmp_path, {f"{skip_dir}/Demo/Demo.csproj": "<Project/>"})
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.framework == "no_web_entry"


def test_root_scan_hides_dot_prefixed_entries_and_caps_at_ten(tmp_path):
    (tmp_path / ".env").write_text("A=1", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("*.pyc", encoding="utf-8")
    (tmp_path / ".hidden_dir").mkdir()
    for i in range(12):
        (tmp_path / f"item_{i:02d}.txt").write_text("x", encoding="utf-8")

    _, logs = AIPlanner().plan(tmp_path, port=8000)
    scan_line = next(line for line in logs if "Root directory scanned files:" in line)
    listed = [part.strip() for part in scan_line.split(":", 1)[1].split(",") if part.strip()]

    assert len(listed) == 10
    assert all(not name.startswith(".") for name in listed)


def test_readme_presence_and_absence_in_decision_logs(tmp_path):
    _, logs_without = AIPlanner().plan(tmp_path, port=8000)
    assert not any("README.md analyzed" in line for line in logs_without)

    (tmp_path / "README.md").write_text("# Demo", encoding="utf-8")
    _, logs_with = AIPlanner().plan(tmp_path, port=8000)
    assert any("README.md analyzed" in line for line in logs_with)


# --- 2. Katman / cerceve oncelik sirasi -----------------------------------------------------------

@pytest.mark.parametrize(
    "files,expected_framework",
    [
        ({"App.csproj": "<Project/>", "index.html": "<html/>"}, "dotnet"),
        ({"index.html": "<html/>", "package.json": "{}"}, "static_html"),
        ({"package.json": "{}", "main.py": "print(1)"}, "node_ai"),
        ({"main.py": "print(1)", "Dockerfile": "FROM python:3.12"}, "python_ai"),
        ({"Dockerfile": "FROM nginx:alpine", "site/index.html": "<h1/>"}, "docker_native"),
        ({"site/index.html": "<h1/>"}, "static_html"),
    ],
)
def test_framework_precedence_order(tmp_path, files, expected_framework):
    _write_files(tmp_path, files)
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.framework == expected_framework


# --- 3. Node.js giris noktasi ve install_command --------------------------------------------------

@pytest.mark.parametrize(
    "files,expected_entry",
    [
        ({"package.json": "{}", "server.js": "", "app.js": "", "index.js": ""}, "server.js"),
        ({"package.json": "{}", "app.js": "", "index.js": ""}, "app.js"),
        ({"package.json": "{}"}, "index.js"),
    ],
)
def test_node_entrypoint_selection_priority(tmp_path, files, expected_entry):
    _write_files(tmp_path, files)
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.framework == "node_ai"
    assert info.entrypoint == expected_entry
    assert info.run_command == f"node {expected_entry}"


@pytest.mark.parametrize(
    "files,expected_install,expected_entry",
    [
        ({"package.json": "{}", "server.js": ""}, "npm install", "server.js"),
        ({"server.js": ""}, None, "server.js"),
        ({"app.js": ""}, None, "app.js"),
    ],
)
def test_node_install_command_depends_on_package_json(tmp_path, files, expected_install, expected_entry):
    _write_files(tmp_path, files)
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.framework == "node_ai"
    assert info.install_command == expected_install
    assert info.entrypoint == expected_entry


# --- 4. Python giris noktasi onceligi ve requirements.txt -----------------------------------------

@pytest.mark.parametrize(
    "files,expected_entry",
    [
        ({"main.py": "", "app.py": "", "server.py": "", "run.py": "", "manage.py": "", "zeta.py": ""}, "main.py"),
        ({"app.py": "", "server.py": "", "run.py": "", "manage.py": "", "zeta.py": ""}, "app.py"),
        ({"server.py": "", "run.py": "", "manage.py": "", "zeta.py": ""}, "server.py"),
        ({"run.py": "", "manage.py": "", "zeta.py": ""}, "run.py"),
        ({"manage.py": "", "zeta.py": ""}, "manage.py"),
        ({"zeta.py": ""}, "zeta.py"),
    ],
)
def test_python_entrypoint_priority_order(tmp_path, files, expected_entry):
    _write_files(tmp_path, files)
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.framework == "python_ai"
    assert info.entrypoint == expected_entry
    assert info.run_command == f"python {expected_entry} --port 8000"


def test_python_ignores_nested_py_files_and_checks_requirements(tmp_path):
    _write_files(tmp_path, {"pkg/main.py": "print('nested')"})
    nested_info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert nested_info.framework == "no_web_entry"

    _write_files(tmp_path, {"custom.py": "print('root')"})
    no_req_info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert no_req_info.framework == "python_ai"
    assert no_req_info.install_command is None

    _write_files(tmp_path, {"requirements.txt": "flask\n"})
    with_req_info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert with_req_info.install_command == "pip install -r requirements.txt"


# --- 5. Dockerfile tek basina dali ve has_dockerfile bayragi ---------------------------------------

def test_dockerfile_standalone_branch_returns_docker_native(tmp_path):
    _write_files(tmp_path, {"Dockerfile": "FROM python:3.12-slim\n"})
    info, logs = AIPlanner().plan(tmp_path, port=9000)
    assert info.framework == "docker_native"
    assert info.is_standard is False
    assert info.install_command == "docker build -t repo_runner_app ."
    assert info.run_command == "docker run -p 9000:9000 repo_runner_app"
    assert info.has_dockerfile is True
    assert info.entrypoint == "Dockerfile"
    assert any("Dockerfile detected" in line for line in logs)


@pytest.mark.parametrize(
    "files,expected_framework",
    [
        ({"Api.csproj": "<Project/>"}, "dotnet"),
        ({"index.html": "<html/>"}, "static_html"),
        ({"package.json": "{}"}, "node_ai"),
        ({"main.py": ""}, "python_ai"),
    ],
)
def test_has_dockerfile_flag_propagates_to_higher_priority_branches(tmp_path, files, expected_framework):
    _write_files(tmp_path, files)
    info_without, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info_without.framework == expected_framework
    assert info_without.has_dockerfile is False

    _write_files(tmp_path, {"Dockerfile": "FROM scratch\n"})
    info_with, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info_with.framework == expected_framework
    assert info_with.has_dockerfile is True


# --- 6. STATIC_PAGE_DIRS oncelik sirasi ve dosya-degil korumasi -----------------------------------

@pytest.mark.parametrize("idx", range(len(STATIC_PAGE_DIRS) - 1))
def test_static_page_dirs_priority_order(tmp_path, idx):
    higher = STATIC_PAGE_DIRS[idx]
    lower = STATIC_PAGE_DIRS[idx + 1]
    _write_files(tmp_path, {f"{higher}/index.html": "<h1/>", f"{lower}/index.html": "<h1/>"})
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.framework == "static_html"
    assert info.entrypoint == f"{higher}/index.html"
    assert info.run_command == f"python -m http.server 8000 --directory {higher}"
    assert info.has_dockerfile is False


def test_static_page_dirs_ignores_non_file_index_html(tmp_path):
    (tmp_path / "site" / "index.html").mkdir(parents=True)
    info_only_dir, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info_only_dir.framework == "no_web_entry"

    _write_files(tmp_path, {"docs/index.html": "<h1/>"})
    info_fallback, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info_fallback.framework == "static_html"
    assert info_fallback.entrypoint == "docs/index.html"


# --- 7. Komut / port / gunluk tutarliligi ve xfail ------------------------------------------------

def test_command_port_and_decision_logs_consistency(tmp_path):
    node_dir = tmp_path / "node_repo"
    node_dir.mkdir()
    _write_files(node_dir, {"package.json": "{}", "server.js": ""})
    node_info, node_logs = AIPlanner().plan(node_dir, port=7001)
    assert node_info.run_command == "node server.js"
    assert any("PORT=7001 node server.js" in line for line in node_logs)

    py_dir = tmp_path / "py_repo"
    py_dir.mkdir()
    _write_files(py_dir, {"app.py": ""})
    py_info, py_logs = AIPlanner().plan(py_dir, port=7001)
    assert py_info.run_command == "python app.py --port 7001"
    assert any("python app.py on port 7001" in line for line in py_logs)

    static_dir = tmp_path / "static_repo"
    static_dir.mkdir()
    _write_files(static_dir, {"public/index.html": "<h1/>"})
    static_info, static_logs = AIPlanner().plan(static_dir, port=7001)
    assert static_info.run_command == "python -m http.server 7001 --directory public"
    assert static_info.has_dockerfile is False
    assert any("[AI Warning]" in line and "public/" in line for line in static_logs)


def test_dotnet_csproj_with_spaces_quotes_run_command_project_path(tmp_path):
    _write_files(tmp_path, {"src/My App/My App.csproj": "<Project Sdk=\"Microsoft.NET.Sdk.Web\"/>"})
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.install_command == 'dotnet build "src/My App/My App.csproj"'
    assert '--project "src/My App/My App.csproj"' in info.run_command


# --- 8. Fix #114: bosluklu .csproj yolunun run_command icinde tirnaklanmasi -------------------------

def test_dotnet_csproj_without_spaces_run_command_has_no_quotes(tmp_path):
    _write_files(tmp_path, {"src/WebApp/WebApp.csproj": "<Project Sdk=\"Microsoft.NET.Sdk.Web\"/>"})
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.run_command == (
        "dotnet run --project src/WebApp/WebApp.csproj --no-launch-profile --urls http://0.0.0.0:8000"
    )
    assert '"' not in info.run_command and "'" not in info.run_command
    assert info.entrypoint == "src/WebApp/WebApp.csproj"


def test_dotnet_csproj_with_spaces_run_command_splits_into_correct_argv(tmp_path):
    import shlex

    _write_files(tmp_path, {"src/My App/My App.csproj": "<Project Sdk=\"Microsoft.NET.Sdk.Web\"/>"})
    info, _ = AIPlanner().plan(tmp_path, port=5005)
    assert info.run_command == (
        'dotnet run --project "src/My App/My App.csproj" --no-launch-profile --urls http://0.0.0.0:5005'
    )
    argv = shlex.split(info.run_command, posix=True)
    assert argv == [
        "dotnet", "run", "--project", "src/My App/My App.csproj",
        "--no-launch-profile", "--urls", "http://0.0.0.0:5005",
    ]
    assert argv[argv.index("--project") + 1] == "src/My App/My App.csproj"
    assert info.entrypoint == "src/My App/My App.csproj"


def test_dotnet_sln_only_run_command_has_no_project_flag(tmp_path):
    _write_files(tmp_path, {"My Solution.sln": ""})
    info, _ = AIPlanner().plan(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert "--project" not in info.run_command
    assert info.run_command == "dotnet run --no-launch-profile --urls http://0.0.0.0:8000"
    assert info.install_command == "dotnet build"
    assert info.entrypoint == "."
