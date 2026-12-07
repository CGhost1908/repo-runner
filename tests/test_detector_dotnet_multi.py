from backend.services.detector import StackDetector

NOTE = "Aspire AppHost bulundu (dashboard + Docker ister, doğrudan web projesi çalıştırılıyor)"


def _proj(root, rel, body, program=None):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    name = rel.split("/")[-1]
    (d / f"{name}.csproj").write_text(body, encoding="utf-8")
    if program:
        (d / "Program.cs").write_text(program, encoding="utf-8")


def _solution(root, apphost=False, web=True, cli=True, shared=True):
    (root / "App.sln").write_text("", encoding="utf-8")
    if web:
        _proj(root, "Web", '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
              "var builder = WebApplication.CreateBuilder(args);\n")
    if cli:
        _proj(root, "Cli",
              '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>'
              '<ItemGroup><PackageReference Include="System.CommandLine" Version="2.0.0-*" /></ItemGroup></Project>',
              "Console.WriteLine(1);\n")
    if shared:
        _proj(root, "Shared", '<Project Sdk="Microsoft.NET.Sdk"></Project>')
    _proj(root, "Tests",
          '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup><PackageReference Include="xunit" /></ItemGroup></Project>')
    if apphost:
        _proj(root, "AppHost",
              '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
              '<IsAspireHost>true</IsAspireHost></PropertyGroup>'
              '<ItemGroup><PackageReference Include="Aspire.Hosting.AppHost" /></ItemGroup></Project>',
              "var b = DistributedApplication.CreateBuilder(args);\n")


def test_web_selected_with_project_scoped_commands(tmp_path):
    _solution(tmp_path)
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.entrypoint == "Web/Web.csproj"
    assert len(info.services) == 1
    svc = info.services[0]
    assert svc["install_command"] == 'dotnet build "Web/Web.csproj"'
    assert svc["run_command"] == 'dotnet run --project "Web/Web.csproj" --no-launch-profile --urls http://0.0.0.0:8000'
    assert info.install_command == svc["install_command"]
    assert info.run_command == svc["run_command"]
    assert info.install_command != "dotnet build"
    assert "Cli/Cli.csproj" not in info.run_command
    assert "Tests" not in info.run_command


def test_cli_and_tests_not_selected(tmp_path):
    _solution(tmp_path)
    info = StackDetector().analyze(tmp_path, port=8000)
    blob = " ".join(s["run_command"] + s["install_command"] for s in info.services)
    assert "Cli" not in blob and "Tests" not in blob and "Shared" not in blob


def test_cli_plus_shared_still_runnable(tmp_path):
    _solution(tmp_path, web=False)
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.entrypoint == "Cli/Cli.csproj"
    assert info.install_command == 'dotnet build "Cli/Cli.csproj"'
    assert info.run_command == 'dotnet run --project "Cli/Cli.csproj"'
    assert info.services[0]["run_command"] == info.run_command


def test_aspire_apphost_note_and_web_unchanged(tmp_path):
    _solution(tmp_path, apphost=True)
    info = StackDetector().analyze(tmp_path, port=8000)
    assert NOTE in info.detected_files
    assert info.entrypoint == "Web/Web.csproj"
    assert 'dotnet run --project "Web/Web.csproj"' in info.run_command


def test_no_note_without_apphost(tmp_path):
    _solution(tmp_path)
    assert NOTE not in StackDetector().analyze(tmp_path, port=8000).detected_files


def test_single_csproj_still_works(tmp_path):
    _proj(tmp_path, "Api", '<Project Sdk="Microsoft.NET.Sdk.Web"></Project>',
          "var builder = WebApplication.CreateBuilder(args);\n")
    info = StackDetector().analyze(tmp_path, port=5005)
    assert info.framework == "dotnet" and info.is_standard
    assert info.install_command == 'dotnet build "Api/Api.csproj"'
    assert info.run_command == 'dotnet run --project "Api/Api.csproj" --no-launch-profile --urls http://0.0.0.0:5005'


def test_all_cli_projects_classified_as_cli(tmp_path):
    (tmp_path / "FeedbackFlow.sln").write_text("", encoding="utf-8")
    for name in ("ghdump", "hndump", "ytdump"):
        _proj(
            tmp_path,
            name,
            '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>'
            '<ItemGroup><PackageReference Include="System.CommandLine" Version="2.0.0-*" /></ItemGroup></Project>',
            "Console.WriteLine(1);\n",
        )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "cli"
    assert info.run_command is None
    assert info.install_command is None
    assert info.services == []
    assert any("CLI aracı" in d for d in info.detected_files)


def test_cli_plus_worker_sdk_not_classified_as_cli(tmp_path):
    (tmp_path / "App.sln").write_text("", encoding="utf-8")
    _proj(
        tmp_path,
        "CliTool",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup>'
        '<ItemGroup><PackageReference Include="System.CommandLine" Version="2.0.0-*" /></ItemGroup></Project>',
        "Console.WriteLine(1);\n",
    )
    _proj(
        tmp_path,
        "Worker",
        '<Project Sdk="Microsoft.NET.Sdk.Worker"></Project>',
        "var builder = Host.CreateApplicationBuilder(args);\nbuilder.Build().Run();\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "Worker/Worker.csproj"
    assert 'dotnet run --project "Worker/Worker.csproj"' in info.run_command


def test_web_plus_cli_keeps_web_selection(tmp_path):
    _solution(tmp_path, web=True, cli=True, shared=False)
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "Web/Web.csproj"
    assert 'dotnet run --project "Web/Web.csproj"' in info.run_command


def test_single_ordinary_console_exe_not_classified_as_cli(tmp_path):
    # Ad sinyali (cli/tool/console/dump) yok ve System.CommandLine yok,
    # bu yüzden etkileşimli bir konsol uygulaması olabilir; eski davranış korunur.
    _proj(
        tmp_path,
        "MyApp",
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType></PropertyGroup></Project>',
        "Console.WriteLine(\"hello\");\n",
    )
    info = StackDetector().analyze(tmp_path, port=8000)
    assert info.framework == "dotnet"
    assert info.entrypoint == "MyApp/MyApp.csproj"
    assert info.run_command == 'dotnet run --project "MyApp/MyApp.csproj"'

