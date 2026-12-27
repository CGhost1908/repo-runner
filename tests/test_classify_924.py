"""Fix #924: siniflandirici imzalari (agsiz).

(a) `exec: gunicorn: not found` + `Exit code: 127` (ChurtLabs/FlintTrade 899a52e, results.jsonl:2282) start_unknown'a dusuyordu.
    Etiket module_not_found secildi, missing_toolchain DEGIL: gunicorn bir Python paket bagimliligidir (imajda kurulu degil),
    ana makine arac zinciri degildir. missing_toolchain ust sinifi "ortam"dir; oraya tasimak arac_siniri kumesini kucultup
    orani gevsetirirdi. module_not_found arac_siniri kalir (olcut ayni).
(b) `Error: OPENAI_BASE_URL not set` (paoloviviani/Cerea 899a52e, results.jsonl:2283) server_error_5xx'te kaliyordu. Deponun
    .env.example'inda degeri yoksa insan girdisidir (missing_env_or_secret); degeri varsa yerelde uretilir, 5xx kalir.
    .env.example bilinmiyorsa (None) sinif degismez, yalniz suggest_unset_env onerir.
"""
from tools.trials.classify import classify_log, superclass, suggest_unset_env, read_env_example

FLINT = [
    "[start.sh] Starting FlintTrade on port 5100 ...",
    "./start.sh: line 62: exec: gunicorn: not found",
    "[ERROR] Application process exited unexpectedly (Exit code: 127).",
]
STATUS = ("[ERROR] Sunucu :8308 portunda ayakta ama isteklere HTTP 500 donuyor (360 sn boyunca): uygulama hatasi. / "
          "The server is up on :8308 but answers HTTP 500: application error.")


def five_xx(var: str, how: str = "Error: {v} not set") -> list[str]:
    return ["500 GET /", how.format(v=var), "    at buildModels (src/lib/server/models.ts:428:9)", "500 GET /", STATUS]


def test_flinttrade_exec_not_found_127_is_module_not_found():
    assert classify_log(FLINT, "start") == "module_not_found"
    assert superclass("module_not_found") == "arac_siniri"


def test_not_found_without_127_stays_start_unknown():
    assert classify_log(FLINT[:2], "start") == "start_unknown"


def test_cerea_unset_env_without_value_is_missing_env():
    log = five_xx("OPENAI_BASE_URL")
    assert classify_log(log, "start", env_example="# only comments\nPORT=3000\n") == "missing_env_or_secret"
    assert classify_log(log, "start", env_example="OPENAI_BASE_URL=\n") == "missing_env_or_secret"
    assert classify_log(log, "start", env_example="") == "missing_env_or_secret"  # dosya yok: degisken hic verilmemis
    assert classify_log(five_xx("SOME_KEY", "{v} is not set"), "start", env_example="") == "missing_env_or_secret"
    assert classify_log(five_xx("SOME_KEY", "missing required env {v}"), "start", env_example="") == "missing_env_or_secret"


def test_env_with_value_in_example_stays_5xx():
    log = five_xx("OPENAI_BASE_URL")
    assert classify_log(log, "start", env_example="OPENAI_BASE_URL=http://localhost:11434/v1\n") == "server_error_5xx"
    assert classify_log(log, "start", env_example='export OPENAI_BASE_URL="https://x.test"  # yerel\n') == "server_error_5xx"
    assert classify_log(log, "start", env_example="# OPENAI_BASE_URL=http://x\n") == "missing_env_or_secret"  # yorum satiri deger degil


def test_env_example_unknown_changes_nothing_only_suggests():
    log = five_xx("OPENAI_BASE_URL")
    assert classify_log(log, "start") == "server_error_5xx"
    assert suggest_unset_env(log, "start") == "missing_env_or_secret"
    assert suggest_unset_env(log, "start", "OPENAI_BASE_URL=x") is None
    assert read_env_example("Z:/yok/boyle/klon") is None


def test_unsigned_4294967295_stays_start_unknown():
    log = ["[start] booting", "Application exited with code 4294967295"]
    assert classify_log(log, "start") == "start_unknown"
    assert classify_log(log, "start", env_example="") == "start_unknown"


def test_success_like_logs_untouched():
    assert classify_log(["Error: OPENAI_BASE_URL not set"], "start") == "start_unknown"
