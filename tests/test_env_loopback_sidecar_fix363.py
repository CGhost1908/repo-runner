"""Fix #363: compose'suz depoda `.env`/sablon yerel loopback Postgres/Redis bildiriyorsa atilabilir yan servis (Nerimity/nerimity-server)."""
from pathlib import Path

from backend.services import env_loopback_sidecar as el
from backend.services import sidecars

NERIMITY = '''DEV_MODE=true
DATABASE_URL="postgresql://postgres:123@localhost/postgres"
DATABASE_DIRECT_URL="postgresql://postgres:123@localhost/postgres"
REDIS_HOST="localhost"
REDIS_PORT=6379
REDIS_PASS=""
'''


def _repo(tmp_path: Path, text: str, name: str = "template.env") -> Path:
    (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def _by_name(entries):
    return {e["name"]: e for e in entries}


def test_template_env_gives_postgres_and_redis(tmp_path):
    got = _by_name(sidecars.infra_services(_repo(tmp_path, NERIMITY)))
    assert set(got) == {"postgres", "redis"}
    pg = got["postgres"]
    assert pg["image"].startswith("postgres:")
    assert "POSTGRES_USER=postgres" in pg["env"] and "POSTGRES_PASSWORD=123" in pg["env"] and "POSTGRES_DB=postgres" in pg["env"]
    assert pg["port_pairs"] == [(5432, 5432)]
    assert got["redis"]["port_pairs"] == [(6379, 6379)] and got["redis"]["command"] == []


def test_dotenv_wins_over_template_and_custom_port_keeps_container_port(tmp_path):
    _repo(tmp_path, NERIMITY)
    _repo(tmp_path, 'DATABASE_URL=postgres://app:s3cret@127.0.0.1:5433/mydb\nREDIS_URL=redis://:pw1@localhost:6380/0\n', ".env")
    got = _by_name(el.services(tmp_path, []))
    assert "POSTGRES_USER=app" in got["postgres"]["env"] and "POSTGRES_DB=mydb" in got["postgres"]["env"]
    assert got["postgres"]["port_pairs"] == [(5433, 5432)]
    assert got["redis"]["port_pairs"] == [(6380, 6379)] and got["redis"]["command"] == ["redis-server", "--requirepass", "pw1"]


def test_no_password_uses_local_trust(tmp_path):
    got = _by_name(el.services(_repo(tmp_path, "DATABASE_URL=postgresql://postgres@localhost/x\n", ".env"), []))
    assert got["postgres"]["env"][-1] == "POSTGRES_HOST_AUTH_METHOD=trust"
    assert not any(e.startswith("POSTGRES_PASSWORD") for e in got["postgres"]["env"])


def test_remote_hosts_are_never_touched(tmp_path):
    assert el.services(_repo(tmp_path, "DATABASE_URL=postgresql://u:p@db.example.com:5432/x\nREDIS_HOST=cache.internal\n", ".env"), []) == []
    # one remote postgres declaration blocks the whole kind, even when DATABASE_URL itself is local
    mixed = "DATABASE_URL=postgresql://u:p@localhost/x\nDIRECT_URL=postgresql://u:p@db.supabase.co/x\nREDIS_URL=rediss://localhost:6379\n"
    assert el.services(_repo(tmp_path, mixed, ".env"), []) == []
    assert el.services(_repo(tmp_path, "REDIS_URL=redis://cache.example.com:6379\n", ".env"), []) == []


def test_compose_repo_is_unchanged(tmp_path):
    _repo(tmp_path, NERIMITY)
    (tmp_path / "docker-compose.yml").write_text("services:\n  web:\n    image: node:20\n", encoding="utf-8")
    assert el.services(tmp_path, []) == []
    assert not any(e.get("env_loopback") for e in sidecars.infra_services(tmp_path))


def test_existing_same_kind_sidecar_is_not_duplicated(tmp_path):
    _repo(tmp_path, NERIMITY)
    assert el.services(tmp_path, [{"image": "postgres:15"}, {"image": "redis:7"}]) == []
    assert list(_by_name(el.services(tmp_path, [{"image": "redis:7"}]))) == ["postgres"]


def test_unsafe_values_are_not_invented(tmp_path):
    got = _by_name(el.services(_repo(tmp_path, "DATABASE_URL=postgresql://us er:p$w'd@localhost/d b\n", ".env"), []))
    assert got == {} or "POSTGRES_HOST_AUTH_METHOD=trust" in got["postgres"]["env"]
    for kv in got.get("postgres", {}).get("env", []):
        assert "$" not in kv and "'" not in kv


def test_no_env_files_no_sidecar(tmp_path):
    assert sidecars.infra_services(tmp_path) == []


def test_implicit_default_port_follows_moved_sidecar():
    env = {"DATABASE_URL": "postgresql://postgres:123@localhost/postgres", "REDIS_URL": "redis://localhost",
           "REMOTE": "postgresql://u:p@db.example.com/x", "OTHER": "mysql://localhost/x", "PORTED": "redis://localhost:6379"}
    got = sidecars.implicit_port_env(env, {5432: 5439, 6379: 6390})
    assert got == {"DATABASE_URL": "postgresql://postgres:123@localhost:5439/postgres", "REDIS_URL": "redis://localhost:6390"}
    assert sidecars.implicit_port_env(env, {}) == {}
    assert sidecars.implicit_port_env(env, {3306: 3310}) == {}


def test_password_not_logged(tmp_path, monkeypatch):
    logs: list[str] = []

    class R:
        returncode, stdout, stderr = 0, "", ""
    monkeypatch.setattr(sidecars, "_docker", lambda *a, **k: R())
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a, **k: True)
    monkeypatch.setattr(sidecars, "_assign_host_ports", lambda wanted, force_new, log: {h: h for h, _ in wanted})
    svcs = el.services(_repo(tmp_path, NERIMITY.replace("123", "hunter22")), [])
    sidecars.start_pod(tmp_path, svcs, [], logs.append)
    assert logs and not any("hunter22" in line for line in logs)
    assert sidecars.has_env_loopback_pod([sidecars.pod_name(tmp_path)])
    sidecars.forget_pod(sidecars.pod_name(tmp_path))
    assert not sidecars.has_env_loopback_pod([sidecars.pod_name(tmp_path)])


def test_ambiguous_nested_compose_files_still_count_as_compose(tmp_path):
    _repo(tmp_path, NERIMITY)
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / "compose.dev.yml").write_text("services:\n  web:\n    image: nginx\n", encoding="utf-8")
    assert el.services(tmp_path, []) == []
