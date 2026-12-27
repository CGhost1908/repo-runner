"""Fix #934: Razor bilesen kitapliginin docs sitesi, depoda bir CLI araci da var diye elenmez (blaizio/blaizio fa5a38f)."""
import pytest

from backend.services.detector import StackDetector

SITE = '<Project Sdk="Microsoft.NET.Sdk.BlazorWebAssembly"><ProjectReference Include="..\\..\\src\\App.Ui\\App.Ui.csproj" /></Project>'
ALONE = '<Project Sdk="Microsoft.NET.Sdk.BlazorWebAssembly"></Project>'
TOOL = '<Project Sdk="Microsoft.NET.Sdk"><OutputType>Exe</OutputType><PackAsTool>true</PackAsTool></Project>'
RAZOR = '<Project Sdk="Microsoft.NET.Sdk.Razor"></Project>'
LIBRARY = '<Project Sdk="Microsoft.NET.Sdk"></Project>'


def _command(root, site, library):
    for path, text in {"docs/App.Docs": site, "src/App.Cli": TOOL, "src/App.Ui": library}.items():
        (root / path).mkdir(parents=True)
        (root / path / f"{path.split('/')[1]}.csproj").write_text(text, encoding="utf-8")
    (root / "src/App.Cli/Program.cs").write_text("// x", encoding="utf-8")
    return str(StackDetector().analyze(root, 8301).run_command)


def test_the_docs_site_of_a_component_library_is_the_app(tmp_path):
    assert "docs/App.Docs/App.Docs.csproj" in _command(tmp_path, SITE, RAZOR)


@pytest.mark.parametrize("site,library", [(ALONE, RAZOR), (SITE, LIBRARY)])
def test_a_tool_with_an_unrelated_sample_stays_a_tool_fix549(tmp_path, site, library):
    assert "docs/" not in _command(tmp_path, site, library)
