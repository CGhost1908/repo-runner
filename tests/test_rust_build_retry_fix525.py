"""Fix #525/#526/#527: bagimlilik kaynakli Rust derleme hatalari (gunlukler: mCaptcha 4dde2e7, glossary-rs 6c868ad)."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig, StatusEnum
from backend.services import early_verdict, polyglot
from backend.services import rust_build_retry as rb

GLOSSARY = r'''$ cargo build
error[E0432]: unresolved import `actix_rt::net`
  --> C:\Users\Eren\.cargo\registry\src\index.crates.io-1949cf8c6b5b557f\actix-server-2.7.0\src\builder.rs:3:15
   |
 3 | use actix_rt::net::TcpStream;
   |               ^^^ could not find `net` in `actix_rt`
   |
note: found an item that was configured out
  --> C:\Users\Eren\.cargo\registry\src\index.crates.io-1949cf8c6b5b557f\actix-rt-2.16.0\src\lib.rs:82:9
   |
81 | #[cfg(feature = "net")]
   |       --------------- the item is gated behind the `net` feature
82 | pub mod net {
   |         ^^^
error: could not compile `actix-server` (lib) due to 4 previous errors
warning: build failed, waiting for other jobs to finish...
[ERROR] Dependency installation failed!
'''.splitlines()
MCAPTCHA = r'''$ docker run --rm rust:1 sh -c cargo build && cargo run
error[E0277]: the trait bound `!: FromRedisValue` is not satisfied
   --> /usr/local/cargo/registry/src/index.crates.io-1949cf8c6b5b557f/redis-0.23.3/src/script.rs:150:37
    |
150 |                     self.load_cmd().query(con)?;
    |                                     ^^^^^ the trait `FromRedisValue` is not implemented for `!`
    |
    = help: the following other types implement trait `FromRedisValue`:
              ()
    = note: this error might have been caused by changes to Rust's type-inference algorithm (see issue #148922 <https://github.com/rust-lang/rust/issues/148922> for more information)
    = help: you might have intended to use the type `()` here instead
error: could not compile `redis` (lib) due to 3 previous errors
'''.splitlines()
RUN = 'docker run --rm --name rr_m_8308 -p 8308:7000 -v "C:/w:/app" -w /app rust:1 sh -c "mkdir -p assets; cargo run"'


def _svc(cmd=RUN, framework="rust_docker"):
    return {"framework": framework, "install_command": None, "run_command": cmd, "port": 8308, "working_dir": "."}


def test_never_type_change_uses_the_previous_compiler_once(tmp_path):
    run = {}
    out, _ = rb.plan_retry(run, MCAPTCHA, _svc(), tmp_path)
    assert out["run_command"] == RUN.replace("rust:1 ", "rust:1.99 ")
    assert rb.plan_retry(run, MCAPTCHA, _svc(), tmp_path) is None


def test_toolchain_file_does_not_bring_the_new_compiler_back(tmp_path):
    (tmp_path / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "stable"\n', encoding="utf-8")
    assert "docker run -e RUSTUP_TOOLCHAIN=1.99 --rm" in rb.plan_retry({}, MCAPTCHA, _svc(), tmp_path)[0]["run_command"]


def test_only_the_broken_registry_crate_is_updated(tmp_path):
    assert rb.gated_crate(GLOSSARY) == "actix-server@2.7.0"
    out, _ = rb.plan_retry({}, GLOSSARY, _svc(), tmp_path)
    assert out["run_command"].endswith('"mkdir -p assets; (cargo update -p actix-server@2.7.0 --recursive || true) && cargo run"')


def test_a_second_update_survives_the_already_changed_lock_file(tmp_path):
    """Fix #572: ilk komut kilidi 2.8.0 yapti; `actix-server@2.7.0` artik eslesmez ama zinciri kesmemeli."""
    run = {}
    first, _ = rb.plan_retry(run, GLOSSARY, _svc(), tmp_path)
    second, _ = rb.plan_retry(run, [x.replace("actix-server-2.7.0", "actix-server-2.8.0") for x in GLOSSARY], first, tmp_path)
    assert second["run_command"].endswith("(cargo update -p actix-server@2.7.0 --recursive || true) && "
                                          '(cargo update -p actix-server@2.8.0 --recursive || true) && cargo run"')


def test_errors_of_the_repos_own_code_or_of_an_earlier_attempt_are_left_alone(tmp_path):
    own = [x.replace("\\.cargo\\registry\\src\\index.crates.io-1949cf8c6b5b557f\\actix-server-2.7.0", "\\repo") for x in GLOSSARY]
    assert rb.gated_crate(own) is None
    assert rb.plan_retry({}, [*GLOSSARY, "$ docker run x", "error: linking with `cc` failed"], _svc(), tmp_path) is None
    assert rb.plan_retry({}, ["error[E0277]: the trait bound `!: Foo` is not satisfied"], _svc(), tmp_path) is None
    assert rb.plan_retry({}, GLOSSARY, _svc(framework="go_docker"), tmp_path) is None


def _cargo_repo(repo, lock):
    (repo / "Cargo.toml").write_text('[package]\nname="glossary"\nversion="0.1.0"\n[dependencies]\nactix-web="4"\n', encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "main.rs").write_text("fn main(){}", encoding="utf-8")
    (repo / "Cargo.lock").write_text(lock, encoding="utf-8")


@pytest.mark.parametrize("lock,expected", [
    ('[[package]]\nname = "pq-sys"\nversion = "0.4.6"\n', True),
    ('[[package]]\nname = "pq-sys"\nversion = "0.7.0"\n[[package]]\nname = "pq-src"\nversion = "0.3.0"\n', False),
])
def test_system_libpq_goes_to_the_container(tmp_path, monkeypatch, lock, expected):
    _cargo_repo(tmp_path, lock)
    monkeypatch.delenv("PQ_LIB_DIR", raising=False)
    monkeypatch.setattr(polyglot.os, "name", "nt")
    monkeypatch.setattr(polyglot.shutil, "which", lambda t: "docker" if t == "docker" else None)
    try:
        assert polyglot._needs_linux(tmp_path, {"framework": "rust"}) is expected
    finally:
        monkeypatch.undo()


def test_failed_local_install_continues_in_the_container(tmp_path, monkeypatch):
    _cargo_repo(tmp_path, "")
    started = []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            started.append(" ".join(cmd))
            return SimpleNamespace(poll=lambda: None, returncode=None)

        def free_port(self, *a):
            return []

        def stop(self, *a):
            return False

        def discover_listening_ports(self, key):
            return []

        async def check_health(self, port, timeout_seconds=5.0, run_id=None):
            return True

    def install(d, command, log, run_id=""):
        for ln in GLOSSARY[1:]:
            log(ln)
        return False

    monkeypatch.setattr(rb.shutil, "which", lambda t: t if t in ("docker", "cargo") else None)
    monkeypatch.setattr(routes, "process_runner", Runner())
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", install)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"g": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    asyncio.run(routes._execute_pipeline("g", RunRequest(port=8301)))
    assert len(started) == 1 and "(cargo update -p actix-server@2.7.0 --recursive || true) && cargo run" in started[0], runs["g"]["logs"]
    assert runs["g"]["is_healthy"] is True


DOOMED = ["--> Step 4: Launching application (Port: 8301)...", *MCAPTCHA, "warning: build failed, waiting for other jobs to finish..."]
# rust-ui/ui 4c206d0, satir 1596-1597
NO_MEMORY = ["$ docker run --rm rust:1", "693.51s  INFO  error: failed to build archive at `/app/target/x86_64-unknown-linux-gnu/server-dev/"
             "build/reqwest/b41330ffe4ac418d/out/libreqwest-b41330ffe4ac418d.rlib`: Cannot allocate memory (os error 12)",
             "693.69s  WARN error: could not compile `reqwest` (lib) due to 1 previous error"]


def test_out_of_memory_continues_with_one_job_once(tmp_path):
    """Fix #578"""
    run, cmd = {}, RUN.replace("--rm ", "--rm -e CARGO_BUILD_JOBS=2 ")
    out, _ = rb.plan_retry(run, NO_MEMORY, _svc(cmd), tmp_path)
    assert out["run_command"] == cmd.replace("JOBS=2", "JOBS=1")
    assert rb.plan_retry(run, NO_MEMORY, _svc(cmd), tmp_path) is None
    assert "docker run -e CARGO_BUILD_JOBS=1 --rm" in rb.plan_retry({}, NO_MEMORY, _svc(), tmp_path)[0]["run_command"]


def test_a_build_that_cannot_succeed_is_not_waited_for():
    """Fix #578: imza yazildi ama cargo cikmadi; bekleme kesilir, ayni care ikinci kez aranmaz."""
    assert early_verdict.watcher({"logs": DOOMED})() is True
    assert early_verdict.watcher({"logs": DOOMED, rb.RETRY_KEY: [rb.PREVIOUS_RUST]})() is False
    assert early_verdict.watcher({"logs": DOOMED[:-3]})() is False


def test_the_unfinished_build_is_stopped_and_retried(tmp_path, monkeypatch):
    started, stopped = [], []

    class Runner:
        def start(self, key, cmd, cwd, log_cb=None, extra_env=None):
            started.append(" ".join(cmd))
            if len(started) == 1:
                for ln in DOOMED[2:]:
                    log_cb(ln)
            return SimpleNamespace(poll=lambda: None, returncode=None)

        def free_port(self, *a):
            return []

        def stop(self, *a):
            stopped.append(len(started))

        def discover_listening_ports(self, key):
            return []

        async def check_health(self, port, timeout_seconds=5.0, run_id=None):
            if len(started) == 1:
                await asyncio.sleep(timeout_seconds)  # port hic acilmaz; bekleme kesilmezse test zaman asimina ugrar
            return len(started) == 2

    monkeypatch.setattr(routes, "process_runner", Runner())
    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda req, rid: tmp_path)
    monkeypatch.setattr(routes.env_manager, "ensure_docker_daemon", lambda *a: True)
    monkeypatch.setattr(routes.sidecars, "infra_services", lambda d: [])
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", lambda **k: None)
    runs = {"g": {"status": StatusEnum.CLONING, "logs": []}}
    monkeypatch.setattr(routes, "active_runs", runs)
    monkeypatch.setattr(routes, "broadcast_log", lambda rid, m: runs[rid]["logs"].append(m))
    req = RunRequest(port=8308, services=[ServiceConfig(id="backend", role="backend", name="s", framework="rust_docker",
                                                        working_dir=".", run_command=RUN, port=8308)])
    _cargo_repo(tmp_path, "")
    asyncio.run(asyncio.wait_for(routes._execute_pipeline("g", req), 40))
    assert len(started) == 2 and "rust:1.99" in started[1] and stopped == [1], runs["g"]["logs"]
    assert runs["g"]["is_healthy"] is True
