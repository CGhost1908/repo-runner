"""Fix #806: Streamlit CLI'ini cagiran baslatici yerine actigi uygulama calistirilir (benjamin-awd/StatementSensei)."""
import pytest

from backend.services.detector import StackDetector
from backend.services.streamlit_launcher import launched_app

LAUNCHER = ('import sys\nimport streamlit.web.cli as stcli\n\nif __name__ == "__main__":\n'
            '    sys.argv = ["streamlit", "run", resolve_path("webapp/app.py"), "--server.headless=true"]\n    sys.exit(stcli.main())\n')


def _repo(tmp_path, launcher=LAUNCHER):
    (tmp_path / "webapp").mkdir()
    (tmp_path / "webapp" / "app.py").write_text("import streamlit as st\nst.write(1)\n", encoding="utf-8")
    (tmp_path / "entrypoint.py").write_text(launcher, encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("streamlit\n", encoding="utf-8")


@pytest.mark.parametrize("line", [
    "import streamlit.web.cli as stcli", "from streamlit.web import cli as stcli", "from streamlit.web import bootstrap",
    "from streamlit import cli as stcli", "from streamlit.web.cli import main",
])
def test_launcher_resolves_to_its_app(tmp_path, line):
    _repo(tmp_path, LAUNCHER.replace("import streamlit.web.cli as stcli", line))
    assert launched_app(tmp_path, "entrypoint.py") == "webapp/app.py"


@pytest.mark.parametrize("launcher", [
    'import streamlit as st\nst.page_link("webapp/app.py")\n',  # baslatici degil, gercek sayfa
    LAUNCHER.replace("webapp/app.py", "missing.py"),
    LAUNCHER + "def broken(:\n",
])
def test_entry_is_kept_when_unsure(tmp_path, launcher):
    _repo(tmp_path, launcher)
    assert launched_app(tmp_path, "entrypoint.py") == "entrypoint.py"


def test_two_candidates_are_not_guessed(tmp_path):
    _repo(tmp_path, LAUNCHER + 'OTHER = "webapp/admin.py"\n')
    (tmp_path / "webapp" / "admin.py").write_text("import streamlit as st\n", encoding="utf-8")
    assert launched_app(tmp_path, "entrypoint.py") == "entrypoint.py"


def test_no_entry():
    assert launched_app(None, None) is None


def test_detector_runs_the_app_not_the_launcher(tmp_path):
    _repo(tmp_path)
    stack = StackDetector().analyze(tmp_path, port=8301)
    assert "streamlit run webapp/app.py" in stack.run_command
