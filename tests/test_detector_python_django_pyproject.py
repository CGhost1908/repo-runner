"""Fix #76: pyproject.toml icinde django bagimliligi ve console script ile paketli Django uygulamasi algilama."""
from backend.services.detector import StackDetector


def _write(base, rel: str, content: str) -> None:
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_kolibri_like_project_dependencies_and_scripts_with_comment_only_reqs(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[project]\nname = "myapp"\nversion = "0.1.0"\n'
            'dependencies = ["django==3.2.25"]\n\n'
            '[project.scripts]\nmyapp = "myapp.cli:main"\n'
        ),
    )
    _write(tmp_path, "requirements.txt", "# bundled dependencies live in pyproject.toml\n")
    _write(tmp_path, "myapp/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "django"
    assert info.is_standard is True
    assert info.entrypoint == "myapp"
    assert info.install_command == "pip install ."
    assert info.run_command is not None
    assert "myapp" in info.run_command
    assert any("Fix #76:" in m and "myapp" in m for m in (info.detected_files or []))


def test_dependency_groups_django_and_project_scripts(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[project]\nname = "kolibri-like"\ndependencies = []\n\n'
            '[project.scripts]\nkolibri = "kolibri.utils.cli:main"\n\n'
            '[dependency-groups]\nbase = [\n  "djangorestframework==3.14.0",\n  "django==3.2.25",\n]\n'
            'test = [\n  {include-group = "base"},\n  "pytest>=8.0",\n]\n'
        ),
    )
    _write(tmp_path, "requirements.txt", "# sink file\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "django"
    assert info.entrypoint == "kolibri"
    assert info.install_command == "pip install ."
    assert info.run_command == "kolibri start"


def test_readme_command_used_when_present(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[project]\nname = "myapp"\nversion = "0.1.0"\n'
            'dependencies = ["django>=4.2"]\n\n'
            '[project.scripts]\nmyapp = "myapp.cli:main"\n'
        ),
    )
    _write(
        tmp_path,
        "README.md",
        "# MyApp\n\nRun server:\n\n```bash\nmyapp start --port 8080\n```\n",
    )

    info = StackDetector().analyze(tmp_path, port=8080)

    assert info.framework == "django"
    assert info.entrypoint == "myapp"
    assert info.run_command == "myapp start --port 8080"


def test_poetry_dependencies_and_scripts_detected_as_django(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[tool.poetry]\nname = "poetryapp"\nversion = "0.1.0"\n\n'
            '[tool.poetry.dependencies]\npython = "^3.11"\ndjango = "^4.2"\n\n'
            '[tool.poetry.scripts]\npoetryapp = "poetryapp.cli:main"\n'
        ),
    )

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "django"
    assert info.is_standard is True
    assert info.entrypoint == "poetryapp"
    assert info.run_command == "poetryapp start"


def test_django_library_without_scripts_not_treated_as_django_server(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        '[project]\nname = "drf-ext"\nversion = "0.1.0"\ndependencies = ["django>=4.0"]\n',
    )
    _write(tmp_path, "drf_ext/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework != "django"


def test_django_filter_does_not_match_exact_django_dep(tmp_path):
    _write(
        tmp_path,
        "pyproject.toml",
        (
            '[project]\nname = "mytool"\nversion = "0.1.0"\n'
            'dependencies = ["django-filter>=23.0"]\n\n'
            '[project.scripts]\nmytool = "mytool.cli:main"\n'
        ),
    )
    _write(tmp_path, "mytool/__init__.py", "")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework != "django"


def test_classic_manage_py_django_preserved(tmp_path):
    _write(tmp_path, "manage.py", "#!/usr/bin/env python\nimport django\n")
    _write(tmp_path, "requirements.txt", "django>=4.2\n")

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info.framework == "django"
    assert info.entrypoint == "manage.py"
    assert info.run_command == "python manage.py runserver 0.0.0.0:8000"


def test_malformed_pyproject_toml_does_not_crash(tmp_path):
    _write(tmp_path, "pyproject.toml", '[project]\nname = "broken"\ndependencies = ["django==4.2"\n')

    info = StackDetector().analyze(tmp_path, port=8000)

    assert info is not None
    assert info.framework != "django"
