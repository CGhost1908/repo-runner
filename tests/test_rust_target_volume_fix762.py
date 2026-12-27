"""Fix #762: kapsayicida cargo `target/` baglama noktasinda degil, yeniden denemede kalan adli birimde durur. Docker calismaz."""
import re
import shlex

import pytest

from backend.services import build_volumes, node_pm, polyglot, rust_build_retry, symlink_clone


def _rust(repo):
    (repo / "src").mkdir(parents=True, exist_ok=True)
    (repo / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n[dependencies]\naxum = "0.8"\n', encoding="utf-8")
    (repo / "src" / "main.rs").write_text('fn main() { axum::serve(l, app); }\n', encoding="utf-8")
    return repo


def _command(repo, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "docker" if name == "docker" else None)
    return polyglot.analyze_polyglot(repo, 8301, [], [], force_container=True).run_command


def _volume(cmd):
    m = re.search(r" -v (rr_cache_[a-z0-9_]+):/app/target ", cmd)
    return m and m.group(1)


def test_target_is_a_named_volume_after_the_repo_mount(tmp_path, monkeypatch):
    cmd = _command(_rust(tmp_path / "app"), monkeypatch)
    assert _volume(cmd) and cmd.index(':/app" ') < cmd.index(":/app/target ") < cmd.index("rust:1 ")


def test_name_is_stable_for_a_retry_and_differs_between_folders(tmp_path, monkeypatch):
    first, again = (_command(_rust(tmp_path / "x" / "backend"), monkeypatch) for _ in range(2))
    other = _command(_rust(tmp_path / "y" / "backend"), monkeypatch)
    assert _volume(first) == _volume(again) != _volume(other)


def test_memory_retry_continues_on_the_same_volume(tmp_path, monkeypatch):
    """Fix #578 derlenen paketlerin kalmasina dayanir; anonim birim `--rm` ile silinirdi."""
    cmd = _command(_rust(tmp_path / "app"), monkeypatch)
    lines = [f"$ {cmd}", "   Compiling serde v1.0.0", "[ERROR] Application process exited unexpectedly (Exit code: 137)."]
    svc = {"framework": "rust_docker", "run_command": cmd, "port": 8301, "working_dir": "."}
    retried = rust_build_retry.plan_retry({}, lines, svc, tmp_path / "app")[0]["run_command"]
    assert "CARGO_BUILD_JOBS=1" in retried and _volume(retried) == _volume(cmd)


@pytest.mark.parametrize("files, wanted", [({}, True), ({"CACHEDIR.TAG": "x", "debug/a": "x"}, True), ({"notes.md": "kaynak"}, False)],
                         ids=["bos", "cargo-ciktisi", "kaynak-klasoru"])
def test_a_source_folder_named_target_is_not_hidden(tmp_path, monkeypatch, files, wanted):
    repo = _rust(tmp_path / "app")
    for rel, text in files.items():
        (repo / "target" / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / "target" / rel).write_text(text, encoding="utf-8")
    assert bool(_volume(_command(repo, monkeypatch))) is wanted


@pytest.mark.parametrize("volume", ["-v rr_cache_ab_target:/app/target", "-v /app/node_modules", "-v /app/vendor"])
@pytest.mark.parametrize("first", [True, False], ids=["birim-once", "birim-sonra"])
def test_clone_inside_the_container_gets_an_empty_app_folder(tmp_path, monkeypatch, volume, first):
    """Fix #539 `git clone ... /app` yapar: icine birim baglanan /app bos degildir; #760 birimi one koyunca kural hic calismiyordu."""
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(symlink_clone, "flattened_links", lambda _r: ["themes/default"])
    monkeypatch.setattr(symlink_clone, "_copies", lambda *_a: [])
    mount = f'-v "{tmp_path.as_posix()}:/app"'
    options = f"{volume} {mount}" if first else f"{mount} {volume}"
    out = symlink_clone.rewrite(shlex.split(f'docker run --rm --name rr_x {options} -w /app img sh -c "run"'), tmp_path)
    assert f"{tmp_path.as_posix()}:/rr-src:ro" in out and out.count("-v") == 1 and "git clone -q /rr-src /app" in out[-1]


def test_node_service_with_flattened_links_is_cloned_again(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    (tmp_path / "package.json").write_text('{"scripts":{"dev":"vite"}}', encoding="utf-8")
    monkeypatch.setattr(symlink_clone, "flattened_links", lambda _r: ["themes/default"])
    svc = {"framework": "vite", "install_command": "npm install", "run_command": "npm run dev", "port": 8301, "working_dir": "."}
    cmd = shlex.split(node_pm.containerize_node_service(svc, tmp_path, 24)["run_command"])
    cmd[cmd.index("-w") + 1] = "/app"
    assert "git clone -q" in symlink_clone.rewrite(cmd, tmp_path)[-1]


def test_cleanup_removes_only_unused_own_volumes(monkeypatch):
    calls = []

    def docker(args):
        calls.append(args)
        return "rr_cache_old_target\nrr_cache_live_target\nmy_rr_cache_data\n" if args[:2] == ["volume", "ls"] else ""

    monkeypatch.setattr(build_volumes, "_docker", docker)
    build_volumes.discard({"rr_cache_live_target"})
    assert "dangling=true" in calls[0] and calls[1:] == [["volume", "rm", "rr_cache_old_target"]]


def test_stop_endpoint_cleans_up_and_keeps_other_active_runs(monkeypatch):
    from backend.api import routes
    seen = []
    monkeypatch.setattr(build_volumes, "discard", lambda keep: seen.append(set(keep)))
    for target in (routes.env_manager, routes.process_runner):
        monkeypatch.setattr(target, "stop", lambda _r: True)
    status = routes.StatusEnum
    monkeypatch.setattr(routes, "active_runs", {k: {"status": v, "logs": []} for k, v in (
        ("mine", status.RUNNING), ("live", status.INSTALLING), ("failed", status.FAILED), ("node", status.RUNNING))})
    monkeypatch.setattr(routes.process_runner, "cache_volumes", {n: {f"rr_cache_{n}"} for n in ("mine", "live", "failed")})
    routes.stop_run("node")
    assert seen == []
    routes.stop_run("mine")
    assert seen == [{"rr_cache_live"}]


def test_start_records_the_volumes_of_the_real_command(tmp_path, monkeypatch):
    from backend.services import process_runner as module

    class Started(Exception):
        pass

    def popen(*_a, **_k):
        raise Started

    runner = module.ProcessRunner()
    monkeypatch.setattr(runner, "_remove_container", lambda _n: None)
    monkeypatch.setattr(module.subprocess, "Popen", popen)
    cmd = "docker run --rm --name rr_x_8301 -p 8301:8301 -v rr_cache_ab_target:/app/target -w /app rust:1 sh -c true"
    with pytest.raises(Started):
        runner.start("run1:backend", cmd.split(), tmp_path)
    assert runner.cache_volumes == {"run1": {"rr_cache_ab_target"}}
