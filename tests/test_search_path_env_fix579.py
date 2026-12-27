"""Fix #579: kullanici adi = sema adi; adsiz nesneler public yerine o semaya duser (gunluk: aredl-backend-v2 4c206d0)."""
import pytest

from backend.services import named_env_retry as ner

LOG = ['Error: Init("Failed to run database migrations: Failed to run 2026-10-08-050126_merge_aredl_arepl with: '
       'type \\"bounty_type\\" does not exist")', "[ERROR] Application process exited unexpectedly (Exit code: 1)."]


def _repo(root, user="aredl", schema="CREATE SCHEMA IF NOT EXISTS aredl;"):
    (root / "docker-compose.yml").write_text(
        "services:\n  db:\n    image: postgres:19\n    environment:\n      POSTGRES_USER: ${POSTGRES_USER}\n"
        "      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}\n", encoding="utf-8")
    (root / ".env.example").write_text(f'POSTGRES_USER="{user}"\nPOSTGRES_PASSWORD="asdf"\n', encoding="utf-8")
    for name, sql in {"1_schemas": schema, "2_bounty": "CREATE TYPE bounty_type AS ENUM ('Bounty');"}.items():
        (root / "migrations" / name).mkdir(parents=True)
        (root / "migrations" / name / "up.sql").write_text(sql, encoding="utf-8")
    return root


def test_real_error_gets_the_public_search_path_once(tmp_path):
    repo, run = _repo(tmp_path), {}
    env, _ = ner.plan(run, LOG, repo, repo, True)
    assert env == {"PGOPTIONS": "-c search_path=public"}
    run[ner.ENV_KEY] = env
    assert ner.plan(run, LOG, repo, repo, True) is None
    cmd, _ = ner.apply(["docker", "run", "--rm", "rust:1"], {}, env)
    assert cmd == ["docker", "run", "-e", "PGOPTIONS=-c search_path=public", "--rm", "rust:1"]


@pytest.mark.parametrize("change", [{"user": "app"}, {"schema": "CREATE SCHEMA aredl_old;"}])
def test_other_causes_of_a_missing_type_are_left_alone(tmp_path, change):
    repo = _repo(tmp_path, **change)
    assert ner.plan({}, LOG, repo, repo, True) is None
    assert ner.plan({}, [x.replace("bounty_type", "other") for x in LOG], repo, repo, True) is None
