"""Fix #545: go.mod'suz main.go icin modul `go mod init` ile uretilir."""
import pytest

from backend.services import polyglot
from backend.services.detector import StackDetector


@pytest.fixture(autouse=True)
def _docker_on_path(monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name, *a, **k: name if name == "docker" else None)


def _repo(tmp_path, files, name="repo"):
    root = tmp_path / name
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return StackDetector().analyze(root, port=8301)


def test_main_go_without_go_mod(tmp_path):  # MrDevAnony/MyIP
    main = ('package main\nimport "github.com/gofiber/fiber/v2"\nfunc main() {\n\tapp := fiber.New()\n'
            '\tport := os.Getenv("PORT")\n\tapp.Listen("[::]:" + port)\n}\n')
    info = _repo(tmp_path, {"main.go": main, "README.md": "go mod init MyIP && go mod tidy\n"}, "MyIP")
    assert info.framework == "go_docker"
    assert "go mod init" in info.run_command and "go mod tidy" in info.run_command and "go run" in info.run_command


def test_helper_go_file_next_to_node_app_is_ignored(tmp_path):
    info = _repo(tmp_path, {"main.go": "package main\nfunc main() {}\n",
                            "package.json": '{"name":"x","scripts":{"start":"node server.js"}}', "server.js": "x"})
    assert info.framework == "node"
