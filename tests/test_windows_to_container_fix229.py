"""Fix #229: Python kurulumu `subprocess(["npm", ...])` ile `[WinError 2]` verirse AYNI pip komutu python imajinda (npm konteynerde).

Kanit (results.jsonl son kayit): pretalx/pretalx (999) `pip install .` -> _build/backend.py build_assets() ->
`subprocess.check_call(["npm", "ci"], cwd=FRONTEND_DIR)` -> `FileNotFoundError: [WinError 2]` (Windows'ta npm bir .cmd).
Konteynerin onunde ikinci engel: python imajinda npm yok -> apt ile yalniz konteynerin icinde kurulur.
Yol (b), ust sinir 1. Surec/Docker/ag yok.
"""
import pytest

from backend.services import windows_container as wc
from backend.services.pkg_resources_dep import container_step

PRETALX = [
    "      File \"C:\\ws\\pretalx\\src\\pretalx\\_build.py\", line 74, in build_assets",
    "          subprocess.check_call([\"npm\", \"ci\"], cwd=FRONTEND_DIR)  # noqa: S607",
    "      FileNotFoundError: [WinError 2] The system cannot find the file specified",
    "  ERROR: Failed building wheel for pretalx", "[ERROR] Dependency installation failed!",
]


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker" if n == "docker" else None)


def _svc(**kw):
    return {"framework": "django", "install_command": "pip install .",
            "run_command": "python src/manage.py runserver 0.0.0.0:8308", "port": 8308, "working_dir": ".", **kw}


def test_signature_needs_winerror2_and_a_known_tool():
    assert wc.windows_signature(PRETALX) == wc.Signature("python_build_tool", "#229", "npm")
    assert wc.windows_signature(["subprocess.run([\"msgfmt\", \"-o\", x])", "FileNotFoundError: [WinError 2] x"]).tool == "msgfmt"


@pytest.mark.parametrize("lines", [
    ["subprocess.check_call([\"npm\", \"ci\"])"],                        # [WinError 2] yok
    ["FileNotFoundError: [WinError 2] The system cannot find the file"],  # arac okunamiyor
    ["subprocess.check_call([\"cmake\", \".\"])", "FileNotFoundError: [WinError 2] x"],  # izin listesinde degil
    ["FileNotFoundError: [Errno 2] No such file or directory: 'npm'"],    # Linux mesaji
])
def test_other_failures_are_not_this_signature(lines):
    assert wc.windows_signature(lines) is None


def test_same_pip_install_and_run_in_python_image_with_npm_installed_inside(win, tmp_path):
    out, sig = wc.plan_retry({}, PRETALX, _svc(), tmp_path)
    cmd = out["run_command"]
    assert out["framework"] == "django_docker" and out["install_command"] is None and sig.tool == "npm"
    assert " python:3 sh -c " in cmd and "-p 8308:8308" in cmd
    assert "apt-get install -y --no-install-recommends nodejs npm" in cmd
    assert f"pip install . && {container_step()} && python src/manage.py runserver 0.0.0.0:8308" in cmd
    assert cmd.index("apt-get") < cmd.index("pip install")


def test_working_dir_is_entered_in_the_container(win, tmp_path):
    out, _ = wc.plan_retry({}, PRETALX, _svc(working_dir="backend"), tmp_path)
    assert "cd backend && pip install ." in out["run_command"]


def test_retry_cap_is_one(win, tmp_path):
    run = {}
    assert wc.plan_retry(run, PRETALX, _svc(), tmp_path) is not None
    assert wc.plan_retry(run, PRETALX, _svc(), tmp_path) is None


# --- regresyon ---
def test_node_service_is_not_given_a_python_container(win, tmp_path):
    svc = _svc(framework="node", install_command="npm install", run_command="npm start")
    assert wc.plan_retry({}, PRETALX, svc, tmp_path) is None


def test_shell_metacharacters_in_install_leave_the_local_path(win, tmp_path):
    assert wc.plan_retry({}, PRETALX, _svc(install_command="pip install . && rm -rf /"), tmp_path) is None


def test_no_signature_or_not_windows_changes_nothing(win, tmp_path, monkeypatch):
    run = {}
    assert wc.plan_retry(run, ["Successfully installed x"], _svc(), tmp_path) is None and run == {}
    monkeypatch.setattr(wc, "_is_windows", lambda: False)
    assert wc.plan_retry({}, PRETALX, _svc(), tmp_path) is None
