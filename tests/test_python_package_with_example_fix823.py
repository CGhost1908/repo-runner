"""Fix #823: README'sinde sunucu komutu olan `example/` Django projesi bulunan paket kutuphane sayilmaz (dj-bolt/django-bolt), ag yok."""
from backend.services.detector import StackDetector
from backend.services.runnability import classify

PYPROJECT = ('[project]\nname = "django-bolt"\nversion = "1"\ndependencies = ["Django>=5"]\n'
             'classifiers = ["Topic :: Software Development :: Libraries :: Application Frameworks"]\n')
LIB = {"pyproject.toml": PYPROJECT, "python/django_bolt/__init__.py": "x = 1\n"}


def analyze(tmp_path, files):
    for rel, text in {**LIB, **files}.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8301)


def test_package_without_example_is_still_a_library(tmp_path):
    info = analyze(tmp_path, {})
    assert info.framework == "library" and classify(info)["verdict"] == "out_of_scope"


def test_example_project_documented_with_a_serve_command_is_not_labelled(tmp_path):
    info = analyze(tmp_path, {"python/example/manage.py": "x=1\n",
                              "python/example/README.md": "```bash\npython manage.py runbolt --port 8001\n```\n"})
    assert info.framework != "library" and classify(info)["verdict"] != "out_of_scope"


def test_example_without_documented_serve_command_keeps_the_label(tmp_path):
    info = analyze(tmp_path, {"example/manage.py": "x=1\n", "example/README.md": "Run the tests with pytest.\n"})
    assert info.framework == "library"


def test_manage_py_under_tests_keeps_the_label(tmp_path):
    info = analyze(tmp_path, {"tests/manage.py": "x=1\n", "tests/README.md": "python manage.py runserver\n"})
    assert info.framework == "library"
