"""Fix #689: tarihli kurulum (`uv ... --exclude-newer`) komutun `-r` disindaki isteklerini de kurar (ag ve uv yok).

davidefiocco/streamlit-fastapi-model-serving 325707c: `pip install -r requirements.txt uvicorn`; Python 3.10'a gecince tarihli
kurulum "Installed 20 packages" dedi, uvicorn yoktu, basari sayildi -> `No module named uvicorn`."""
import pytest

from tests.test_python_abi_switch_fix664 import COMMAND, HINT, manager  # noqa: F401


def _install(manager, tmp_path, command, *script):
    mgr, cmds, built, queue = manager
    queue += script
    return mgr.install_dependencies(tmp_path, command, lambda _l: None), cmds, built


def test_detector_package_survives_the_python_switch(tmp_path, manager):  # noqa: F811
    ok, cmds, built = _install(manager, tmp_path, COMMAND, (1, [HINT]), (0, []))
    assert ok and built == ["3.10"] and all("uvicorn" in c and "--exclude-newer" in c for c in cmds)


@pytest.mark.parametrize("command,expected", [
    ("pip install -r requirements.txt", ["-r", "requirements.txt"]),
    ("pip install -r requirements.txt -r dev.txt gunicorn==21.2.0", ["-r", "requirements.txt", "-r", "dev.txt", "gunicorn==21.2.0"]),
    ("pip install --no-cache-dir -r requirements.txt -e .", ["-r", "requirements.txt", "-e", "."]),
    ("pip install -r requirements.txt .", ["-r", "requirements.txt", "."]),
    ("pip install -c limits.txt -r requirements.txt", ["-c", "limits.txt", "-r", "requirements.txt"]),
    ("pip install --progress-bar off -r requirements.txt uvicorn", ["-r", "requirements.txt", "uvicorn"]),
])
def test_everything_the_command_asks_for_is_installed(tmp_path, manager, command, expected):  # noqa: F811
    _, cmds, _ = _install(manager, tmp_path, command, (0, []))
    assert cmds[0][cmds[0].index("--python") + 2:cmds[0].index("--exclude-newer")] == expected
