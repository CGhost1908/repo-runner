"""Fix #593 (jetsung/hugo-side, 920b55a) ve Fix #594 (abrahamalen/alen-abraham.github.io, 920b55a)."""
import pytest

from backend.services import polyglot, windows_container as wc
from backend.services.detector import StackDetector

_STRFTIME = [
    '    env.filters["date"] = lambda d, fmt="%B %-d, %Y": d.strftime(fmt) if d else ""',
    "ValueError: Invalid format string",
    "[ERROR] Dependency installation failed!",
]
_INSTALL = "uv run --no-project --python 3.12 --with-requirements site/requirements.txt python site/build.py"


@pytest.mark.parametrize("themes_dir, linked", [("../..", True), ("../../", True), ("../themes", False), ("themes", False)])
def test_theme_is_linked_where_the_config_looks(tmp_path, monkeypatch, themes_dir, linked):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: name if name == "docker" else None)
    root = tmp_path / "hugo-side"
    for rel, text in {"theme.toml": 'name = "x"\n', "layouts/index.html": "x",
                      "exampleSite/config.toml": f'theme = "hugo-side"\nthemesDir             = "{themes_dir}"\n'}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    command = StackDetector().analyze(root, port=8301).run_command
    assert "ln -sfn /app /tmp/themes/hugo-side" in command
    assert ("ln -s /app /hugo-side" in command) is linked


def test_glibc_date_format_moves_the_build_to_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda *_: "docker")
    svc = {"framework": "generic_python", "port": 8301, "working_dir": ".", "install_command": _INSTALL,
           "run_command": "python -m http.server 8301"}
    out, sig = wc.plan_retry({}, _STRFTIME, svc, tmp_path)
    assert sig.family == "linux_strftime" and out["install_command"] is None
    assert f"pip install -q uv && {_INSTALL}" in out["run_command"] and "python -m http.server 8301" in out["run_command"]


def test_other_bad_format_is_the_repos_own_error():
    assert wc.windows_signature(["x.strftime('%Q')", "ValueError: Invalid format string"]) is None
