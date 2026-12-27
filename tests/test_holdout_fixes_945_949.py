"""Fix #945-#949: gorulmemis 70 depoluk olcumde (docs/trial-runs/holdout) bulunan genel nedenler."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import local_secret, named_env_retry
from backend.services.config_templates import _target_name
from backend.services.scope_evidence import not_a_server


def write(root: Path, files: dict) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def info(framework, entrypoint=None, services=(), run_command=""):
    return SimpleNamespace(framework=framework, entrypoint=entrypoint, services=list(services), run_command=run_command)


@pytest.mark.parametrize("name,target", [
    ("database.yml.sample.yaml", "database.yml"), ("config.example.yaml", "config.yaml"),
    ("docker.yaml.sample", "docker.yaml"), ("app.v2.sample.json", "app.v2.json"), ("database.yml", None)])
def test_template_target_name(name, target):
    assert _target_name(name) == target


@pytest.mark.parametrize("line,name", [
    ("django.core.exceptions.ImproperlyConfigured: The SECRET_KEY setting must not be empty.", "SECRET_KEY"),
    ("2026/12/27 12:19:41 JWT_SECRET 未设置或长度不足 32 位，请在环境变量中配置高强度随机密钥", "JWT_SECRET")])
def test_blank_own_secret_is_generated_once(tmp_path, line, name):
    write(tmp_path, {".env.example": f"{name}=\n"})
    run = {}
    env, source = named_env_retry.plan(run, [line], tmp_path, tmp_path, False)
    assert list(env) == [name] and len(env[name]) >= 32 and env[name] not in source
    assert named_env_retry.plan(run, [line], tmp_path, tmp_path, False) is None


@pytest.mark.parametrize("name", ["STRIPE_SECRET_KEY", "DB_PASSWORD", "ADMIN_PASSWORD", "ENCRYPTION_KEY", "API_KEY", "OPENAI_API_KEY"])
def test_foreign_or_user_facing_secret_is_never_invented(tmp_path, name):
    assert local_secret.blank_own([name], tmp_path) == {}


GEM = {"x.gemspec": "", "lib/x.rb": "module X; end", "Gemfile": "gem 'rails'\n"}


def test_gem_without_app_is_library(tmp_path):
    assert not_a_server(write(tmp_path, GEM), info("ruby_rails_docker"))[0] == "library"


@pytest.mark.parametrize("extra", [
    {"config.ru": "run X"}, {"config/application.rb": ""}, {"test/dummy/config/application.rb": ""},
    {"bin/rails": ""}, {"app.rb": "require 'sinatra'\n"}, {"Dockerfile": "FROM ruby:3\nEXPOSE 3000\nCMD [\"rackup\"]\n"}])
def test_gem_with_app_is_still_tried(tmp_path, extra):
    assert not_a_server(write(tmp_path, {**GEM, **extra}), info("ruby_rack_docker")) is None


def rust(deps="", main="use std::env;\nfn main() { let a = env::args_os(); }"):
    return {"Cargo.toml": f'[package]\nname = "x"\nversion = "0.1.0"\n[dependencies]\n{deps}\n', "src/main.rs": main}


def test_rust_argument_tool_is_cli(tmp_path):
    assert not_a_server(write(tmp_path, rust('swc_core = "1"')), info("rust"))[0] == "cli"


@pytest.mark.parametrize("files", [
    rust('tokio = "1"'), rust('x = { package = "my-web-thing", version = "1" }'),
    rust(main="use std::net::TcpListener;\nfn main() { std::env::args(); }"), rust(main="fn main() {}"),
    {"Cargo.toml": "bozuk ["}])
def test_rust_without_proof_is_still_tried(tmp_path, files):
    assert not_a_server(write(tmp_path, files), info("rust")) is None


def workspace(dep):
    return {"Cargo.toml": '[workspace]\nmembers = ["a", "b", "lsp"]\n[workspace.dependencies]\nb = { path = "b" }\n',
            "a/Cargo.toml": '[package]\nname = "a"\n[dependencies]\nb = { workspace = true }\n',
            "a/src/main.rs": "fn main() { std::env::args(); }",
            "b/Cargo.toml": f'[package]\nname = "b"\n[dependencies]\n{dep}\n', "b/src/lib.rs": "",
            "lsp/Cargo.toml": '[package]\nname = "lsp"\n[dependencies]\ntokio = "1"\n', "lsp/src/main.rs": "fn main() {}"}


@pytest.mark.parametrize("dep,verdict", [('serde = "1"', True), ('axum = "0.8"', False)])
def test_rust_workspace_uses_only_the_started_crate_and_its_local_dependencies(tmp_path, dep, verdict):
    found = not_a_server(write(tmp_path, workspace(dep)), info("rust", run_command="PORT=1 cargo run -p a --bin a"))
    assert bool(found) is verdict


def dotnet(ref="", code="class P { static int Main(string[] args) => 0; }", lib="class L {}"):
    return {"a/a.csproj": f'<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><ProjectReference Include="..\\b\\b.csproj" />{ref}</ItemGroup></Project>',
            "a/P.cs": code, "b/b.csproj": '<Project Sdk="Microsoft.NET.Sdk"></Project>', "b/L.cs": lib}


def test_dotnet_console_tool_is_cli(tmp_path):
    assert not_a_server(write(tmp_path, dotnet()), info("dotnet", "a/a.csproj"))[0] == "cli"


@pytest.mark.parametrize("files", [
    dotnet(ref='<PackageReference Include="EmbedIO" Version="3" />'), dotnet(lib="var l = new HttpListener();"),
    dotnet(code='System.Console.WriteLine("merhaba");')])
def test_dotnet_without_proof_is_still_tried(tmp_path, files):
    assert not_a_server(write(tmp_path, files), info("dotnet", "a/a.csproj")) is None


def test_second_service_blocks_the_decision(tmp_path):
    assert not_a_server(write(tmp_path, GEM), info("ruby_rails", services=[1, 2])) is None
