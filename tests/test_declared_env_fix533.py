"""Fix #533/#534: base64 olmayan ornek anahtar ve compose'un degersiz biraktigi zorunlu adlar (aredl-backend-v2 551180a)."""
import base64

import pytest

from backend.services import named_env_retry as mer

B64 = ["     Running `target/debug/aredl-backend`", "    at src/main.rs:91",
       'Error: Init("Failed to start JWT encoding key: Base64 error: Invalid symbol 45, offset 8.")',
       "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
MISSING = ['Error: Init("Missing required config secret: DISCORD_BOT_TOKEN")', B64[-1]]
SAMPLE = ('AUTH_CALLBACK_ALLOWED_DOMAINS="aredl.net"\nJWT_SECRET="insecure-do-not-use-in-production"\n'
          'MATVIEWS_REFRESH_SCHEDULE=@hourly\nPOSTGRES_PASSWORD="asdf"\nEDEL_SHEET_ID=""\n')
COMPOSE = """services:
  db:
    image: postgres:19
    environment:
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
  api:
    build: .
    environment:
      PORT: ${API_PORT}
      JWT_SECRET: ${JWT_SECRET}
      DISCORD_BOT_TOKEN: ${DISCORD_BOT_TOKEN}
      MATVIEWS_REFRESH_SCHEDULE: ${MATVIEWS_REFRESH_SCHEDULE}
      DATA_CLEANER_SCHEDULE: ${DATA_CLEANER_SCHEDULE}
      EDEL_SHEET_ID: ${EDEL_SHEET_ID}
"""
WORKFLOW = """jobs:
  deploy:
    with:
      data_cleaner_schedule: ${{ vars.DATA_CLEANER_SCHEDULE || '@hourly' }}
    secrets:
      DISCORD_BOT_TOKEN: ${{ secrets.DISCORD_BOT_TOKEN }}
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / ".env.example").write_text(SAMPLE, encoding="utf-8")
    (tmp_path / ".env").write_text(SAMPLE, encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    (tmp_path / ".github/workflows").mkdir(parents=True)
    (tmp_path / ".github/workflows/cicd.yml").write_text(WORKFLOW, encoding="utf-8")
    return tmp_path


def test_the_sample_value_is_given_as_base64_once(repo):
    run = {}
    env, _ = mer.plan(run, B64, repo, repo, True)
    assert env == {"JWT_SECRET": base64.b64encode(b"insecure-do-not-use-in-production").decode()}
    run[mer.ENV_KEY] = env
    assert mer.plan(run, B64, repo, repo, True) is None


def test_names_compose_leaves_unset_are_given_together(repo):
    env, source = mer.plan({}, MISSING, repo, repo, True)
    assert env == {"DISCORD_BOT_TOKEN": "", "DATA_CLEANER_SCHEDULE": "@hourly", "EDEL_SHEET_ID": ""}
    assert source.startswith("compose")


def test_a_name_compose_does_not_mention_stays_missing(repo):
    assert mer.plan({}, [MISSING[0].replace("DISCORD_BOT_TOKEN", "STRIPE_SECRET_KEY")], repo, repo, True) is None


@pytest.mark.parametrize("line", ["Base64 error: Invalid symbol 45, offset 3.", "Invalid symbol 45, offset 8.",
                                  "Base64 error: Invalid symbol 46, offset 8."])
def test_an_error_that_matches_no_sample_changes_nothing(repo, line):
    assert mer.plan({}, [line], repo, repo, True) is None
