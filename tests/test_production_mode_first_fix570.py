"""Fix #570: yayin kosulu sikayetinde gelistirme kipi, CI'daki ornek degerlerden once denenir (gunluk: whois c73f255)."""
from backend.services import named_env_retry as ner

FATAL = ('{"level":"fatal","ts":"2026-12-24T14:13:54.413Z","caller":"server/main.go:41","msg":"config load failed","error":"%s",'
         '"stacktrace":"main.main\\n\\t/app/cmd/server/main.go:41"}')
EXIT = ["exit status 1", "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
FIRST = [FATAL % "SECRET_KEY environment variable is required", *EXIT]
SECOND = [FATAL % "CONFIG_USER must be changed for production", *EXIT]


def _whois(repo):
    (repo / ".env").write_text("CONFIG_USER=\nCONFIG_PASS=\nSECRET_KEY=\nENVIRONMENT=production\n", encoding="utf-8")
    wf = repo / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text("env:\n  SECRET_KEY: ci-key\n  CONFIG_USER: ci\n  CONFIG_PASS: ci-pass\n", encoding="utf-8")


def test_the_mode_wins_over_ci_values_and_costs_one_round(tmp_path):
    _whois(tmp_path)
    run = {}
    env, _ = ner.plan(run, FIRST, tmp_path, tmp_path, True)
    assert env == {"SECRET_KEY": "ci-key"}
    run[ner.ENV_KEY] = env
    assert ner.plan(run, SECOND, tmp_path, tmp_path, True)[0] == {"ENVIRONMENT": "development"}


def test_if_the_mode_did_not_help_the_sample_value_is_next(tmp_path):
    _whois(tmp_path)
    run = {ner.ENV_KEY: {"ENVIRONMENT": "development"}, ner.RETRY_KEY: [["ENVIRONMENT"]]}
    assert ner.plan(run, SECOND, tmp_path, tmp_path, True)[0] == {"CONFIG_USER": "ci"}
