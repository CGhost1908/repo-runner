"""Fix #917: Go arka ucunun kendi `cmd/migrate` ve `cmd/seed` paketleri API'den once, deponun kendi cagrisindaki argumanlarla.

Kanit (opennavo/OpenNavo): `apps/server/cmd/migrate/main.go` (goose, `up`) ve `cmd/seed/main.go`; cagrilar
`tooling/scripts/tasks/server.mjs:178,181`; DB/Redis adresleri `apps/server/.env.example:11,13` yerel degerleri. Testler ag
kullanmaz, tmp_path icinde calisir.
"""
from pathlib import Path

from backend.services import go_schema_step

SERVER_MJS = """case 'migrate':
  run('go', ['run', './cmd/migrate', 'up'], 'apps/server', developmentEnvironment());
  return;
case 'seed':
  run('go', ['run', './cmd/seed'], 'apps/server', developmentEnvironment());
  return;
case 'seed-e2e':
  run('go', ['run', './cmd/seed-e2e'], 'apps/server', developmentEnvironment());
  return;
"""
ENV = ("DATABASE_URL=postgres://u:p@localhost:55432/db?sslmode=disable\nREDIS_URL=redis://localhost:56379/0\n")
MAIN = "package main\n\nfunc main() {}\n"


def _repo(root: Path, migrate=True, seed=True, mjs=SERVER_MJS) -> Path:
    srv = root / "apps" / "server"
    (srv / "cmd" / "api").mkdir(parents=True)
    (srv / "go.mod").write_text("module example.test/server\n\ngo 1.22\n")
    (srv / ".env.example").write_text(ENV)
    (srv / "cmd" / "api" / "main.go").write_text(MAIN)
    if migrate:
        (srv / "cmd" / "migrate").mkdir()
        (srv / "cmd" / "migrate" / "main.go").write_text(MAIN)
    if seed:
        (srv / "cmd" / "seed").mkdir()
        (srv / "cmd" / "seed" / "main.go").write_text(MAIN)
    if mjs:
        (root / "tooling" / "scripts" / "tasks").mkdir(parents=True)
        (root / "tooling" / "scripts" / "tasks" / "server.mjs").write_text(mjs)
    return srv


def test_opennavo_pattern_orders_migrate_then_seed(tmp_path):
    srv = _repo(tmp_path)
    steps = go_schema_step.plan("go run ./cmd/api", tmp_path, srv)
    assert [s.command for s in steps] == ["go run ./cmd/migrate up", "go run ./cmd/seed"]


def test_call_in_makefile_is_read_too(tmp_path):
    srv = _repo(tmp_path, mjs="")
    (tmp_path / "Makefile").write_text("migrate:\n\tcd apps/server && go run ./cmd/migrate up\nseed:\n\tcd apps/server && go run ./cmd/seed\n")
    assert [s.command for s in go_schema_step.plan("go run ./cmd/api", tmp_path, srv)] == [
        "go run ./cmd/migrate up", "go run ./cmd/seed"]


def test_no_documented_call_means_no_step(tmp_path):
    srv = _repo(tmp_path, mjs="")
    assert go_schema_step.plan("go run ./cmd/api", tmp_path, srv) == []


def test_conflicting_calls_are_not_guessed(tmp_path):
    srv = _repo(tmp_path)
    (tmp_path / "Makefile").write_text("m:\n\tgo run ./cmd/migrate down\n")
    assert go_schema_step.plan("go run ./cmd/api", tmp_path, srv) == []


def test_no_migrate_package_means_no_step(tmp_path):
    srv = _repo(tmp_path, migrate=False)
    assert go_schema_step.plan("go run ./cmd/api", tmp_path, srv) == []


def test_seed_missing_keeps_migrate_only(tmp_path):
    srv = _repo(tmp_path, seed=False)
    assert [s.command for s in go_schema_step.plan("go run ./cmd/api", tmp_path, srv)] == ["go run ./cmd/migrate up"]


def test_other_run_commands_untouched(tmp_path):
    srv = _repo(tmp_path)
    for cmd in ("docker run x", "npm run dev", "go build ./...", None):
        assert go_schema_step.plan(cmd, tmp_path, srv) == []


def test_pinned_env_maps_to_pod_ports(tmp_path):
    srv = _repo(tmp_path)
    pinned = go_schema_step.pinned_env(go_schema_step.local_env(srv), {5432: 40001, 6379: 40002})
    assert pinned == {"DATABASE_URL": "postgres://u:p@127.0.0.1:40001/db?sslmode=disable", "REDIS_URL": "redis://127.0.0.1:40002/0"}


def test_external_database_is_never_migrated():
    env = {"DATABASE_URL": "postgres://u:p@db.example.com:5432/x", "REDIS_URL": "redis://localhost:6379/0"}
    assert go_schema_step.pinned_env(env, {5432: 40001, 6379: 40002}) is None


def test_unpublished_or_missing_database_skips():
    assert go_schema_step.pinned_env({"DATABASE_URL": "postgres://u:p@localhost/x"}, {}) is None
    assert go_schema_step.pinned_env({"REDIS_URL": "redis://localhost/0"}, {6379: 1}) is None
