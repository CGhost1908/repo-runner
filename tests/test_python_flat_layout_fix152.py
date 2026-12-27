"""Fix #152: paket olmayan Python uygulamalarinda `pip install .` yerine bagimliliklar kurulur.

Surec cagrilari (_run_pip_cmd, shutil.which) sahtedir; ag kullanilmaz.
"""
from pathlib import Path

import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager

FLAT_DIRS = ("core", "media", "events")


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _repo(tmp_path, pyproject: str | None, dirs=FLAT_DIRS, files=()):
    if pyproject is not None:
        _write(tmp_path / "pyproject.toml", pyproject)
    for d in dirs:
        _write(tmp_path / d / "__init__.py")
    for f in files:
        _write(tmp_path / f)
    return tmp_path


class Harness:
    def __init__(self, mgr, repo, monkeypatch, uv_export_rc=0, uv_export_body="django==5.0\n", has_uv=False):
        self.cmds: list[list[str]] = []
        self.logs: list[str] = []
        self.hooks: list[str] = []
        self.req_text: str | None = None
        self.mgr, self.repo = mgr, repo
        py = mgr.get_python_bin(repo)
        _write(py)
        monkeypatch.setattr(em.shutil, "which", lambda name: "uv" if (has_uv and name == "uv") else None)
        monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: self.hooks.append("imports"))
        monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: self.hooks.append("ollama"))

        def fake_run(cmd, repo_dir, log_cb=None, run_id=""):
            self.cmds.append(list(cmd))
            assert Path(repo_dir) == repo  # cwd her zaman repo_dir (goreli yollar bozulmasin)
            if cmd[0] == "uv":
                if uv_export_rc == 0:
                    Path(cmd[cmd.index("-o") + 1]).write_text(uv_export_body, encoding="utf-8")
                return uv_export_rc
            if "-r" in cmd:
                self.req_text = (Path(repo_dir) / cmd[cmd.index("-r") + 1]).read_text(encoding="utf-8")
            return 0

        monkeypatch.setattr(mgr, "_run_pip_cmd", fake_run)

    def run(self, command="pip install ."):
        return self.mgr.install_dependencies(self.repo, command, self.logs.append)

    @property
    def pip_cmds(self):
        return [c for c in self.cmds if c[0] != "uv"]


def _setup(tmp_path, monkeypatch, pyproject, dirs=FLAT_DIRS, files=(), **kw):
    repo = _repo(tmp_path, pyproject, dirs, files)
    return Harness(EnvManager(), repo, monkeypatch, **kw), repo


def _assert_unchanged(h):
    """Bugunku davranis: tek komut, `pip install .`."""
    assert len(h.cmds) == 1
    assert h.cmds[0][-2:] == ["install", "."] or h.cmds[0][-1] == "." or "." in h.cmds[0]
    assert "-r" not in h.cmds[0]


PROJ = '[project]\nname = "app"\nversion = "0"\ndependencies = ["django>=5", "requests"]\n'


def test_flat_layout_multiple_packages_installs_dependencies_only(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ)
    assert h.run() is True
    assert len(h.cmds) == 1
    cmd = h.cmds[0]
    assert cmd[1:6] == ["-m", "pip", "install", "--progress-bar", "off"]
    assert cmd[6] == "-r" and cmd[-1].endswith("repo-runner-fix152-requirements.txt")
    assert ".venv" in cmd[-1]
    assert h.req_text == "django>=5\nrequests\n"
    assert h.hooks == ["imports", "ollama"]
    assert any("Fix #152" in l for l in h.logs)
    assert not (tmp_path / "requirements.txt").exists()


def test_single_package_keeps_pip_install_dot(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ, dirs=("mypkg",))
    assert h.run() is True
    _assert_unchanged(h)
    assert h.cmds[0][-1] == "."
    assert h.cmds[0] == [str(h.mgr.get_python_bin(tmp_path)), "-m", "pip", "install", "--progress-bar", "off", "."]


def test_src_layout_is_a_package(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ, files=("src/app/__init__.py",))
    h.run()
    _assert_unchanged(h)


def test_explicit_setuptools_packages_is_a_package(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ + '[tool.setuptools]\npackages = ["core"]\n')
    h.run()
    _assert_unchanged(h)


def test_explicit_setuptools_packages_find_is_a_package(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ + '[tool.setuptools.packages.find]\ninclude = ["core*"]\n')
    h.run()
    _assert_unchanged(h)


def test_setuptools_package_dir_and_py_modules_are_packages(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ + '[tool.setuptools]\npy-modules = ["a"]\n')
    h.run()
    _assert_unchanged(h)
    h2, _ = _setup(tmp_path / "x", monkeypatch, PROJ + '[tool.setuptools.package-dir]\n"" = "lib"\n')
    h2.run()
    _assert_unchanged(h2)


def test_setup_py_or_setup_cfg_is_a_package(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ, files=("setup.py",))
    h.run()
    _assert_unchanged(h)
    h2, _ = _setup(tmp_path / "y", monkeypatch, PROJ, files=("setup.cfg",))
    h2.run()
    _assert_unchanged(h2)


def test_other_build_backend_is_a_package(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ + '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n')
    h.run()
    _assert_unchanged(h)


def test_setuptools_backend_explicit_still_non_package(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch,
                  PROJ + '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n')
    assert h.run() is True
    assert h.req_text == "django>=5\nrequests\n"


def test_uv_package_false_is_not_a_package_even_with_single_dir(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ + "[tool.uv]\npackage = false\n", dirs=("only",))
    assert h.run() is True
    assert h.req_text == "django>=5\nrequests\n"


def test_poetry_package_mode_false_uses_project_dependencies(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ + "[tool.poetry]\npackage-mode = false\n", dirs=("only",))
    assert h.run() is True
    assert h.req_text == "django>=5\nrequests\n"


def test_uv_lock_and_uv_available_uses_uv_export(tmp_path, monkeypatch):
    h, repo = _setup(tmp_path, monkeypatch, PROJ, files=("uv.lock",), has_uv=True,
                     uv_export_body="django==5.0.1\nasgiref==3.8\n")
    assert h.run() is True
    export, install = h.cmds
    assert export[:5] == ["uv", "export", "--frozen", "--no-emit-project", "--no-hashes"]
    assert "-r" in install and install[install.index("-r") + 1] == export[export.index("-o") + 1]
    assert h.req_text == "django==5.0.1\nasgiref==3.8\n"
    assert h.hooks == ["imports", "ollama"]
    assert any("uv export" in l and "Fix #152" in l for l in h.logs)


def test_uv_lock_without_uv_falls_back_to_project_dependencies(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ, files=("uv.lock",), has_uv=False)
    assert h.run() is True
    assert all(c[0] != "uv" for c in h.cmds)
    assert h.req_text == "django>=5\nrequests\n"


def test_uv_export_failure_falls_back_to_project_dependencies(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ, files=("uv.lock",), has_uv=True, uv_export_rc=2)
    assert h.run() is True
    assert h.cmds[0][0] == "uv"
    assert h.req_text == "django>=5\nrequests\n"


def test_uv_export_empty_output_falls_back(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ, files=("uv.lock",), has_uv=True, uv_export_body="# only comment\n")
    assert h.run() is True
    assert h.req_text == "django>=5\nrequests\n"


def test_extra_packages_are_kept(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ)
    assert h.run("pip install . uvicorn") is True
    cmd = h.cmds[0]
    assert cmd[-1] == "uvicorn" and "-r" in cmd and "." not in cmd


def test_environment_markers_are_preserved(tmp_path, monkeypatch):
    deps = '["tomli>=2; python_version < \'3.11\'", "pywin32; sys_platform == \'win32\'"]'
    h, _ = _setup(tmp_path, monkeypatch, f'[project]\nname = "a"\nversion = "0"\ndependencies = {deps}\n')
    assert h.run() is True
    assert h.req_text == "tomli>=2; python_version < '3.11'\npywin32; sys_platform == 'win32'\n"


def test_empty_dependencies_do_not_pretend_success(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, '[project]\nname = "a"\nversion = "0"\ndependencies = []\n')
    h.run()
    _assert_unchanged(h)
    assert any("Fix #152" in l and "çevrilemedi" in l for l in h.logs)


def test_dynamic_dependencies_are_not_invented(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch,
                  '[project]\nname = "a"\nversion = "0"\ndynamic = ["dependencies"]\n')
    h.run()
    _assert_unchanged(h)
    assert any("dynamic" in l for l in h.logs)


def test_untranslatable_poetry_dep_keeps_current_behavior_and_logs_reason(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch,
                  '[tool.poetry]\nname = "a"\n[tool.poetry.dependencies]\npython = "^3.11"\ndjango = {git = "https://example.invalid/d.git"}\n'
                  '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n')
    h.run()
    _assert_unchanged(h)
    assert any("Poetry" in l and "Fix #152" in l for l in h.logs)


def test_broken_pyproject_keeps_current_behavior(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, "[project\nthis is = not toml")
    assert h.run() is True
    _assert_unchanged(h)


def test_missing_pyproject_keeps_current_behavior(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, None)
    h.run()
    _assert_unchanged(h)


def test_option_injection_in_dependency_is_refused(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch,
                  '[project]\nname = "a"\nversion = "0"\ndependencies = ["--extra-index-url=http://x"]\n')
    h.run()
    _assert_unchanged(h)


@pytest.mark.parametrize("command", ["pip install -e .", "pip install .[extra]", "pip install --no-deps .",
                                     "pip install -r requirements.txt", "pip install ./sub"])
def test_other_install_forms_are_untouched(tmp_path, monkeypatch, command):
    h, _ = _setup(tmp_path, monkeypatch, PROJ)
    _write(tmp_path / "requirements.txt", "django\n")
    h.run(command)
    assert len(h.cmds) == 1
    assert h.cmds[0][-1] == command.split()[-1]
    assert "repo-runner-fix152-requirements.txt" not in " ".join(h.cmds[0])


def test_tool_dirs_and_excluded_names_are_not_candidates(tmp_path, monkeypatch):
    # tek gercek paket + arac/dislanan klasorler: paket sayilir, komut degismez
    dirs = ("mypkg", ".venv", "venv", "node_modules", "tests", "docs", "examples", "_private", "build", "my-dir")
    h, _ = _setup(tmp_path, monkeypatch, PROJ, dirs=dirs)
    h.run()
    _assert_unchanged(h)
    assert em._flat_layout_top_level(tmp_path)[0] == ["mypkg"]


def test_directories_without_init_count_as_candidates(tmp_path):
    for d in ("api", "web"):
        (tmp_path / d).mkdir()
    assert em._flat_layout_top_level(tmp_path)[0] == ["api", "web"]


def test_modules_only_multiple_is_non_package_but_manage_py_is_ignored(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ, dirs=(), files=("app.py", "manage.py", "setup_db.py"))
    assert h.run() is True
    assert h.req_text == "django>=5\nrequests\n"
    h2, _ = _setup(tmp_path / "z", monkeypatch, PROJ, dirs=(), files=("app.py", "manage.py"))
    h2.run()
    _assert_unchanged(h2)


def test_stopped_install_returns_false_without_hooks(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ)
    monkeypatch.setattr(h.mgr, "_run_pip_cmd", lambda *a, **k: -15)
    assert h.run() is False
    assert h.hooks == []


def test_failed_dependency_install_returns_false(tmp_path, monkeypatch):
    h, _ = _setup(tmp_path, monkeypatch, PROJ)
    monkeypatch.setattr(h.mgr, "_run_pip_cmd", lambda *a, **k: 1)
    assert h.run() is False
    assert h.hooks == []
