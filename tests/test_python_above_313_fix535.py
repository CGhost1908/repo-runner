"""Fix #535: requires-python above 3.13 (e.g. ">=3.15") must pick that interpreter, not the running 3.14 (no network)."""
import sys

import pytest

from backend.services.env_manager import EnvManager


def _repo(tmp_path, body):
    (tmp_path / "pyproject.toml").write_text(body, encoding="utf-8")
    return tmp_path


def _run(monkeypatch, date, running=(3, 14, 9, "final", 0)):
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _d: date))
    monkeypatch.setattr(sys, "version_info", running)


@pytest.mark.parametrize("date", [None, "2026-11-02"])
def test_lower_bound_above_313_picks_lowest_fitting(tmp_path, monkeypatch, date):
    _run(monkeypatch, date)
    repo = _repo(tmp_path, '[project]\nname = "backend"\nrequires-python = ">=3.15"\n')
    assert EnvManager().pick_python_version(repo) == "3.15"


def test_poetry_caret_above_313(tmp_path, monkeypatch):
    _run(monkeypatch, None)
    repo = _repo(tmp_path, '[tool.poetry.dependencies]\npython = "^3.15"\n')
    assert EnvManager().pick_python_version(repo) == "3.15"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('[project]\nrequires-python = ">=3.14"\n', None),            # running 3.14 fits: unchanged
        ('[project]\nrequires-python = ">=3.11,<3.14"\n', "3.13"),   # django-style older range: unchanged
        ('[project]\nrequires-python = ">=3.20"\n', None),            # unsatisfiable: unchanged
        ('[project]\nname = "docubot"\n', None),                      # no declaration: unchanged
    ],
)
def test_other_ranges_keep_old_behaviour(tmp_path, monkeypatch, body, expected):
    _run(monkeypatch, None)
    assert EnvManager().pick_python_version(_repo(tmp_path, body)) == expected
