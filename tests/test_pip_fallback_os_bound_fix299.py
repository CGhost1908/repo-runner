"""Fix #299: the unpinned pip fallback skips distro-bound packages (python-apt, dbus-python, distro-info, ...).

A `pip freeze` taken on a Linux distro pins them to versions absent from PyPI; building them needs system headers and
hung the fallback until the run cap. Other packages and the first (pinned) attempt are unchanged. No network.
"""
from pathlib import Path

from backend.services.env_manager import EnvManager, is_os_bound_requirement


def test_helper_matches_names_only():
    assert is_os_bound_requirement("dbus-python")
    assert is_os_bound_requirement("Python_Apt")
    assert is_os_bound_requirement("PyGObject")
    assert not is_os_bound_requirement("Django")
    assert not is_os_bound_requirement("requests")


def test_fallback_skips_os_bound_but_keeps_rest(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text(
        "Django==4.2\ndbus-python==1.2.16\ndistro-info===0.23ubuntu1\nrequests==2.31.0\n", encoding="utf-8")
    manager = EnvManager()
    fake_py = tmp_path / "python.exe"
    fake_py.write_text("", encoding="utf-8")
    monkeypatch.setattr(manager, "get_python_bin", lambda repo_dir: fake_py)
    monkeypatch.setattr(manager, "_try_non_package_install", lambda *a, **k: None)
    monkeypatch.setattr(manager, "_try_temporal_install", lambda *a, **k: False)
    monkeypatch.setattr(manager, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(manager, "ensure_ollama_service", lambda *a, **k: None)
    calls = []

    def fake_pip(cmd, repo_dir, log_cb, run_id=""):
        calls.append(cmd)
        return 1 if len(calls) == 1 else 0

    monkeypatch.setattr(manager, "_run_pip_cmd", fake_pip)
    assert manager.install_dependencies(tmp_path, "pip install -r requirements.txt") is True
    fallback = calls[1]
    assert "Django" in fallback and "requests" in fallback
    assert "dbus-python" not in fallback and "distro-info" not in fallback
