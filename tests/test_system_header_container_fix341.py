"""Fix #341: pip derlemesi Windows'ta sistem basligini bulamazsa (MSVC C1083) AYNI komut resmi python imajinda bir kez
denenir; apt paketleri YALNIZ deponun packages.txt dosyasindan okunur, imaj requires-python'a uyar.

Kanit (StatementSensei c42fee6 gunlugu): `pdftotext.cpp(3): fatal error C1083: Cannot open include file:
'poppler/cpp/poppler-document.h'` -> `Failed building wheel for pdftotext`; deponun packages.txt'si libpoppler-cpp-dev ister.
Surec/Docker/ag yok (shutil.which ve _is_windows sahte).
"""
import pytest

from backend.services import windows_container as wc
from backend.services.pkg_resources_dep import container_step

LOG = [
    "      pdftotext.cpp(3): fatal error C1083: Cannot open include file: 'poppler/cpp/poppler-document.h': No such file or directory",
    "  ERROR: Failed building wheel for pdftotext",
    "Failed to build pdftotext",
    "error: failed-wheel-build-for-install",
    "[ERROR] Dependency installation failed!",
]
SVC = {"framework": "streamlit", "install_command": "pip install .",
       "run_command": "python -m streamlit run app.py --server.port 8301 --server.headless true", "port": 8301,
       "working_dir": "."}
PYPROJECT = '[project]\nname = "a"\nrequires-python = ">=3.11,<3.14"\n'


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)


def _repo(tmp_path, packages="build-essential\nlibpoppler-cpp-dev\n# yorum\n\npkg-config\n", pyproject=PYPROJECT):
    if packages is not None:
        (tmp_path / "packages.txt").write_text(packages, encoding="utf-8")
    if pyproject is not None:
        (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    return tmp_path


def test_signature_needs_header_error_and_a_failed_wheel():
    assert wc.windows_signature(LOG) == wc.Signature("system_header", "#341")
    assert wc.windows_signature(LOG[:1]) is None            # tekerlek hatasi yok
    assert wc.windows_signature(LOG[1:]) is None            # baslik hatasi yok
    assert wc.windows_signature(["fatal error C1083: Cannot open include file: 'x.txt'", LOG[1]]) is None  # baslik degil


def test_same_command_in_python_image_with_repo_declared_apt_packages(win, tmp_path):
    out, sig = wc.plan_retry({}, LOG, SVC, _repo(tmp_path))
    cmd = out["run_command"]
    assert sig.family == "system_header" and out["framework"] == "streamlit_docker" and out["install_command"] is None
    assert " python:3.13 sh -c " in cmd                       # requires-python <3.14 -> en yuksek uyan surum
    assert "apt-get install -y --no-install-recommends build-essential libpoppler-cpp-dev pkg-config" in cmd
    assert f"pip install . && {container_step()} && python -m streamlit run app.py --server.port 8301" in cmd
    assert cmd.index("apt-get") < cmd.index("pip install") and "-p 8301:8301" in cmd


def test_no_packages_file_means_no_retry_and_cap_is_not_spent(win, tmp_path):
    run = {}
    assert wc.plan_retry(run, LOG, SVC, _repo(tmp_path, packages=None)) is None
    assert wc.RETRY_KEY not in run


def test_invalid_lines_are_dropped_and_names_are_bounded(win, tmp_path):
    repo = _repo(tmp_path, packages="libfoo-dev\n$(rm -rf /)\nBad Name\nlibbar1.2+x\n" + "\n".join(f"p{i}" for i in range(60)))
    out, _ = wc.plan_retry({}, LOG, SVC, repo)
    cmd = out["run_command"]
    assert "libfoo-dev libbar1.2+x p0" in cmd and "rm -rf" not in cmd and "Bad" not in cmd
    assert "p37 " in cmd and "p38" not in cmd                 # en cok 40 paket


def test_no_python_range_uses_plain_python_3(win, tmp_path):
    out, _ = wc.plan_retry({}, LOG, SVC, _repo(tmp_path, pyproject=None))
    assert " python:3 sh -c " in out["run_command"]


def test_working_dir_packages_file_and_cd(win, tmp_path):
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "packages.txt").write_text("libx-dev\n", encoding="utf-8")
    (tmp_path / "packages.txt").write_text("liby-dev\n", encoding="utf-8")
    out, _ = wc.plan_retry({}, LOG, {**SVC, "working_dir": "web"}, tmp_path)
    assert "libx-dev" in out["run_command"] and "liby-dev" not in out["run_command"]
    assert "cd web && pip install ." in out["run_command"]


def test_retry_cap_is_one(win, tmp_path):
    run, repo = {}, _repo(tmp_path)
    assert wc.plan_retry(run, LOG, SVC, repo) is not None
    assert wc.plan_retry(run, LOG, SVC, repo) is None


# --- regresyon: bu kural baska imzalari ve donuslerini degistirmez ---
def test_non_windows_or_no_docker_is_unchanged(monkeypatch, tmp_path):
    monkeypatch.setattr(wc, "_is_windows", lambda: False)
    assert wc.plan_retry({}, LOG, SVC, _repo(tmp_path)) is None


def test_node_service_is_not_given_a_python_container(win, tmp_path):
    svc = {**SVC, "framework": "node", "install_command": "npm install", "run_command": "npm start"}
    assert wc.plan_retry({}, LOG, svc, _repo(tmp_path)) is None


def test_python_build_tool_signature_still_uses_plain_python_3_without_packages_file(win, tmp_path):
    lines = ['subprocess.check_call(["npm", "ci"])', "FileNotFoundError: [WinError 2] x"]
    out, sig = wc.plan_retry({}, lines, SVC, _repo(tmp_path, packages="libfoo-dev\n"))
    assert sig.family == "python_build_tool" and " python:3 sh -c " in out["run_command"]
    assert "libfoo-dev" not in out["run_command"]
