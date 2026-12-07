from pathlib import Path

from backend.services import polyglot
from backend.services.env_manager import EnvManager
from backend.services.node_pm import adapt_commands, detect_package_manager


def _write(root: Path, name: str, text: str = "") -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


def test_go_repo_targets_cmd_main(tmp_path):
    _write(tmp_path, "go.mod", "module x")
    _write(tmp_path, "cmd/server/main.go", 'http.ListenAndServe(":8080", nil)')
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["framework"] == "go"
    assert plan["run"] == "go run ./cmd/server"


def test_gemfileless_sinatra_detected(tmp_path):
    _write(tmp_path, "app.rb", "require 'sinatra'\nget('/') { 'hi' }")
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["framework"] == "ruby_rack"
    assert "ruby -I . app.rb" in plan["run"]


def test_infer_port_from_expose_then_base_image(tmp_path):
    _write(tmp_path, "Dockerfile", "FROM php:5.6-apache\nCOPY . /var/www/html")
    assert polyglot.infer_app_port(tmp_path) == 80
    _write(tmp_path, "Dockerfile", "FROM node\nEXPOSE 3000")
    assert polyglot.infer_app_port(tmp_path) == 3000


def test_infer_port_from_source_literal(tmp_path):
    _write(tmp_path, "main.rs", 'let addr = "0.0.0.0:4000";')
    assert polyglot.infer_app_port(tmp_path) == 4000


def test_container_uses_explicit_port_when_command_sets_it(tmp_path):
    _write(tmp_path, "main.go", 'r.Run(":3000")')
    cmd = polyglot._containerize(tmp_path, 9001, "ruby:3", None, "ruby app.rb -p 9001")
    assert "-p 9001:9001" in cmd


def test_package_manager_from_lockfile_and_field(tmp_path):
    _write(tmp_path, "package.json", "{}")
    assert detect_package_manager(tmp_path) == "npm"
    _write(tmp_path, "pnpm-lock.yaml")
    assert detect_package_manager(tmp_path) == "pnpm"
    _write(tmp_path, "package.json", '{"packageManager": "yarn@3.6.1"}')
    assert detect_package_manager(tmp_path) == "yarn"
    assert adapt_commands({"install_command": "npm install", "run_command": "PORT=1 npm start"}, "yarn") == \
        {"install_command": "yarn install", "run_command": "PORT=1 yarn start"}


def test_python_version_pin_file_wins(tmp_path):
    _write(tmp_path, ".python-version", "3.10.4\n")
    assert EnvManager().pick_python_version(tmp_path) == "3.10"


def test_unpinned_requirements(tmp_path):
    _write(tmp_path, "requirements.txt", "flask==2.0.0\n# c\n-r other.txt\n")
    assert not EnvManager.has_unpinned_requirements(tmp_path / "requirements.txt")
    _write(tmp_path, "requirements.txt", "flask==2.0.0\nfastapi\n")
    assert EnvManager.has_unpinned_requirements(tmp_path / "requirements.txt")


def test_compose_infra_services_parsed(tmp_path):
    from backend.services import sidecars
    _write(tmp_path, "docker-compose.yaml", """
services:
  db:
    image: mysql:8
    environment: [MYSQL_ROOT_PASSWORD=pw, "X=${UNSET}"]
    ports: ["3306:3306"]
  web:
    build: .
    ports: ["8080:8080"]
  cache:
    image: redis:7
""")
    infra = sidecars.infra_services(tmp_path)
    assert [s["name"] for s in infra] == ["db", "cache"]
    assert infra[0]["env"] == ["MYSQL_ROOT_PASSWORD=pw"] and infra[0]["ports"] == [3306]
    cmd = ["docker", "run", "--rm", "-p", "9000:8080", "golang:1"]
    assert sidecars.published_ports(cmd) == [(9000, 8080)]
    joined = sidecars.join_pod(cmd, tmp_path, infra)
    assert "-p" not in joined and "--add-host" not in joined and "container:" in " ".join(joined) and joined[-1] == "golang:1"


def test_chained_dev_script_forwards_args_to_last_step(tmp_path):
    from backend.services.node_pm import expand_chained_script
    (tmp_path / "package.json").write_text(
        '{"scripts": {"dev": "npm run check-env && npm run dev:sveltekit"}}', encoding="utf-8")
    out = expand_chained_script("npm run dev -- --port 9 --host 0.0.0.0", tmp_path / "package.json")
    assert out == "npm run check-env && npm run dev:sveltekit -- --port 9 --host 0.0.0.0"
    assert expand_chained_script("npm start", tmp_path / "package.json") == "npm start"


def test_hugo_site_detected(tmp_path):
    from backend.services.polyglot import _plan
    (tmp_path / "config.yaml").write_text("title: x", encoding="utf-8")
    (tmp_path / "content").mkdir()
    (tmp_path / "themes").mkdir()
    plan = _plan(tmp_path, 9000)
    assert plan["framework"] == "hugo" and "--port 9000" in plan["run"]


def test_node_library_is_not_runnable(tmp_path):
    from backend.services.detector import StackDetector
    (tmp_path / "package.json").write_text(
        '{"name": "lib", "main": "lib/index.js", "scripts": {"test": "jest", "prepare": "babel src"}}', encoding="utf-8")
    assert StackDetector()._is_node_library(tmp_path)
    (tmp_path / "package.json").write_text(
        '{"name": "app", "main": "index.js", "scripts": {"start": "node index.js"}}', encoding="utf-8")
    assert not StackDetector()._is_node_library(tmp_path)


def test_python_library_is_not_runnable(tmp_path):
    from backend.services.detector import StackDetector, StackInfo
    info = StackInfo(framework="generic_python", is_standard=False, install_command="pip install .", run_command=None, has_dockerfile=False)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "lib"\ndependencies = ["numpy"]\n', encoding="utf-8")
    assert StackDetector._is_python_library(tmp_path, info)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "app"\ndependencies = ["flask>=2"]\n', encoding="utf-8")
    assert not StackDetector._is_python_library(tmp_path, info)


def test_jekyll_site_detected(tmp_path):
    (tmp_path / "Gemfile").write_text('source "https://rubygems.org"\ngem "jekyll", "~> 4.3"\n', encoding="utf-8")
    plan = polyglot._plan(tmp_path, 4000)
    assert plan["framework"] == "jekyll" and "jekyll serve" in plan["run"] and "4000" in plan["run"]


def test_node_library_monorepo_is_not_runnable(tmp_path):
    from backend.services.detector import StackDetector
    (tmp_path / "package.json").write_text(
        '{"private": true, "workspaces": ["packages/*"], "scripts": {"build": "tsc -b"}}', encoding="utf-8")
    (tmp_path / "packages" / "core").mkdir(parents=True)
    (tmp_path / "packages" / "core" / "package.json").write_text('{"name": "core", "scripts": {"test": "x"}}', encoding="utf-8")
    assert StackDetector._is_node_library(tmp_path)
    (tmp_path / "packages" / "core" / "package.json").write_text('{"scripts": {"dev": "vite"}}', encoding="utf-8")
    assert not StackDetector._is_node_library(tmp_path)


def test_posix_script_env_on_windows_only():
    import os
    from backend.services.node_pm import posix_script_env
    env = posix_script_env()
    if os.name == "nt":
        assert env["pnpm_config_shell_emulator"] == "true" and env["npm_config_shell_emulator"] == "true"
        assert "System32" not in env.get("npm_config_script_shell", "")
    else:
        assert env == {}


def test_cargo_workspace_picks_server_binary_over_client(tmp_path):
    _write(tmp_path, "Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n')
    _write(tmp_path, "crates/toolgate-client/Cargo.toml", '[package]\nname = "toolgate-client"\n[dependencies]\nreqwest = "0.12"\n')
    _write(tmp_path, "crates/toolgate-client/src/main.rs", "fn main() {}")
    _write(tmp_path, "crates/toolgate/Cargo.toml", '[package]\nname = "toolgate"\n[dependencies]\naxum = "0.7"\n')
    _write(tmp_path, "crates/toolgate/src/main.rs", "fn main() {}")
    assert polyglot._cargo_run(tmp_path) == "cargo run -p toolgate --bin toolgate"


def test_cargo_single_package_and_default_run_keep_plain_cargo_run(tmp_path):
    _write(tmp_path, "Cargo.toml", '[package]\nname = "app"\n')
    _write(tmp_path, "src/main.rs", "fn main() {}")
    assert polyglot._cargo_run(tmp_path) == "cargo run"
    _write(tmp_path, "Cargo.toml", '[package]\nname = "app"\ndefault-run = "app"\n')
    _write(tmp_path, "src/bin/cli.rs", "fn main() {}")
    assert polyglot._cargo_run(tmp_path) == "cargo run"


def test_cargo_package_with_bins_picks_server_name(tmp_path):
    _write(tmp_path, "Cargo.toml", '[package]\nname = "kit"\n')
    _write(tmp_path, "src/bin/kit-cli.rs", "fn main() {}")
    _write(tmp_path, "src/bin/kit-server.rs", "fn main() {}")
    assert polyglot._cargo_run(tmp_path) == "cargo run -p kit --bin kit-server"


def test_python_cli_with_console_script_is_out_of_scope(tmp_path):
    from backend.services.detector import StackDetector, StackInfo
    _write(tmp_path, "pyproject.toml", '[project]\nname = "prtabs"\ndependencies = ["rich"]\n\n[project.scripts]\nprtabs = "prtabs.cli:main"\n')
    info = StackInfo(framework="generic_python", is_standard=True, install_command="pip install .",
                     run_command="python main.py --port 8000", has_dockerfile=False)
    assert StackDetector._is_python_cli(tmp_path, info)
    _write(tmp_path, "pyproject.toml", '[project]\nname = "svc"\ndependencies = ["fastapi"]\n\n[project.scripts]\nsvc = "svc:main"\n')
    assert not StackDetector._is_python_cli(tmp_path, info)


def test_single_python_script_cli_without_package_metadata(tmp_path):
    from backend.services.detector import StackDetector, StackInfo
    info = StackInfo(framework="unknown", is_standard=False, install_command=None, run_command=None, has_dockerfile=False)
    _write(tmp_path, "tool.py", "import argparse\nparser = argparse.ArgumentParser()\n")
    assert StackDetector._is_python_cli(tmp_path, info)
    _write(tmp_path, "server.py", "from http.server import HTTPServer\n")
    assert not StackDetector._is_python_cli(tmp_path, info)
