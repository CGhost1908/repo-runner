"""Fix #822: uygulama degiskenin adini degil sozcuklerini soyluyor (mateaix/mateclaw)."""
from backend.services import named_env_retry as rule

LINE = "Caused by: java.lang.IllegalArgumentException: JWT secret must be configured and non-blank"
SAMPLE = "# generate: openssl rand -base64 48\nJWT_SECRET=\nMAIL_SECRET=\nDB_PASSWORD=change-me\n"


def test_blank_variable_with_the_same_words_is_generated(tmp_path):
    (tmp_path / ".env.example").write_text(SAMPLE, encoding="utf-8")
    values, source = rule.plan({}, [LINE], tmp_path, tmp_path, True)
    assert list(values) == ["JWT_SECRET"] and len(values["JWT_SECRET"]) >= 48 and source == ".env.example"


def test_words_must_match_a_blank_variable(tmp_path):
    (tmp_path / ".env.example").write_text(SAMPLE, encoding="utf-8")
    files = [tmp_path / ".env.example"]
    assert rule.spoken_names(["DB password must be configured"], files) == []  # degeri var
    assert rule.spoken_names(["the secret must be configured"], files) == []
    assert rule.spoken_names(["JWT secret loaded"], files) == []


def test_without_a_generation_instruction_own_secret_gets_a_random_local_value(tmp_path):
    (tmp_path / ".env.example").write_text("JWT_SECRET=\n", encoding="utf-8")
    env, source = rule.plan({}, [LINE], tmp_path, tmp_path, True)
    assert len(env["JWT_SECRET"]) == 64 and "Fix #946" in source
