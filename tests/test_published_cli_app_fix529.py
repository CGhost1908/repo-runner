"""Fix #529: uretilmis dosyasi depoda olmayan Rust araci yerine, araci npm'den kullanan workspace uygulamasi (rari 5e1f387)."""
import json

import pytest

from backend.services import node_pm
from backend.services import rust_build_retry as rb

LOG = r'''error: couldn't read `crates/rari/src/runtime/factory/../../../snapshots/RARI_SNAPSHOT.bin`: No such file or directory (os error 2)
  --> crates/rari/src/runtime/factory/runtime_builder.rs:53:34
   |
53 | static RUNTIME_SNAPSHOT: &[u8] = include_bytes!("../../../snapshots/RARI_SNAPSHOT.bin");
   |                                  ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
error: could not compile `rari` (lib) due to 2 previous errors'''.splitlines()
SVC = {"framework": "rust_docker", "install_command": None, "run_command": "docker run --rm rust:1 sh -c x", "port": 8315,
       "working_dir": "."}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def put(rel, text):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    put("Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n')
    put("crates/rari/Cargo.toml", '[package]\nname = "rari"\nversion = "0.18.4"\n')
    put("crates/rari/src/main.rs", 'Arg::new("host")\n    .short(\'H\')\n    .long("host")\n')
    put("package.json", '{"name": "@rari/monorepo", "private": true, "packageManager": "pnpm@12.29.0"}')
    put("pnpm-lock.yaml", "lockfileVersion: '9.0'\n")
    put("pnpm-workspace.yaml", "packages:\n  - packages/*\n  - web\n")
    put("justfile", "# Start the web development server\ndev: _ensure-node-deps\n    pnpm --filter @rari/web dev\n")
    put("web/package.json", json.dumps({"name": "@rari/web", "scripts": {"build": "rari build", "dev": "rari dev", "start": "rari start"},
                                        "dependencies": {"rari": "catalog:rari"}, "engines": {"node": "^24.21.0 || >=26.0.0"}}))
    monkeypatch.setattr(rb.shutil, "which", lambda t: t)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)
    return tmp_path, put


def test_workspace_app_runs_with_the_published_tool(repo):
    run = {}
    out, _ = rb.plan_retry(run, LOG, SVC, repo[0])
    cmd = out["run_command"]
    assert out["framework"] == "node_docker" and " node:24 sh -c " in cmd and "-e PORT=8315" in cmd and "pnpm install" in cmd
    assert "pnpm --filter @rari/web run build && pnpm --filter @rari/web start --host 0.0.0.0" in cmd
    assert rb.plan_retry(run, LOG, SVC, repo[0]) is None


@pytest.mark.parametrize("rel,text", [
    ("justfile", "dev:\n    cargo run\n"),
    ("web/package.json", '{"name": "@rari/web", "scripts": {"build": "next build", "start": "next start"}, "dependencies": {"next": "1"}}'),
    ("crates/rari/Cargo.toml", '[package]\nname = "other"\n'),
])
def test_without_the_repos_own_instruction_nothing_changes(repo, rel, text):
    repo[1](rel, text)
    assert rb.plan_retry({}, LOG, SVC, repo[0]) is None


def test_other_compile_errors_do_not_switch(repo):
    assert rb.plan_retry({}, LOG[-1:], SVC, repo[0]) is None
