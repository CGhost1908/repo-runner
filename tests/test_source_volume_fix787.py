"""Fix #787/#840: cok dosyali depoda kaynak birime klonlanir; ek izleme derleme sinirini ikiye katlamaz."""
import asyncio
import subprocess

import pytest

from backend.services import build_progress, late_health, source_volume


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "src").mkdir()
    for i in range(12):
        (tmp_path / "src" / f"a{i}.rb").write_text("1", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "x")
    return tmp_path


def _cmd(repo, script="bundle install && bundle exec rails server", workdir="/app"):
    return ["docker", "run", "--rm", "-p", "8301:8301", "-v", f"{repo.as_posix()}:/app", "-v", "rr_cache_x_node_modules:/app/node_modules",
            "-w", workdir, "ruby:3.2", "sh", "-c", script]


@pytest.fixture(autouse=True)
def _small(monkeypatch):
    monkeypatch.setattr(source_volume, "MIN_FILES", 10)


def test_source_moves_to_a_named_volume(repo):
    (repo / ".env").write_text("A=1", encoding="utf-8")
    (repo / "src" / "a0.rb").write_text("degisti", encoding="utf-8")
    (repo / "target").mkdir()
    (repo / "target" / "x.class").write_text("", encoding="utf-8")
    out, note = source_volume.rewrite(_cmd(repo, workdir="/app/src"), repo)
    assert f"{repo.as_posix()}:/rr-src:ro" in out and out[out.index("-w") + 1] == "/"
    assert [a for a in out if a.endswith(":/app")][0].startswith("rr_cache_") and "node_modules" not in " ".join(out[:-1])
    assert ".env" in out[-1] and "src/a0.rb" in out[-1] and "x.class" not in out[-1]
    assert out[-1].endswith("cd /app/src && { bundle install && bundle exec rails server; }") and "12 dosya" in note


@pytest.mark.parametrize("change", ["node", "small", "lfs", "other_folder", "not_docker", "many_prepared"])
def test_other_commands_are_unchanged(repo, monkeypatch, change):
    cmd = _cmd(repo)
    if change == "node":
        cmd = _cmd(repo, "npm install && npm start")
    elif change == "small":
        monkeypatch.setattr(source_volume, "MIN_FILES", 1000)
    elif change == "lfs":
        (repo / ".gitattributes").write_text("*.bin filter=lfs", encoding="utf-8")
    elif change == "other_folder":
        cmd[6] = "C:/baska:/app"
    elif change == "not_docker":
        cmd = ["bundle", "exec", "rails", "server"]
    else:
        monkeypatch.setattr(source_volume, "MAX_PREPARED", 0)
        (repo / ".env").write_text("A=1", encoding="utf-8")
    assert source_volume.rewrite(cmd, repo) == (cmd, "")


class Alive:
    def poll(self):
        return None


@pytest.mark.parametrize("spent, longest", [(0.0, build_progress.BUILD_CAP_S), (2600.0, late_health.LATE_HEALTH_S + 20)])
def test_build_time_already_spent_counts(monkeypatch, spent, longest):
    now = {"t": 0.0}

    async def check(port, timeout_seconds, run_id=None):
        now["t"] += timeout_seconds
        return False

    async def no_sleep(seconds, real=asyncio.sleep):
        await real(0)

    monkeypatch.setattr(late_health.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(late_health.build_progress.BuildProgress, "active", lambda self: True)
    out = asyncio.run(late_health.watch({"status": "running", "logs": []}, "r", Alive(), 8301, check, lambda x: None, lambda: None,
                                        lambda x: None, clock=lambda: now["t"], spent_s=spent))
    assert out == "timeout" and now["t"] <= longest + 20


@pytest.mark.parametrize("workdir, entered", [("/app", "/rr-repo/src"), ("/app/x", "/rr-repo/src/x")])
def test_go_service_in_a_subfolder_uses_the_whole_repo(repo, workdir, entered):
    cmd = _cmd(repo, "go mod download && go run .", workdir)
    cmd[6] = f"{repo.as_posix()}/src:/app"
    out, note = source_volume.rewrite(cmd, repo)
    assert f"{repo.as_posix()}:/rr-src:ro" in out and any(a.startswith("rr_cache_") and a.endswith(":/rr-repo") for a in out)
    assert "ln -sfn /rr-repo/src /app" in out[-1] and f"cd {entered} && {{ go mod download" in out[-1]
    assert "12 dosya" in note


def test_root_folder_copied_into_the_service_counts_and_is_recreated_in_the_volume():
    tracked = {"data/a.csv", "data/x/b.csv", "backend/main.go"}
    copied = ["backend/data/a.csv", "backend/data/x/b.csv"]
    assert source_volume._root_copies([*copied, "backend/.env"], tracked, "backend") == {"data": 2}
    assert source_volume._root_copies([*copied, "backend/data/extra.csv"], tracked, "backend") == {}
    assert source_volume._root_copies(["data/a.csv"], tracked, "backend") == {}


@pytest.mark.parametrize("script, copied", [
    ("(pip install . && true) && python manage.py runserver", True), ("pip install .; python app.py", True),
    ("pip install -e . && python app.py", False), ("pip install -r requirements.txt && python app.py", False),
    ("pip install ./tool && python app.py", False), ("pip install .[dev] && python app.py", True)])
def test_python_package_install_uses_the_container_disk_fix940(repo, script, copied):
    cmd = _cmd(repo, script)
    out, note = source_volume.rewrite(cmd, repo)
    assert (out != cmd, bool(note)) == (copied, copied)
