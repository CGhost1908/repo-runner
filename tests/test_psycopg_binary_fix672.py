"""Fix #672: TruePPM/trueppm (95366e3.log:446-509) psycopg 3 kurulu, `psycopg[binary]` yalniz istege bagli ekstrada."""
import pytest

from backend.services import psycopg_binary as pb
from backend.services.env_manager import EnvManager

PYPROJECT = """[project]
name = "api"
dependencies = ["psycopg>=3.1.8,<4.0"]

[project.optional-dependencies]
c = ["psycopg[c]>=3.1.8,<4.0"]
binary = ["psycopg[binary]>=3.1.8,<4.0"]
"""


@pytest.fixture(autouse=True)
def no_libpq(monkeypatch):
    monkeypatch.setattr(pb.ctypes.util, "find_library", lambda name: None)


def _venv(tmp_path, installed):
    site = tmp_path / ".venv" / "Lib" / "site-packages"
    for name in installed:
        (site / name).mkdir(parents=True)
    return tmp_path / ".venv" / "Scripts" / "python.exe"


def _repo(tmp_path, text=PYPROJECT):
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    return tmp_path


def test_declared_binary_extra_is_taken_verbatim(tmp_path):
    python = _venv(tmp_path, ["psycopg"])
    assert pb.missing_implementation(_repo(tmp_path), python) == "psycopg[binary]>=3.1.8,<4.0"


def test_dependency_group_counts_and_binary_is_preferred_over_c(tmp_path):
    python = _venv(tmp_path, ["psycopg"])
    text = '[dependency-groups]\ndev = ["psycopg[c]>=3.2", "psycopg[binary]>=3.2; python_version>\'3\'"]\n'
    assert pb.missing_implementation(_repo(tmp_path, text), python) == "psycopg[binary]>=3.2"


@pytest.mark.parametrize("installed", [["psycopg", "psycopg_binary"], ["psycopg", "psycopg_c"], ["psycopg2"], []])
def test_no_signal_installs_nothing(tmp_path, installed):
    assert pb.missing_implementation(_repo(tmp_path), _venv(tmp_path, installed)) is None


def test_libpq_present_or_undeclared_or_url_installs_nothing(tmp_path, monkeypatch):
    python = _venv(tmp_path, ["psycopg"])
    assert pb.missing_implementation(_repo(tmp_path, '[project]\nname="a"\ndependencies=["psycopg>=3"]\n'), python) is None
    url = '[project.optional-dependencies]\nbinary = ["psycopg[binary] @ https://example.invalid/p.whl"]\n'
    assert pb.missing_implementation(_repo(tmp_path, url), python) is None
    monkeypatch.setattr(pb.ctypes.util, "find_library", lambda name: "libpq.so")
    assert pb.missing_implementation(_repo(tmp_path), python) is None


@pytest.mark.parametrize("installed, wanted", [(["psycopg"], True), (["psycopg", "psycopg_binary"], False)])
def test_install_step_runs_pip_once_for_the_signal_only(tmp_path, monkeypatch, installed, wanted):
    python, commands = _venv(tmp_path, installed), []
    _repo(tmp_path)
    manager = EnvManager()
    monkeypatch.setattr(manager, "_run_pip_cmd", lambda cmd, *a, **k: commands.append(cmd) or 0)
    manager._install_undeclared_imports(tmp_path, python)
    assert (["psycopg[binary]>=3.1.8,<4.0"] in [c[-1:] for c in commands]) is wanted
