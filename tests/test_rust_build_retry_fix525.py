"""Fix #525/#526/#527: bagimlilik kaynakli Rust derleme hatalari (gunlukler: mCaptcha 4dde2e7, glossary-rs 6c868ad)."""
import asyncio
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest, StatusEnum
from backend.services import polyglot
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
