from backend.services.detector import StackDetector

FIX79_NOTE = "Fix #79: .NET çözümünde çalıştırılabilir (Web/Worker/Exe) proje yok; tümü kütüphane/analyzer (library)"


def _proj(root, rel, body, program=None):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    name = rel.split("/")[-1]
    (d / f"{name}.csproj").write_text(body, encoding="utf-8")
    if program:
        (d / "Program.cs").write_text(program, encoding="utf-8")


def test_roslyn_analyzer_fluxor_like_classified_as_library(tmp_path):
    (tmp_path / "MyLib.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "Source/Lib/MyLib.Analyzers",
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup>\n"
        "    <TargetFrameworks>netstandard2.0</TargetFrameworks>\n"
        "    <IsRoslynComponent>true</IsRoslynComponent>\n"
        "    <PackageType>Analyzer</PackageType>\n"
        "  </PropertyGroup>\n"
        "</Project>\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.is_standard is False
    assert info.run_command is None
    assert info.install_command is None
    assert info.services == []
    assert FIX79_NOTE in info.detected_files


def test_multi_class_libraries_plus_tests_classified_as_library(tmp_path):
    (tmp_path / "Core.sln").write_text("", encoding="utf-8")
    _proj(tmp_path, "src/Core", '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>')
    _proj(tmp_path, "src/Core.Extensions", '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>')
    _proj(tmp_path, "tests/Core.UnitTests", '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="xunit" /></ItemGroup></Project>')
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.is_standard is False
    assert info.run_command is None
    assert info.install_command is None
    assert FIX79_NOTE in info.detected_files


def test_razor_class_library_without_output_type_classified_as_library(tmp_path):
    _proj(
        tmp_path,
        "MyComponents",
        '<Project Sdk="Microsoft.NET.Sdk.Razor">\n'
        "  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n"
        "</Project>\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.is_standard is False
    assert info.run_command is None
    assert info.install_command is None


def test_explicit_output_type_library_classified_as_library(tmp_path):
    _proj(
        tmp_path,
        "ExplicitLib",
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup>\n"
        "    <OutputType>Library</OutputType>\n"
        "    <TargetFramework>net8.0</TargetFramework>\n"
        "  </PropertyGroup>\n"
        "</Project>\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.is_standard is False
    assert info.run_command is None
    assert info.install_command is None


def test_single_cli_exe_keeps_fix40_not_library(tmp_path):
    _proj(
        tmp_path,
        "MyCli",
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>\n"
        '  <ItemGroup><PackageReference Include="System.CommandLine" Version="2.0.0-*" /></ItemGroup>\n'
        "</Project>\n",
        "Console.WriteLine(1);\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "cli"
    assert info.framework != "library"
    assert info.run_command is None


def test_web_sdk_plus_libraries_keeps_fix36_dotnet_web(tmp_path):
    (tmp_path / "App.sln").write_text("", encoding="utf-8")
    _proj(tmp_path, "src/Domain", '<Project Sdk="Microsoft.NET.Sdk"></Project>')
    _proj(tmp_path, "src/Analyzers", '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><IsRoslynComponent>true</IsRoslynComponent></PropertyGroup></Project>')
    _proj(
        tmp_path,
        "src/Web",
        '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
        "var builder = WebApplication.CreateBuilder(args);\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.is_standard is True
    assert info.entrypoint == "src/Web/Web.csproj"
    assert info.run_command == 'dotnet run --project "src/Web/Web.csproj" --no-launch-profile --urls http://0.0.0.0:8000'


def test_broken_csproj_does_not_crash(tmp_path):
    (tmp_path / "Corrupt.csproj").write_bytes(b"\xff\xfe\x00<<<broken")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info is not None
    assert info.framework in ("dotnet", "library")
