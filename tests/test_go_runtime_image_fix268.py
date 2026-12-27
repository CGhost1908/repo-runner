"""Fix #268: go.mod `go 1.X` + a runtime-bound module (bytedance/sonic) pins golang:1.X; other Go projects keep golang:1."""
from backend.services import polyglot


def _go(root, gomod):
    (root / "go.mod").write_text(gomod, encoding="utf-8")
    (root / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")


def test_sonic_pins_the_go_directive_version(tmp_path):
    _go(tmp_path, "module github.com/go-eagle/eagle\n\ngo 1.22\n\nrequire (\n\tgithub.com/bytedance/sonic v1.14.1\n)\n")
    assert polyglot._go_runtime_image(tmp_path) == "golang:1.22"
    assert polyglot._plan(tmp_path, 8080)["image"] == "golang:1.22"


def test_patch_level_and_indirect_sonic(tmp_path):
    _go(tmp_path, "module x\n\ngo 1.21.4\n\nrequire github.com/bytedance/sonic/loader v0.3.0 // indirect\n")
    assert polyglot._go_runtime_image(tmp_path) == "golang:1.21"


def test_other_go_projects_keep_latest_image(tmp_path):
    _go(tmp_path, "module x\n\ngo 1.22\n\nrequire github.com/gin-gonic/gin v1.9.1\n")
    assert polyglot._go_runtime_image(tmp_path) == "golang:1"
    assert polyglot._plan(tmp_path, 8080)["image"] == "golang:1"


def test_sonic_without_go_directive_or_gomod(tmp_path):
    _go(tmp_path, "module x\n\nrequire github.com/bytedance/sonic v1.14.1\n")
    assert polyglot._go_runtime_image(tmp_path) == "golang:1"
    (tmp_path / "go.mod").unlink()
    assert polyglot._go_runtime_image(tmp_path) == "golang:1"
