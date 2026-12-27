"""Fix #112: shell-only Dockerfile ve setup.py scripts=[...] icin Python CLI tespiti."""
from pathlib import Path

from backend.services.detector import StackDetector, _dockerfile_is_shell_only


def _write(base: Path, rel: str, content: str) -> Path:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return p


def test_mininet_wifi_layout_setup_scripts_and_cmd_bash_is_cli(tmp_path: Path):
    _write(
        tmp_path,
        "setup.py",
        (
            "from setuptools import setup\n"
            "from os.path import join\n"
            "scripts = [join('bin', filename) for filename in ['mn']]\n"
            "setup(name='mininet-wifi', install_requires=['setuptools', 'matplotlib'])\n"
        ),
    )
    _write(tmp_path, "bin/mn", "#!/usr/bin/env python3\nprint('mn')\n")
    _write(tmp_path, "Dockerfile", 'FROM python:3.9\nWORKDIR /app\nCMD [ "/bin/bash" ]\n')

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "cli"
    assert info.run_command is None


def test_dockerfile_with_expose_or_python_cmd_is_not_cli(tmp_path: Path):
    _write(
        tmp_path,
        "setup.py",
        "from setuptools import setup\nsetup(name='svc', scripts=['bin/tool'])\n",
    )
    _write(tmp_path, "Dockerfile", 'FROM python:3.11\nEXPOSE 8000\nCMD ["python", "app.py"]\n')

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework != "cli"


def test_setup_py_scripts_without_dockerfile_is_cli_not_library(tmp_path: Path):
    _write(
        tmp_path,
        "setup.py",
        "from setuptools import setup\nsetup(name='mytool', scripts=['bin/tool'])\n",
    )
    _write(tmp_path, "mytool/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "cli"
    assert info.run_command is None


def test_setup_py_scripts_with_flask_dependency_is_not_cli(tmp_path: Path):
    _write(
        tmp_path,
        "setup.py",
        "from setuptools import setup\nsetup(name='webapp', scripts=['bin/tool'], install_requires=['flask>=3.0'])\n",
    )
    _write(tmp_path, "webapp/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework != "cli"


def test_cmd_sh_dockerfile_with_pyproject_scripts_is_cli(tmp_path: Path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "shcli"\nversion = "0.1.0"\ndependencies = ["rich"]\n\n[project.scripts]\nshcli = "shcli:main"\n',
    )
    _write(tmp_path, "Dockerfile", "FROM python:3.12-slim\nCMD sh\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "cli"
    assert info.run_command is None


def test_expose_plus_cmd_bash_is_not_shell_only(tmp_path: Path):
    df = _write(tmp_path, "Dockerfile", "FROM ubuntu:22.04\nEXPOSE 8080\nCMD bash\n")

    assert _dockerfile_is_shell_only(df) is False


def test_empty_setup_scripts_is_not_cli(tmp_path: Path):
    _write(
        tmp_path,
        "setup.py",
        "from setuptools import setup\nsetup(name='purelib', scripts=[])\n",
    )
    _write(tmp_path, "purelib/__init__.py", "")

    info_no_df = StackDetector().analyze(tmp_path, port=8000)
    assert info_no_df.framework == "library"

    _write(tmp_path, "Dockerfile", 'FROM python:3.11\nCMD ["/bin/bash"]\n')
    info_with_df = StackDetector().analyze(tmp_path, port=8000)
    assert info_with_df.framework != "cli"


def test_dockerfile_is_shell_only_unit_cases(tmp_path: Path):
    assert _dockerfile_is_shell_only(tmp_path / "missing") is False

    df_comments = _write(
        tmp_path,
        "Dockerfile",
        '# EXPOSE 8000\n# CMD ["python", "app.py"]\nFROM python:3.11\nENTRYPOINT ["/bin/zsh", "-l"]\n',
    )
    assert _dockerfile_is_shell_only(df_comments) is True

    df_shell_c = _write(
        tmp_path,
        "Dockerfile",
        'FROM python:3.11\nCMD ["/bin/sh", "-c", "python app.py"]\n',
    )
    assert _dockerfile_is_shell_only(df_shell_c) is False

    df_overridden = _write(
        tmp_path,
        "Dockerfile",
        'FROM python:3.11\nCMD ["/bin/bash"]\nCMD ["uvicorn", "main:app"]\n',
    )
    assert _dockerfile_is_shell_only(df_overridden) is False

    df_no_cmd = _write(tmp_path, "Dockerfile", "FROM python:3.11\nRUN pip install . \n")
    assert _dockerfile_is_shell_only(df_no_cmd) is False
