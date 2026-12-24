"""Fix #643: bitmakerla/estela (d3c9b48) `drf_yasg/__init__.py` -> `No module named 'pkg_resources'`."""
import pytest

from backend.services import pkg_resources_dep as dep
from backend.services.env_manager import EnvManager

_DRF = "# coding=utf-8\nfrom pkg_resources import get_distribution, DistributionNotFound\n\n__author__ = 'x'\n"


def _venv(tmp_path, files):
    site = tmp_path / ".venv" / "Lib" / "site-packages"
    site.mkdir(parents=True)
    for rel, text in files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(text, encoding="utf-8")
    return tmp_path / ".venv" / "Scripts" / "python.exe"


@pytest.mark.parametrize("files, expected", [
    ({"drf_yasg/__init__.py": _DRF}, "drf_yasg"),
    ({"single.py": "import pkg_resources\n"}, "single"),
    ({"drf_yasg/__init__.py": _DRF, "pkg_resources/__init__.py": ""}, None),
    ({"a/__init__.py": "try:\n    import pkg_resources\nexcept ImportError:\n    pass\n"}, None),
    ({"setuptools/__init__.py": "import pkg_resources\n", "b/__init__.py": "import os\n"}, None),
])
def test_only_a_real_missing_need_counts(tmp_path, files, expected):
    assert dep.user_of_missing_module(_venv(tmp_path, files)) == expected


@pytest.mark.parametrize("files, wanted", [({"drf_yasg/__init__.py": _DRF}, True), ({"b/__init__.py": ""}, False)])
def test_install_step_adds_setuptools_once_needed(tmp_path, monkeypatch, files, wanted):
    python, commands = _venv(tmp_path, files), []
    manager = EnvManager()
    monkeypatch.setattr(manager, "_run_pip_cmd", lambda cmd, *a, **k: commands.append(cmd) or 0)
    manager._install_undeclared_imports(tmp_path, python)
    assert any(dep.REQUIREMENT in c for c in commands) is wanted
