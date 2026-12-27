"""Fix #859: ornek projenin ice aktardigi uv calisma alani uyesi de kurulur (dj-bolt/django-bolt ef958e7)."""
import pytest

from backend.services.uv_workspace_members import with_used_members


def _repo(tmp_path, settings='INSTALLED_APPS = ["django_bolt", "bolt_mcp"]\n', members='["python/*"]'):
    (tmp_path / "pyproject.toml").write_text(f"[project]\nname='x'\n[tool.uv.workspace]\nmembers = {members}\n", encoding="utf-8")
    for name, package in (("bolt-mcp", "bolt_mcp"), ("other", "other_pkg")):
        source = tmp_path / "python" / name / "src" / package
        source.mkdir(parents=True)
        (source / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / "python" / name / "pyproject.toml").write_text("[project]\nname='y'\n", encoding="utf-8")
    (tmp_path / "python" / "example").mkdir()
    (tmp_path / "python" / "example" / "settings.py").write_text(settings, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("settings", ['INSTALLED_APPS = ["bolt_mcp"]\n', "from bolt_mcp import x\n", "    import bolt_mcp.api\n"])
def test_only_the_imported_member_is_added(tmp_path, settings):
    assert with_used_members(_repo(tmp_path, settings), "python/example", "pip install .") == "pip install . ./python/bolt-mcp"


@pytest.mark.parametrize("settings, members, command", [
    ("import django\n", '["python/*"]', "pip install ."), ("import bolt_mcp\n", '["../python/*"]', "pip install ."),
    ("import bolt_mcp\n", '["python/*"]', "pip install -r requirements.txt"), ("import bolt_mcp_other\n", '["python/*"]', "pip install .")])
def test_everything_else_keeps_its_install_command(tmp_path, settings, members, command):
    assert with_used_members(_repo(tmp_path, settings, members), "python/example", command) == command
