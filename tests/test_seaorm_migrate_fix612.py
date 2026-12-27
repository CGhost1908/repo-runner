"""Fix #612: SeaORM goc kasasi, pod veritabaninda sunucudan once calisir (agsiz)."""
from backend.services import seaorm_migrate, sidecars

RUN = "(apt-get update || echo 'x'); cargo build -p rim_server --bin rim_server && cargo run -p rim_server --bin rim_server"


def _repo(root, server="fn main() {}"):
    (root / "migration" / "src").mkdir(parents=True)
    (root / "rim_server" / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text('[workspace]\nmembers = [\n  "rim_server",\n  "migration",\n]\n', encoding="utf-8")
    (root / "migration" / "Cargo.toml").write_text(
        '[package]\nname = "migration"\n[dependencies.sea-orm-migration]\nversion = "2.0.0-rc"\n', encoding="utf-8")
    (root / "migration" / "src" / "main.rs").write_text("async fn main() { cli::run_cli(migration::Migrator).await; }", encoding="utf-8")
    (root / "rim_server" / "src" / "main.rs").write_text(server, encoding="utf-8")
    (root / "compose.yml").write_text(
        "services:\n  postgres:\n    image: postgres:17\n    environment:\n      POSTGRES_USER: rim\n      POSTGRES_DB: rim\n"
        "  rim:\n    build: .\n    environment:\n      DATABASE_URL: postgres://rim@postgres:5432/rim\n", encoding="utf-8")
    return root


def _cmd(*env):
    return ["docker", "run", "--rm", "-p", "8301:8080", *env, "-w", "/app", "rust:1", "sh", "-c", RUN]


def test_join_pod_runs_the_migration_crate_before_the_server(tmp_path):
    root = _repo(tmp_path)
    out = sidecars.join_pod(_cmd(), root, sidecars.infra_services(root))
    assert out[-1].count("cargo run -p migration -- up") == 1
    assert out[-1].index("-- up") < out[-1].index("cargo run -p rim_server")


def test_remote_database_is_never_migrated(tmp_path):
    root = _repo(tmp_path)
    out = sidecars.join_pod(_cmd("-e", "DATABASE_URL=postgres://u:p@db.example.com/x"), root, sidecars.infra_services(root))
    assert out[-1] == RUN


def test_server_that_migrates_itself_or_repo_without_crate_is_unchanged(tmp_path):
    root = _repo(tmp_path / "a", "async fn main() { Migrator::up(&db, None).await; }")
    assert seaorm_migrate.with_migration(["docker", "run", "-e", "DATABASE_URL=postgres://rim@postgres/rim", "rust:1", "sh", "-c", RUN],
                                         root, {"postgres"})[-1] == RUN
    assert seaorm_migrate.crate(tmp_path) is None
