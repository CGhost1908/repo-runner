from backend.services.detector import StackDetector
from backend.services.detector_langs import _is_dotnet_devtool_host


def _proj(root, rel, body, program=None):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    name = rel.split("/")[-1]
    (d / f"{name}.csproj").write_text(body, encoding="utf-8")
    if program:
        (d / "Program.cs").write_text(program, encoding="utf-8")


def _lib(root, rel):
    _proj(
        root,
        rel,
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n"
        "</Project>\n",
    )


def test_six_libraries_plus_remote_control_host_classified_as_library(tmp_path):
    (tmp_path / "UnoLike.sln").write_text("", encoding="utf-8")
    for idx in range(6):
        _lib(tmp_path, f"src/Foo.Lib{idx}")
    _proj(
        tmp_path,
        "src/Foo.RemoteControl.Host",
        '<Project Sdk="Microsoft.NET.Sdk.Web">\n'
        "  <PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n"
        "</Project>\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.is_standard is False
    assert info.run_command is None
    assert info.install_command is None
    assert info.services == []
    assert any(
        "Fix #81: büyük .NET kütüphane monoreposundaki iç geliştirici host (Foo.RemoteControl.Host) ana web uygulaması sayılmadı"
        in marker
        for marker in info.detected_files
    )


def test_six_libraries_plus_hot_reload_host_classified_as_library(tmp_path):
    (tmp_path / "Sdk.sln").write_text("", encoding="utf-8")
    for idx in range(6):
        _lib(tmp_path, f"src/Foo.Core{idx}")
    _proj(
        tmp_path,
        "src/Foo.HotReload.Host",
        '<Project Sdk="Microsoft.NET.Sdk.Web">\n'
        "  <PropertyGroup><OutputType>Exe</OutputType><TargetFramework>net8.0</TargetFramework></PropertyGroup>\n"
        "</Project>\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.is_standard is False
    assert info.run_command is None
    assert info.services == []
    assert any("Fix #81:" in marker and "Foo.HotReload.Host" in marker for marker in info.detected_files)


def test_six_libraries_plus_remote_control_and_real_webapp_selects_webapp(tmp_path):
    (tmp_path / "App.sln").write_text("", encoding="utf-8")
    for idx in range(6):
        _lib(tmp_path, f"src/Foo.Lib{idx}")
    _proj(
        tmp_path,
        "src/Foo.RemoteControl.Host",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
    )
    _proj(
        tmp_path,
        "src/Foo.WebApp",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
        "WebApplication.CreateBuilder(args).Build().Run();\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "src/Foo.WebApp/Foo.WebApp.csproj"
    assert "Foo.WebApp.csproj" in (info.run_command or "")
    assert "RemoteControl" not in (info.run_command or "")


def test_small_standalone_devserver_repo_preserves_dotnet(tmp_path):
    (tmp_path / "DevServer.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "MyDevServer",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
        "WebApplication.CreateBuilder(args).Build().Run();\n",
    )
    _lib(tmp_path, "MyDevServer.Contracts")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "MyDevServer/MyDevServer.csproj"
    assert "MyDevServer/MyDevServer.csproj" in (info.run_command or "")


def test_normal_aspnet_api_plus_six_libraries_preserves_dotnet(tmp_path):
    (tmp_path / "Api.sln").write_text("", encoding="utf-8")
    for idx in range(6):
        _lib(tmp_path, f"src/MyApp.Module{idx}")
    _proj(
        tmp_path,
        "src/MyApp.Api",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
        "WebApplication.CreateBuilder(args).Build().Run();\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "src/MyApp.Api/MyApp.Api.csproj"
    assert "src/MyApp.Api/MyApp.Api.csproj" in (info.run_command or "")


def test_fix36_multi_project_with_test_and_benchmark_unchanged(tmp_path):
    (tmp_path / "App.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "Web",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
        "WebApplication.CreateBuilder(args).Build().Run();\n",
    )
    _proj(
        tmp_path,
        "Cli",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>'
        '<ItemGroup><PackageReference Include="System.CommandLine" /></ItemGroup></Project>',
        "Console.WriteLine(1);\n",
    )
    _lib(tmp_path, "Shared")
    _proj(
        tmp_path,
        "Tests",
        '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="xunit" /></ItemGroup></Project>',
    )
    _proj(
        tmp_path,
        "Benchmarks",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>'
        '<ItemGroup><PackageReference Include="BenchmarkDotNet" /></ItemGroup></Project>',
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "Web/Web.csproj"
    assert "Web/Web.csproj" in (info.run_command or "")
    assert "Tests" not in (info.run_command or "")
    assert "Benchmarks" not in (info.run_command or "")


def test_broken_csproj_with_devtool_name_does_not_crash(tmp_path):
    d = tmp_path / "Broken.RemoteControl.Host"
    d.mkdir()
    (d / "Broken.RemoteControl.Host.csproj").write_bytes(b"\xff\xfe\x00<<<not xml")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info is not None
    assert info.framework == "dotnet"
    assert _is_dotnet_devtool_host("broken.remotecontrol.host") is True
    assert _is_dotnet_devtool_host("myapp.api") is False
