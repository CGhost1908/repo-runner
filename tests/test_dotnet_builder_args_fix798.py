"""Fix #798: komut satirini okumayan .NET uygulamasinin adresi ortamdan verilir (OpenReservation)."""
import json

import pytest

from backend.services import dotnet_builder_args as rule


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "Web"
    (folder / "Properties").mkdir(parents=True)
    (folder / "Web.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk.Web"/>', encoding="utf-8")
    profiles = {"IIS Express": {"commandName": "IISExpress", "environmentVariables": {"X": "iis"}},
                "Web": {"commandName": "Project", "applicationUrl": "http://localhost:65026/",
                        "environmentVariables": {"ASPNETCORE_ENVIRONMENT": "Staging", "MODE": "a", "BAD": "$(rm x)"}}}
    (folder / "Properties" / "launchSettings.json").write_text(json.dumps({"profiles": profiles}), encoding="utf-8-sig")
    return folder / "Web.csproj"


@pytest.mark.parametrize("call", ["CreateBuilder()", "CreateSlimBuilder( )"])
def test_address_comes_from_the_environment(project, call):
    (project.parent / "Program.cs").write_text(f"var b = WebApplication.{call};", encoding="utf-8")
    assert rule.container_env(project, 8301) == {
        "ASPNETCORE_ENVIRONMENT": "Staging", "MODE": "a", "ASPNETCORE_URLS": "http://0.0.0.0:8301"}


@pytest.mark.parametrize("source", ["var b = WebApplication.CreateBuilder(args);", "// WebApplication.CreateBuilder()\n",
                                    "Host.CreateDefaultBuilder(args)"])
def test_other_projects_are_untouched(project, source):
    (project.parent / "Program.cs").write_text(source, encoding="utf-8")
    assert rule.container_env(project, 8301) is None


def test_missing_profile_defaults_to_development(project):
    (project.parent / "Properties" / "launchSettings.json").unlink()
    (project.parent / "Program.cs").write_text("WebApplication.CreateBuilder()", encoding="utf-8")
    assert rule.container_env(project, 80)["ASPNETCORE_ENVIRONMENT"] == "Development"


def test_container_command_binds_through_the_environment(tmp_path, monkeypatch):
    from tests import test_dotnet_docker_fix135 as base
    base._env(monkeypatch)
    base._proj(tmp_path, "net11.0")
    (tmp_path / "src" / "Api" / "Program.cs").write_text("var b = WebApplication.CreateSlimBuilder();", encoding="utf-8")
    command = base.dd.maybe_containerize(base._info(), tmp_path).run_command
    assert "-e ASPNETCORE_URLS=http://0.0.0.0:8000" in command and "-e ASPNETCORE_ENVIRONMENT=Development" in command
    assert "dotnet run --project src/Api/Api.csproj --no-launch-profile --urls" in command
