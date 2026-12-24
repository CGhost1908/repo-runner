"""Fix #537 (Madde 10bc): TreatWarningsAsErrors=true olan .NET deposunda sabitlenmis paketin yeni guvenlik uyarisi
(NU1903) derlemeyi durdurmasin (blaizio/blaizio: `error NU1903: Warning As Error`). Ag yok: tmp_path ve sahte docker."""
import pytest

from backend.services import dotnet_docker as dd
from backend.services.stack_info import StackInfo

PROJ = "src/Web/Web.csproj"
RUN = f'dotnet run --project "{PROJ}" --urls http://0.0.0.0:8301'
HEAD = '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net11.0</TargetFramework></PropertyGroup>'
AS_ERROR = "<Project><PropertyGroup><TreatWarningsAsErrors>true</TreatWarningsAsErrors></PropertyGroup></Project>"


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _run(tmp_path, monkeypatch, files=(), csproj=HEAD + "</Project>"):
    _w(tmp_path, PROJ, csproj)
    for rel, text in files:
        _w(tmp_path, rel, text)
    monkeypatch.setattr(dd.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(dd, "installed_sdk_majors", lambda: (10,))
    monkeypatch.setattr(dd, "installed_sdk_versions", lambda: ("10.0.300",))
    info = StackInfo(framework="dotnet", install_command=None, run_command=RUN, entrypoint=None, is_standard=False,
                     has_dockerfile=False, services=[{"framework": "dotnet", "run_command": RUN, "port": 8301}],
                     detected_files=[])
    return dd.maybe_containerize(info, tmp_path)


def test_warnings_as_errors_without_audit_handling_disables_nuget_audit(tmp_path, monkeypatch):
    out = _run(tmp_path, monkeypatch, [("Directory.Build.props", AS_ERROR)])
    assert out.framework == "dotnet_docker"
    assert "-e NuGetAudit=false " in out.run_command and "-e DOTNET_ROLL_FORWARD=Major " in out.run_command
    assert any(n.startswith("Fix #537") for n in out.detected_files)


def test_signal_in_the_project_itself_also_counts(tmp_path, monkeypatch):
    csproj = HEAD + "<PropertyGroup><TreatWarningsAsErrors>True</TreatWarningsAsErrors></PropertyGroup></Project>"
    assert "NuGetAudit=false" in _run(tmp_path, monkeypatch, csproj=csproj).run_command


@pytest.mark.parametrize("files", [
    [],  # sinyal yok: eski basarili bicim birebir
    [("Directory.Build.props", AS_ERROR.replace("true", "false"))],
    [("Directory.Build.props", "<Project><!-- <TreatWarningsAsErrors>true</TreatWarningsAsErrors> --></Project>")],
    [("Directory.Build.props", AS_ERROR), ("Directory.Packages.props", "<Project><PropertyGroup><NuGetAudit>true</NuGetAudit></PropertyGroup></Project>")],
    [("Directory.Build.props", AS_ERROR.replace("</PropertyGroup>", "<WarningsNotAsErrors>NU1903</WarningsNotAsErrors></PropertyGroup>"))],
])
def test_without_signal_or_when_repo_handles_audit_command_is_unchanged(tmp_path, monkeypatch, files):
    out = _run(tmp_path, monkeypatch, files)
    assert "NuGetAudit" not in out.run_command and "-e DOTNET_ROLL_FORWARD=Major " in out.run_command
    assert not any("Fix #537" in n for n in out.detected_files)
    assert dd.container_env(tmp_path) == dd.DOTNET_CONTAINER_ENV


def test_node_prelude_of_fix334_still_works_with_the_audit_env(tmp_path, monkeypatch):
    csproj = HEAD + "<PropertyGroup><SpaRoot>ClientApp\\</SpaRoot></PropertyGroup></Project>"
    out = _run(tmp_path, monkeypatch, [("Directory.Build.props", AS_ERROR)], csproj=csproj)
    assert "nodejs.org/dist/v24.11.0/" in out.run_command and "NuGetAudit=false" in out.run_command
    assert any("Fix #334" in n for n in out.detected_files) and any("Fix #537" in n for n in out.detected_files)
