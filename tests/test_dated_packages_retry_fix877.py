"""Fix #877: kurulu paketin icindeki surum uyumsuzlugunda paketler sabitlerin yayin tarihine cekilir (hugging_face_code_AI)."""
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


DATES = {"gradio": "2024-09-30", "torch": "2024-06-05"}


@pytest.mark.parametrize("text, expected", [
    ("torch==2.3.1\ngradio[oauth]==4.44.1  # ui\nflask\n", "2024-09-30"), ("gradio==4.44.1\nunknown==1.0\n", None), ("gradio>=4\n", None)])
def test_newest_pin_decides_the_date(tmp_path, monkeypatch, text, expected):
    (tmp_path / "r.txt").write_text(text, encoding="utf-8")
    monkeypatch.setattr(dated, "_release_date", lambda name, _version: DATES.get(name))
    assert dated.newest_pin_date(tmp_path / "r.txt") == expected


@pytest.mark.parametrize("pin_date", [None, "2024-09-30"])
def test_all_pinned_file_with_a_recent_commit_uses_the_pin_date(tmp_path, monkeypatch, pin_date):
    (tmp_path / "requirements.txt").write_text("gradio==4.44.1\n", encoding="utf-8")
    manager, seen = EnvManager(), []
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda _dir: "2999-01-01"))
    monkeypatch.setattr("backend.services.env_manager.shutil.which", lambda _name: "uv")
    monkeypatch.setattr(EnvManager, "_run_pip_cmd", lambda self, cmd, *a, **k: seen.append(cmd) or 0)
    ok = manager._try_temporal_install(tmp_path, tmp_path / "python.exe", SVC["install_command"], None, "r", pin_date=pin_date)
    assert ok is bool(pin_date)
    assert [("--reinstall" in cmd, "2024-09-30T23:59:59Z" in cmd) for cmd in seen] == ([(True, True)] if pin_date else [])
