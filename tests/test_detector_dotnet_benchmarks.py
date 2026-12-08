from backend.services.detector import StackDetector


def _proj(root, rel, body, program=None):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    name = rel.split("/")[-1]
    (d / f"{name}.csproj").write_text(body, encoding="utf-8")
    if program:
        (d / "Program.cs").write_text(program, encoding="utf-8")


def test_rmc14_like_benchmarks_plus_lib_classified_as_library(tmp_path):
    (tmp_path / "Game.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "Content.Benchmarks",
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>\n"
        '  <ItemGroup><PackageReference Include="BenchmarkDotNet" Version="0.14.0" /></ItemGroup>\n'
        "</Project>\n",
        "BenchmarkRunner.Run<MyBench>();\n",
    )
    _proj(
        tmp_path,
        "Content.Lib",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.is_standard is False
    assert info.run_command is None
    assert info.install_command is None
    assert "Content.Benchmarks" not in (info.entrypoint or "")


def test_benchmarks_exe_plus_web_api_selects_web_api(tmp_path):
    (tmp_path / "MyApp.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "MyApp.Benchmarks",
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>\n"
        '  <ItemGroup><PackageReference Include="BenchmarkDotNet" /></ItemGroup>\n'
        "</Project>\n",
    )
    _proj(
        tmp_path,
        "MyApp.Api",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
        "WebApplication.CreateBuilder(args).Build().Run();\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "MyApp.Api/MyApp.Api.csproj"
    assert "MyApp.Api/MyApp.Api.csproj" in (info.run_command or "")
    assert "MyApp.Benchmarks" not in (info.run_command or "")


def test_benchmarks_folder_without_benchmarkdotnet_is_filtered(tmp_path):
    (tmp_path / "App.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "benchmarks/Perf",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>',
        "Console.WriteLine(1);\n",
    )
    _proj(
        tmp_path,
        "src/App.Lib",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.run_command is None
    assert "Perf.csproj" not in (info.entrypoint or "")


def test_perfrunner_with_benchmarkdotnet_package_is_filtered(tmp_path):
    (tmp_path / "App.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "Tools/PerfRunner",
        '<Project Sdk="Microsoft.NET.Sdk">\n'
        "  <PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>\n"
        '  <ItemGroup><PackageReference Include="BenchmarkDotNet" /></ItemGroup>\n'
        "</Project>\n",
        "BenchmarkSwitcher.FromAssembly(typeof(Program).Assembly).Run(args);\n",
    )
    _proj(
        tmp_path,
        "src/Core",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "library"
    assert info.run_command is None
    assert "PerfRunner.csproj" not in (info.entrypoint or "")


def test_singular_benchmark_suffix_is_filtered(tmp_path):
    (tmp_path / "App.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "MyApp.Benchmark",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>',
    )
    _proj(
        tmp_path,
        "MyApp.Api",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "MyApp.Api/MyApp.Api.csproj"
    assert "MyApp.Benchmark" not in (info.run_command or "")


def test_normal_web_plus_tests_preserves_web(tmp_path):
    (tmp_path / "MyApp.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "MyApp.Web",
        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>',
        "WebApplication.CreateBuilder(args).Build().Run();\n",
    )
    _proj(
        tmp_path,
        "MyApp.Tests",
        '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="xunit" /></ItemGroup></Project>',
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "MyApp.Web/MyApp.Web.csproj"
    assert "MyApp.Web/MyApp.Web.csproj" in (info.run_command or "")


def test_corrupted_csproj_does_not_crash(tmp_path):
    d = tmp_path / "Broken.Benchmarks"
    d.mkdir(parents=True)
    (d / "Broken.Benchmarks.csproj").write_bytes(b"\xff\xfe\x00<<<not-xml")
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
