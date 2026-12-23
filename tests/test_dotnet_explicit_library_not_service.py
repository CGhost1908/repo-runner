from backend.services.detector import StackDetector


def _proj(root, rel, sdk, extra="", program=None):
    d = root / rel
    d.mkdir(parents=True, exist_ok=True)
    name = rel.split("/")[-1]
    (d / f"{name}.csproj").write_text(
        f'<Project Sdk="{sdk}">\n  <PropertyGroup><TargetFramework>net8.0</TargetFramework>{extra}</PropertyGroup>\n</Project>\n',
        encoding="utf-8",
    )
    if program:
        (d / "Program.cs").write_text(program, encoding="utf-8")


_WEB_PROGRAM = "var b = WebApplication.CreateBuilder(args);\nb.Build().Run();\n"


def test_explicit_library_with_web_sdk_is_not_a_service(tmp_path):
    (tmp_path / "Api.slnx").write_text("", encoding="utf-8")
    _proj(tmp_path, "Api.Core", "Microsoft.NET.Sdk.Web", "<OutputType>Library</OutputType>")
    _proj(tmp_path, "Api.Service", "Microsoft.NET.Sdk.Web", program=_WEB_PROGRAM)
    info = StackDetector().analyze(tmp_path, port=8000)
    names = " ".join(s["name"] for s in info.services)
    assert "Api.Service" in names
    assert "Api.Core" not in names
    assert len(info.services) == 1


def test_web_sdk_without_outputtype_library_still_a_service(tmp_path):
    (tmp_path / "Api.slnx").write_text("", encoding="utf-8")
    _proj(tmp_path, "Api.One", "Microsoft.NET.Sdk.Web", program=_WEB_PROGRAM)
    _proj(tmp_path, "Api.Two", "Microsoft.NET.Sdk.Web", program=_WEB_PROGRAM)
    info = StackDetector().analyze(tmp_path, port=8000)
    assert len(info.services) == 2


def test_library_outputtype_with_program_cs_keeps_old_behavior(tmp_path):
    (tmp_path / "Api.slnx").write_text("", encoding="utf-8")
    _proj(tmp_path, "Api.Odd", "Microsoft.NET.Sdk.Web", "<OutputType>Library</OutputType>", program=_WEB_PROGRAM)
    info = StackDetector().analyze(tmp_path, port=8000)
    assert any("Api.Odd" in s["name"] for s in info.services)
