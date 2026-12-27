"""Go modul oncesi (dep) repolari ve on derleme bekleyen Dockerfile'lar (Fix #37). Ag/derleme yok."""
import shutil
from pathlib import Path

from backend.services import polyglot
from backend.services.polyglot import (
    _plan, analyze_polyglot, dockerfile_needs_prebuilt, infer_go_module_path,
)

NOTE = "Go modül öncesi (dep) → go.mod üretilecek"


def _dep_repo(tmp_path: Path, name="proj") -> Path:
    r = tmp_path / name
    (r / "cmd" / "app").mkdir(parents=True)
    (r / "Gopkg.toml").write_text("# dep\n", encoding="utf-8")
    (r / "cmd" / "app" / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
    return r


def _git_origin(repo: Path, url: str):
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text(f'[remote "origin"]\n\turl = {url}\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n')


def test_dep_repo_gets_go_plan(tmp_path):
    r = _dep_repo(tmp_path)
    _git_origin(r, "https://github.com/x/y.git")
    plan = _plan(r, 8000)
    assert plan["framework"] == "go"
    assert plan["install"] == "go mod init github.com/x/y && go mod tidy"
    assert plan["run"].startswith("go run ./cmd/app")


def test_module_path_import_comment_wins(tmp_path):
    r = _dep_repo(tmp_path)
    _git_origin(r, "git@github.com:a/b.git")
    (r / "doc.go").write_text('package foo // import "example.org/foo"\n', encoding="utf-8")
    assert infer_go_module_path(r) == "example.org/foo"


def test_module_path_glide_name(tmp_path):
    r = tmp_path / "g"
    r.mkdir()
    (r / "glide.yaml").write_text("package: github.com/q/glided\nimport: []\n")
    _git_origin(r, "https://github.com/other/thing")
    assert infer_go_module_path(r) == "github.com/q/glided"


def test_module_path_git_origin_https_and_ssh(tmp_path):
    a = _dep_repo(tmp_path, "a")
    _git_origin(a, "https://github.com/o/r.git")
    assert infer_go_module_path(a) == "github.com/o/r"
    b = _dep_repo(tmp_path, "b")
    _git_origin(b, "git@github.com:o2/r2.git")
    assert infer_go_module_path(b) == "github.com/o2/r2"


def test_module_path_falls_back_to_dir_name(tmp_path):
    assert infer_go_module_path(_dep_repo(tmp_path, "lonely")) == "lonely"


def test_vendor_without_modules_txt_uses_mod_mod(tmp_path):
    r = _dep_repo(tmp_path)
    (r / "vendor").mkdir()
    assert "-mod=mod" in _plan(r, 8000)["run"]
    (r / "vendor" / "modules.txt").write_text("")
    assert "-mod=mod" not in _plan(r, 8000)["run"]


def test_gomod_repo_unchanged(tmp_path):
    r = _dep_repo(tmp_path)
    (r / "go.mod").write_text("module x\n")
    plan = _plan(r, 8000)
    assert plan["install"] == "go mod download"
    assert "note" not in plan


def test_dep_note_in_detected_files(tmp_path, monkeypatch):
    r = _dep_repo(tmp_path)
    monkeypatch.setattr(shutil, "which", lambda t: "/bin/go" if t == "go" else None)
    stack = analyze_polyglot(r, 8000, [], [])
    assert stack.framework == "go" and NOTE in stack.detected_files


def test_prebuilt_dockerfile_true(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM alpine\nCOPY ./bin /usr/local/bin/\nRUN apk add curl\n")
    assert dockerfile_needs_prebuilt(tmp_path) is True


def test_prebuilt_via_gitignore(tmp_path):
    (tmp_path / ".gitignore").write_text("out\n")
    (tmp_path / "Dockerfile").write_text("FROM alpine\nCOPY out/app /app\n")
    assert dockerfile_needs_prebuilt(tmp_path) is True


def test_multistage_build_dockerfile_false(tmp_path):
    (tmp_path / "Dockerfile").write_text(
        "FROM golang AS build\nCOPY . .\nRUN go build -o /bin/app ./cmd/app\nFROM alpine\nCOPY --from=build /bin/app /bin/\n")
    assert dockerfile_needs_prebuilt(tmp_path) is False


def test_prebuilt_dockerfile_skipped_in_analyze(tmp_path, monkeypatch):
    r = _dep_repo(tmp_path)
    (r / "Dockerfile").write_text("FROM alpine\nCOPY ./bin /usr/local/bin/\n")
    monkeypatch.setattr(shutil, "which", lambda t: "/bin/docker" if t == "docker" else None)
    stack = analyze_polyglot(r, 8000, [], [])
    assert stack.framework == "go_docker"  # Go yok -> konteyner plani, Dockerfile degil
    assert "docker build" not in stack.run_command


def test_prebuilt_dockerfile_without_plan_returns_none_with_docker(tmp_path, monkeypatch):
    (tmp_path / "Dockerfile").write_text("FROM alpine\nCOPY ./bin /usr/local/bin/\n")
    monkeypatch.setattr(shutil, "which", lambda t: "/bin/docker")
    assert analyze_polyglot(tmp_path, 8000, [], []) is None
