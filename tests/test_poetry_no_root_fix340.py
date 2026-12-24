"""Fix #340: kurulabilir paket dizini olmayan Poetry uygulamasinda `pip install .` yerine yalniz bagimliliklar kurulur
(`poetry install --no-root` esdegeri). Paketli Poetry projesinde komut birebir ayni kalir.

Surec cagrilari (_run_pip_cmd, shutil.which) sahtedir; ag kullanilmaz.
Kanit: generative-manim `pip install .` -> poetry.core ModuleOrPackageNotFoundError (paket dizini yok, main.py + klasorler).
"""
from pathlib import Path

import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager, _poetry_constraint, _poetry_dependencies

APP = ('[tool.poetry]\nname = "streamlit-manim"\nversion = "0.1.0"\n'
       '[tool.poetry.dependencies]\npython = ">=3.9.8,<3.11"\nmanim = "^0.15.1"\nstreamlit = "^1.14.0"\n'
       'protobuf = "^3.20.0"\nopenai = "^0.27.2"\n'
       '[tool.poetry.dev-dependencies]\npytest = "^7"\n'
       '[build-system]\nrequires = ["poetry-core>=1.0.0"]\nbuild-backend = "poetry.core.masonry.api"\n')


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class Harness:
    def __init__(self, repo, monkeypatch):
        self.cmds: list[list[str]] = []
        self.req_text = None
        self.logs: list[str] = []
        self.mgr, self.repo = EnvManager(), repo
        _write(self.mgr.get_python_bin(repo))
        monkeypatch.setattr(em.shutil, "which", lambda name: None)
        monkeypatch.setattr(self.mgr, "_install_undeclared_imports", lambda *a, **k: None)
        monkeypatch.setattr(self.mgr, "ensure_ollama_service", lambda *a, **k: None)

        def fake_run(cmd, repo_dir, log_cb=None, run_id=""):
            self.cmds.append(list(cmd))
            if "-r" in cmd:
                self.req_text = (Path(repo_dir) / cmd[cmd.index("-r") + 1]).read_text(encoding="utf-8")
            return 0

        monkeypatch.setattr(self.mgr, "_run_pip_cmd", fake_run)

    def run(self, command="pip install ."):
        return self.mgr.install_dependencies(self.repo, command, self.logs.append)


def _repo(tmp_path, pyproject, dirs=("api", "animo"), files=("main.py",)):
    _write(tmp_path / "pyproject.toml", pyproject)
    for d in dirs:
        _write(tmp_path / d / "x.py")
    for f in files:
        _write(tmp_path / f)
    return tmp_path


def test_poetry_app_without_package_dir_installs_dependencies_only(tmp_path, monkeypatch):
    h = Harness(_repo(tmp_path, APP), monkeypatch)
    assert h.run() is True
    assert len(h.cmds) == 1 and h.cmds[0][6] == "-r" and h.cmds[0][-1].endswith("fix152-requirements.txt")
    assert h.req_text == ("manim>=0.15.1,<0.16.0\nstreamlit>=1.14.0,<2.0.0\n"
                          "protobuf>=3.20.0,<4.0.0\nopenai>=0.27.2,<0.28.0\n")  # python ve dev atlandi
    assert any("Fix #152" in l and "poetry" in l.lower() for l in h.logs)


def _assert_unchanged(h):
    assert len(h.cmds) == 1 and "-r" not in h.cmds[0]
    assert h.cmds[0] == [str(h.mgr.get_python_bin(h.repo)), "-m", "pip", "install", "--progress-bar", "off", "."]


@pytest.mark.parametrize("layout", [
    {"dirs": ("streamlit_manim",), "files": ()},                 # modul dizini = proje adi
    {"dirs": (), "files": ("src/streamlit_manim/__init__.py",)},  # src duzeni
    {"dirs": (), "files": ("streamlit_manim.py",)},               # tek dosyali modul
])
def test_packaged_poetry_project_command_is_identical(tmp_path, monkeypatch, layout):
    h = Harness(_repo(tmp_path, APP, **layout), monkeypatch)
    assert h.run() is True
    _assert_unchanged(h)


def test_explicit_packages_declaration_is_a_package(tmp_path, monkeypatch):
    h = Harness(_repo(tmp_path, APP.replace('version = "0.1.0"\n', 'version = "0.1.0"\npackages = [{include = "api"}]\n')),
                monkeypatch)
    h.run()
    _assert_unchanged(h)


def test_package_mode_false_poetry_app_also_gets_dependencies_only(tmp_path, monkeypatch):
    h = Harness(_repo(tmp_path, APP.replace('version = "0.1.0"\n', 'version = "0.1.0"\npackage-mode = false\n'),
                      dirs=("streamlit_manim",)), monkeypatch)
    h.run()
    assert h.req_text and h.req_text.startswith("manim>=0.15.1,<0.16.0")


def test_untranslatable_dependency_keeps_todays_command(tmp_path, monkeypatch):
    bad = APP.replace('openai = "^0.27.2"', 'lib = {git = "https://example.invalid/x.git"}')
    h = Harness(_repo(tmp_path, bad), monkeypatch)
    h.run()
    _assert_unchanged(h)


def test_pep621_project_table_is_not_touched_by_this_rule(tmp_path, monkeypatch):
    plain = '[project]\nname = "app"\nversion = "0"\ndependencies = ["requests"]\n'
    h = Harness(_repo(tmp_path, plain, dirs=("app",)), monkeypatch)
    h.run()
    _assert_unchanged(h)


@pytest.mark.parametrize("spec,want", [
    ("^1.14.0", ">=1.14.0,<2.0.0"), ("^0.15.1", ">=0.15.1,<0.16.0"), ("^0.0.3", ">=0.0.3,<0.0.4"),
    ("^0.0", ">=0.0,<0.1"), ("^0", ">=0,<1"), ("^1.2", ">=1.2,<2.0"),
    ("~1.2.3", ">=1.2.3,<1.3.0"), ("~1.2", ">=1.2,<1.3"), ("~1", ">=1,<2"),
    ("*", ""), (">=2.0,<3", ">=2.0,<3"), ("1.2.3", "==1.2.3"), ("1.2.*", "==1.2.*"), ("~=1.4", "~=1.4"),
])
def test_constraint_translation(spec, want):
    assert _poetry_constraint(spec) == want


def test_unsupported_constraints_return_none():
    assert _poetry_constraint("^1.0rc1") is None
    assert _poetry_constraint("garbage here") is None


def test_dependency_table_forms():
    deps, why = _poetry_dependencies({"dependencies": {
        "python": "^3.9", "a": "*", "b": {"version": "^2.1", "extras": ["x", "y"], "markers": "sys_platform == 'win32'"},
        "c": {"version": "^1", "optional": True}}, "group": {"main": {"dependencies": {"d": "~1.0"}}}})
    assert deps == ["a", "b[x,y]>=2.1,<3.0 ; sys_platform == 'win32'", "d>=1.0,<1.1"], why
    assert _poetry_dependencies({"dependencies": {"python": "^3.9"}})[0] is None
    assert _poetry_dependencies({"dependencies": {"a": [{"version": "1"}, {"version": "2"}]}})[0] is None
    assert _poetry_dependencies({"dependencies": {"a": "^1 || ^2"}})[0] is None
