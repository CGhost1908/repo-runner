"""Fix #877: kurulu paketin icindeki surum uyumsuzlugunda paketler commit tarihine cekilir (hugging_face_code_AI)."""
import pytest

from backend.services import dated_packages_retry as dated
from backend.services.env_manager import EnvManager

TRACE = ["Traceback (most recent call last):", r'  File "C:\ws\app\.venv\lib\site-packages\jinja2\utils.py", line 515, in __getitem__',
         "    rv = self._mapping[key]", "TypeError: unhashable type: 'dict'"]
SVC = {"run_command": "python app.py", "install_command": "pip install -r requirements.txt"}


def test_retries_once_after_a_successful_reinstall():
    run, calls = {}, []
    out = dated.plan_retry(run, TRACE, SVC, lambda: calls.append(1) or True)
    assert out == {**SVC, "install_command": None}
    assert dated.plan_retry(run, TRACE, SVC, lambda: calls.append(1) or True) is None and calls == [1]


def test_failed_reinstall_is_not_retried():
    assert dated.plan_retry({}, TRACE, SVC, lambda: False) is None


@pytest.mark.parametrize("lines", [
    [TRACE[0], '  File "C:\\ws\\app\\main.py", line 3, in <module>', TRACE[3]],
    [*TRACE[:3], "ConnectionError: refused"], [*TRACE[:3], "ImportError: DLL load failed while importing x"], TRACE[3:], []])
def test_other_failures_do_not_reinstall(lines):
    assert dated.plan_retry({}, lines, SVC, lambda: pytest.fail("reinstalled")) is None


@pytest.mark.parametrize("pinned_too", [False, True])
def test_all_pinned_file_is_dated_only_on_request(tmp_path, monkeypatch, pinned_too):
    (tmp_path / "requirements.txt").write_text("gradio==4.44.1\n", encoding="utf-8")
    manager, seen = EnvManager(), []
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _dir: "2025-01-05"))
    monkeypatch.setattr("backend.services.env_manager.shutil.which", lambda _name: "uv")
    monkeypatch.setattr(EnvManager, "_run_pip_cmd", lambda self, cmd, *a, **k: seen.append(cmd) or 0)
    ok = manager._try_temporal_install(tmp_path, tmp_path / "python.exe", SVC["install_command"], None, "r", pinned_too=pinned_too)
    assert ok is pinned_too
    assert [("--upgrade" in cmd, "2025-01-05T23:59:59Z" in cmd) for cmd in seen] == ([(True, True)] if pinned_too else [])
