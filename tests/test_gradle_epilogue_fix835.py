"""Fix #835: Gradle'in sondaki ozeti uygulamanin eksik ayar satirini pencereden itmez (hononeko/miru)."""
from backend.services import named_env_retry as rule

COMPLAINT = '{"message":"  - AUTH_SESSION_SECRET: must be at least 32 characters when AUTH_MODE != none","level":"ERROR"}'
EPILOGUE = ["", "FAILURE: Build failed with an exception.", "", "* What went wrong:", "Execution failed for task ':app:run'.",
            *["> Run with --info option", ""] * 14, "BUILD FAILED in 13s"]


def _repo(tmp_path):
    (tmp_path / ".env.example").write_text("AUTH_MODE=local\nAUTH_SESSION_SECRET=replace-with-at-least-32-character-random-secret\n",
                                           encoding="utf-8")
    return tmp_path


def test_setting_named_before_the_gradle_summary_is_supplied(tmp_path):
    repo = _repo(tmp_path)
    env, _ = rule.plan({}, ["> Task :app:run FAILED", COMPLAINT, *EPILOGUE], repo, repo, True)
    assert len(env["AUTH_SESSION_SECRET"]) >= 32


def test_other_logs_are_unchanged():
    lines = ["a", "", COMPLAINT]
    assert rule.without_epilogue(lines) == lines


def test_a_summary_alone_is_kept():
    assert rule.without_epilogue(EPILOGUE[1:]) == EPILOGUE[1:]
