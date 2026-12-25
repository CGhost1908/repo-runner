"""Fix #693: README ornegindeki kabuk yorumu arguman sayilmaz; baska ikilinin ornegi secilen Go hedefine verilmez.

ehabterra/apispec 74d686f: `go run ./cmd/apidiag -o openapi.yaml '#' YAML, framework auto-detected` -> kullanim metni, cikis 2."""
import pytest

from backend.services import polyglot
from backend.services.readme_args import readme_cli_args

README = """# apispec
```bash
apispec -o openapi.yaml           # YAML, framework auto-detected
apispec -o openapi.json           # JSON
```
```bash
apispecui --dir ./my-go-project     # http://localhost:8088
apidiag   --dir ./my-go-project     # http://localhost:8080
```
"""
SERVER = 'package main\n\nimport (\n\t"flag"\n\t"net/http"\n)\n\nfunc main() { flag.Parse(); http.ListenAndServe("localhost:8080", nil) }\n'
CLI = 'package main\n\nimport "flag"\n\nfunc main() { flag.Parse() }\n'


def _repo(root, readme, mains):
    (root / "go.mod").write_text("module github.com/ehabterra/apispec\n\ngo 1.24\n", encoding="utf-8")
    (root / "README.md").write_text(readme, encoding="utf-8")
    for name, text in mains.items():
        (root / "cmd" / name).mkdir(parents=True)
        (root / "cmd" / name / "main.go").write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize("line,expected", [
    ("tool -o out.yaml           # YAML, framework auto-detected", "-o out.yaml"),
    ("tool serve  # don't stop; it <blocks>", "serve"),
    ("tool -text '# title' -color=#fff", "-text '# title' '-color=#fff'"),
    ("tool -url http://localhost/#top", "-url 'http://localhost/#top'"),
])
def test_shell_comment_is_not_an_argument(tmp_path, line, expected):
    (tmp_path / "README.md").write_text(f"```\n{line}\n```\n", encoding="utf-8")
    assert readme_cli_args(tmp_path, ["tool"]) == expected


def test_example_of_another_binary_is_not_given_to_the_chosen_one(tmp_path):
    _repo(tmp_path, README, {"apispec": CLI, "apidiag": SERVER})
    assert polyglot._plan(tmp_path, 8301)["run"].endswith(" ./cmd/apidiag")


def test_own_example_of_the_chosen_binary_is_used(tmp_path):
    readme = README.replace("apidiag   --dir ./my-go-project ", "apidiag --verbose --dir ./cmd ")
    _repo(tmp_path, readme, {"apispec": CLI, "apidiag": SERVER})
    assert polyglot._plan(tmp_path, 8301)["run"].endswith(" ./cmd/apidiag --verbose --dir ./cmd")


def test_single_binary_keeps_the_module_name_example(tmp_path):
    _repo(tmp_path, "```\napispec -text hi\n```\n", {"server": SERVER})
    assert polyglot._plan(tmp_path, 8301)["run"].endswith(" ./cmd/server -text hi")
