"""Fix #539: git symlinks flattened to text files on Windows -> clone inside the container (offline, tmp_path, local git)."""
import subprocess
from pathlib import Path

from backend.services import symlink_clone as sc


def _git(repo: Path, *args: str, data: str | None = None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True, text=True, check=True).stdout.strip()


def _repo(tmp_path: Path, links: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for path, target in links.items():  # tracked as mode 120000, checked out as a plain text file (the Windows clone)
        sha = _git(repo, "hash-object", "-w", "--stdin", data=target)
        _git(repo, "update-index", "--add", "--cacheinfo", f"120000,{sha},{path}")
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(target, encoding="utf-8")
    return repo


def _cmd(repo: Path) -> list[str]:
    return ["docker", "run", "--rm", "-p", "8301:8301", "-v", f"{repo}:/app", "-w", "/app", "ruby:3.4", "sh", "-c", "bundle exec rails server"]


def test_flattened_link_clones_inside_container(tmp_path):
    repo = _repo(tmp_path, {"app/assets/images/themes/default": "../default_theme"})
    (repo / "config").mkdir()
    (repo / "config" / "tess.yml").write_text("x: 1", encoding="utf-8")  # generated, untracked
    out = sc.rewrite(_cmd(repo), repo)
    assert out != _cmd(repo)
    assert out[out.index("-v") + 1] == f"{repo}:/rr-src:ro" and out[out.index("-w") + 1] == "/"
    script = out[-1]
    assert "git clone -q /rr-src /app" in script and "cp --parents config/tess.yml /app/" in script
    assert "themes/default /app/" not in script and script.endswith("{ bundle exec rails server; }")


def test_no_signal_keeps_command_identical(tmp_path):
    repo = _repo(tmp_path, {})
    assert sc.rewrite(_cmd(repo), repo) == _cmd(repo)
    assert sc.rewrite(["python", "app.py"], repo) == ["python", "app.py"]


def test_doc_tool_and_outside_links_do_not_trigger(tmp_path):
    repo = _repo(tmp_path, {"CLAUDE.md": "AGENTS.md", "docs/a.md": "b.md", ".claude/x": "y", "lib/out": "../../etc/passwd",
                            "lib/abs": "/etc/passwd"})
    assert sc.flattened_links(repo) == []
    assert sc.rewrite(_cmd(repo), repo) == _cmd(repo)


def test_real_symlink_or_other_mount_is_left_alone(tmp_path):
    repo = _repo(tmp_path, {"a/b": "../c"})
    other = tmp_path / "other"
    other.mkdir()
    assert sc.rewrite(_cmd(other), repo) == _cmd(other)
