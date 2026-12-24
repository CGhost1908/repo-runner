"""Fix #648: PackAsTool .NET araci Generic Host (stdio MCP sunucusu) kullansa da CLI sayilir; PackAsTool olmayan servis degismez."""
import pytest

from backend.services.detector import StackDetector

CSPROJ = '<Project Sdk="Microsoft.NET.Sdk%s"><PropertyGroup><OutputType>Exe</OutputType>%s</PropertyGroup></Project>'
# zdanovichnick/dotnet-pilot: mcp/.../Program.cs
MCP_PROGRAM = ("var builder = Host.CreateApplicationBuilder(args);\nbuilder.Services.AddMcpServer()\n"
               "    .WithStdioServerTransport();\nawait builder.Build().RunAsync();\n")
SAMPLE_API = {"samples/Api/Api.csproj": CSPROJ % (".Web", ""), "samples/Api/Program.cs": "var b = WebApplication.CreateBuilder(args);"}


def _analyze(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_packed_stdio_tool_with_generic_host_is_a_cli_not_a_service(tmp_path):
    info = _analyze(tmp_path, {"mcp/src/Pilot.Mcp/Pilot.Mcp.csproj": CSPROJ % ("", "<PackAsTool>true</PackAsTool>"),
                               "mcp/src/Pilot.Mcp/Program.cs": MCP_PROGRAM, **SAMPLE_API})
    assert info.framework == "cli" and info.run_command is None


def test_same_program_without_packastool_keeps_its_old_result(tmp_path):
    info = _analyze(tmp_path, {"src/Worker/Worker.csproj": CSPROJ % ("", ""), "src/Worker/Program.cs": MCP_PROGRAM})
    assert info.framework != "cli"


def test_a_web_project_next_to_the_tool_is_not_hidden(tmp_path):
    # PackAsTool araci ve ayni agacta (samples disinda) gercek bir web projesi: kural devreye girmez
    info = _analyze(tmp_path, {"tool/Tool.csproj": CSPROJ % ("", "<PackAsTool>true</PackAsTool>"),
                               "tool/Program.cs": MCP_PROGRAM, "src/Api/Api.csproj": CSPROJ % (".Web", ""),
                               "src/Api/Program.cs": "var b = WebApplication.CreateBuilder(args);"})
    assert info.framework != "cli"
