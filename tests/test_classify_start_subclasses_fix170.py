"""Fix #170: "start" asamasindaki tanimsiz hatalar (eski start_other) deterministik alt siniflara ayrilir.

Ornek satirlar docs/trial-runs/results.jsonl'deki gercek log_tail satirlaridir (repo adi yorumda). Ag kullanilmaz.
"""
import pytest

from tools.trials.classify import classify_log, superclass

# (beklenen sinif, log_tail satirlari)
POSITIVE = [
    ("wrong_entrypoint", ["Error: Detected factory 'create_app' in module 'app', but could not call it without arguments."]),  # maile456/gpt-team-manager
    ("wrong_entrypoint", ["package github.com/crazy-max/echo-ipfilter/v2 is not a main package"]),
    ("wrong_entrypoint", ["error: a bin target must be available for `cargo run`"]),  # actix/actix-extras
    ("wrong_entrypoint", ["No start script defined",
                          "[ERROR] Başlatma komutu 0 koduyla bitti ve port açılmadı: sunucu başlatılmadı."]),  # una-ui/una-ui
    ("port_never_opened", ["[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8315",
                           "[ERROR] 300 sn ek beklemeye rağmen :8315 portu yanıt vermedi. / No response on :8315 after 300 more seconds."]),
    ("hugo_template_error", ['ERROR html/template:404.html:27:14: no such template "_internal/google_analytics_async.html"']),  # coredns/coredns.io
    ("hugo_template_error", ['ERROR error building site: render: "/app/themes/hugo-theme-relearn/layouts/alias.html:3:15": execute of template failed']),
    ("missing_env_or_secret", ['Error: MissingEnvironmentVariable { name: "VEYRA_BIND_HOST" }']),  # iamngoni/veyra
    ("missing_env_or_secret", ["[netpulse] Configuración inválida (revisa server/.env):", "  - AUTH_PASS: Required"]),  # gnacho/netpulse
    ("missing_env_or_secret", ["utils.exceptions.SettingsError: ENCRYPT_KEY must be exactly 32 characters long"]),
    ("missing_env_or_secret", ["Error: --db-dsn is required"]),  # nmdra/semantic-search
    ("db_unreachable", ["Failed to connect to database: pool timed out while waiting for an open connection"]),  # ardinbig/storm-api
    ("db_unreachable", ["failed to initialize database, got error Error 1045 (28000): Access denied for user 'root'@'127.0.0.1'"]),
    ("db_unreachable", ["2026/12/18 04:28:18 Invalid DB Port", "exit status 1"]),  # mukulmantosh/go-ecommerce-app
    ("java_version_mismatch", ["[ERROR] Detected JDK /opt/java/openjdk is version 21.0.13-1 which is not in the allowed range [25,)."]),  # entur/anshar
    ("php_version_mismatch", ["- Root composer.json requires php ^8.5 but your php version (8.4.29) does not satisfy that requirement."]),
    ("ruby_version_mismatch", ["Because every version of jsonrpc-rails depends on Ruby >= 4.0", "  Ruby >= 4.0 is required."]),
    ("needs_docker_socket", ["[ERROR] Could not find a valid Docker environment. Please check configuration."]),
    ("env_network", ["[ERROR] Could not transfer artifact eu.openanalytics:containerproxy:pom:1.2.6 from/to oa-nexus-releases"]),
    ("missing_toolchain", ["git was not found in your PATH, skipping source download"]),  # liberusoftware/...
    ("missing_toolchain", ["  syscall: 'spawn pnpm',", "  code: 'ENOENT',"]),  # openwaka/openwaka
    ("missing_config_file", ["plotwist-api:dev: node: .env: not found"]),
    ("asset_not_built", ['Error: Failed to resolve entry for package "svelte-meta-tags". No known conditions for "." specifier']),
    ("build_failed", ["@gratis-gis/portal-api:dev:  Error  Found 2343 compilation error(s)."]),
    ("posix_only", ["  ✗ running under MINGW64_NT-10.0-26300 (Git Bash / MSYS) — this stack needs WSL2"]),  # next-moe/nextmoe-infra
]


@pytest.mark.parametrize("expected,lines", POSITIVE)
def test_start_subclass_positive(expected, lines):
    assert classify_log(lines, "start") == expected


@pytest.mark.parametrize("lines", [
    ["Uygulama basladi", "listening on port 3000 ok"],
    ["Usage of apidiag:", "exit status 2"],  # ehabterra/apispec: imza yok
    ["RuntimeError: Hugging Face Space modeli hazirlanamadi"],
    ["the value must be a number"],  # buyuk harfli degisken adi yok: ortam degiskeni sayilmaz
    ["a bin target is present"],
])
def test_start_unknown_fallback(lines):
    assert classify_log(lines, "start") == "start_unknown"


def test_subclasses_only_in_start_stage():
    """Alt kurallar yalniz start asamasinda calisir; kurulum asamasinda genel sinif korunur."""
    assert classify_log(["No start script defined"], "install") == "install_other"
    assert classify_log(["ERROR error building site: render: x"], "health") == "no_health_response"


def test_specific_rule_wins_on_conflict():
    """Ayni gunlukte traceback ve EADDRINUSE varsa port_in_use (ana kural) alt kurallardan once kazanir."""
    lines = ["Traceback (most recent call last):", "Error: listen EADDRINUSE: address already in use :::3000",
             "AUTH_PASS: Required"]
    assert classify_log(lines, "start") == "port_in_use"
    # alt kurallar arasinda ozel olan (surum uyusmazligi) genel port beklemesinden once gelir
    assert classify_log(["Ruby >= 4.0 is required.", "portu yanıt vermedi"], "start") == "ruby_version_mismatch"


@pytest.mark.parametrize("expected,lines,stage", [
    ("db_unreachable", ["Error: connect ECONNREFUSED 127.0.0.1:5432"], "start"),
    ("missing_toolchain", ["'mvn' is not recognized as an internal or external command"], "start"),
    ("build_failed", ["src/a.ts: error TS2304: Cannot find name"], "start"),
    ("pip_build_failed", ["error: subprocess-exited-with-error"], "install"),
    ("module_not_found", ["ModuleNotFoundError: No module named 'flask'"], "start"),
    ("server_error_5xx", ["ayakta ama isteklere HTTP 500"], "health"),
    ("missing_env_or_secret", ["KeyError: 'DATABASE_URL'"], "start"),
])
def test_existing_classes_unchanged(expected, lines, stage):
    assert classify_log(lines, stage) == expected


def test_never_returns_start_other():
    assert classify_log(["rastgele cikti"], "start") == "start_unknown"


def test_superclass_grouping():
    assert superclass("missing_env_or_secret") == "insan_girdisi"  # missing_env_var ayri sinif acilmadi
    assert superclass("db_unreachable") == "insan_girdisi"
    assert superclass("posix_only") == "ortam"
    for c in ("wrong_entrypoint", "hugo_template_error", "port_never_opened", "asset_not_built", "start_unknown"):
        assert superclass(c) == "arac_siniri"
