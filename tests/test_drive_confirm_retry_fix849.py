"""Fix #849: Google Drive buyuk dosya onayi (Mukosame/Anime2Sketch 64b28f2)."""
import os
import subprocess
import sys

import pytest

from backend.services import drive_confirm_retry as dc
from backend.services import named_env_retry

LOG = ['    torchtext.utils.download_from_url("https://drive.google.com/uc?id=1RILKwUdjjBB", root="./weights/")',
       "    d = r.headers['content-disposition']", "KeyError: 'content-disposition'"]
SVC = {"framework": "gradio", "run_command": "python gradiodemo.py", "install_command": "pip install -r requirements.txt"}


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setattr(dc.Path, "home", classmethod(lambda cls: tmp_path / "home"))


def test_same_command_is_repeated_once_with_the_redirect():
    run = {}
    out = dc.plan_retry(run, LOG, SVC)
    assert out["run_command"] == SVC["run_command"] and out["install_command"] is None
    assert run["retry_env"]["PYTHONPATH"].split(os.pathsep)[0].endswith("drive-confirm")
    assert dc.plan_retry(run, LOG, SVC) is None


def test_other_failures_and_container_commands_are_left_alone():
    assert dc.plan_retry({}, ["KeyError: 'content-disposition'"], SVC) is None
    assert dc.plan_retry({}, LOG[:1], SVC) is None
    assert dc.plan_retry({}, LOG, {**SVC, "run_command": "docker run x"}) is None


def test_service_python_path_is_kept_next_to_the_shim():
    given = os.pathsep.join(("repo", "repo/src"))
    _, env = named_env_retry.apply(["python", "a.py"], {"PYTHONPATH": given}, {"PYTHONPATH": "shim"})
    assert env["PYTHONPATH"].split(os.pathsep) == ["shim", "repo", "repo/src"]


def test_real_python_redirects_only_drive_downloads(tmp_path):
    (tmp_path / "requests.py").write_text(
        "class Session:\n    def request(self, method, url, **kw):\n        return url\n", encoding="utf-8")
    code = ("import requests; s = requests.Session()\n"
            "for u in ('https://drive.google.com/uc?export=download&id=AB_1', 'https://drive.google.com/drive/folders/x',\n"
            "          'https://example.com/uc?id=1'): print(s.request('GET', u))")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join((str(dc.write_script(tmp_path / "shim")), str(tmp_path)))}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env)
    assert out.stdout.split() == ["https://drive.usercontent.google.com/download?id=AB_1&export=download&confirm=t",
                                  "https://drive.google.com/drive/folders/x", "https://example.com/uc?id=1"], out.stderr
