"""Fix #337: the venv interpreter must respect the declared requires-python range (no network)."""
import sys

import pytest

from backend.services.env_manager import EnvManager


def _repo(tmp_path, body):
    (tmp_path / "pyproject.toml").write_text(body, encoding="utf-8")
    return tmp_path


def _date(monkeypatch, value):
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: value))


def test_upper_bound_below_running_python_picks_newest_fitting(tmp_path, monkeypatch):
    # no commit date -> falls back on the running interpreter; pretend it is 3.14
    _date(monkeypatch, None)
    monkeypatch.setattr(sys, "version_info", (3, 14, 9, "final", 0))
    repo = _repo(tmp_path, '[project]\nname = "x"\nrequires-python = ">=3.11,<3.14"\n')
    assert EnvManager().pick_python_version(repo) == "3.13"


def test_era_pick_outside_range_is_replaced(tmp_path, monkeypatch):
    _date(monkeypatch, "2025-02-01")  # era -> 3.13
    repo = _repo(tmp_path, '[project]\nname = "x"\nrequires-python = ">=3.8,<3.13"\n')
    assert EnvManager().pick_python_version(repo) == "3.12"


def test_poetry_caret_range(tmp_path, monkeypatch):
    _date(monkeypatch, "2021-05-01")  # era -> 3.9
    repo = _repo(tmp_path, '[tool.poetry.dependencies]\npython = "^3.11"\n')
    assert EnvManager().pick_python_version(repo) == "3.13"


@pytest.mark.parametrize(
    ("body", "date", "expected"),
    [
        ('[project]\nrequires-python = ">=3.9"\n', "2024-03-10", "3.12"),  # era fits: unchanged
        ('[project]\nrequires-python = ">=3.11,<3.14"\n', "2026-01-20", None),  # default fits (3.13 or lower)
        ('[project]\nname = "x"\n', "2023-01-01", "3.11"),  # no declaration: unchanged
        ('[project]\nrequires-python = ">=3.20"\n', "2024-03-10", "3.12"),  # unsatisfiable: unchanged
    ],
)
def test_matching_or_absent_range_keeps_old_behaviour(tmp_path, monkeypatch, body, date, expected):
    _date(monkeypatch, date)
    monkeypatch.setattr(sys, "version_info", (3, 13, 1, "final", 0))
    assert EnvManager().pick_python_version(_repo(tmp_path, body)) == expected


def test_pin_file_still_wins(tmp_path, monkeypatch):
    _date(monkeypatch, "2024-01-01")
    (tmp_path / ".python-version").write_text("3.10\n", encoding="utf-8")
    repo = _repo(tmp_path, '[project]\nrequires-python = ">=3.11"\n')
    assert EnvManager().pick_python_version(repo) == "3.10"
