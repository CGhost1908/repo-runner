"""Fix #184: start_unknown ikinci alt siniflandirma. Pozitif ornekler docs/trial-runs/results.jsonl'deki gercek
log_tail satirlaridir (repo adi yorumda). Ag ve surec kullanilmaz."""
import pytest

from tools.trials.classify import classify_log, superclass

POSITIVE = [
    ("asset_not_built", ["panic: open /path/to/penguin-statistics/widget-frontend/dist/index.html: no such file or directory"]),  # penguin-statistics/widget-backend
    ("companion_service_down", ["/usr/local/bundle/gems/dalli-4.2.0/lib/dalli/ring.rb:48:in `server_for_key': No server available (Dalli::RingError)"]),  # pipes-digital/pipes
    ("companion_service_down", ['panic: 初始化ldap连接异常: LDAP Result Code 200 "Network Error": dial tcp [::1]:389: connect: connection refused']),  # opsre/go-ldap-admin
    ("db_unreachable", ["Caused by: java.net.UnknownHostException: mariadb"]),  # booklore-app/booklore
    ("missing_env_or_secret", ["/app/config/application.rb:50:in 'fetch': key not found: \"APP_HOST\" (KeyError)"]),  # vol1ura/sat_9am_5km
    ("missing_env_or_secret", ["Error: Unable to detect a Project Id in the current environment."]),  # golevelup/nestjs
    ("missing_system_lib", ["Could not open library 'libassimp.so': libassimp.so: cannot open shared object file: No such file or directory."]),  # manyfold3d/manyfold
    ("needs_docker_socket", ["[ERROR] Failed to execute goal ...build-image-no-fork failed: Connection to the Docker daemon at '/var/run/docker.sock' failed"]),  # terrakube-io/terrakube
    ("missing_toolchain", ['[server] error: Executable not found in $PATH: "lsof"']),  # kromatv/kroma
    ("cli_not_server", ["Usage: /tmp/go-build1044037217/b001/exe/apidiag [flags]", "exit status 2"]),  # ehabterra/apispec
]

# Benzer ama sinif olmamasi gereken satirlar: start_unknown'da kalir.
NEGATIVE = [
    ["Usage tip: pass --flag to enable"],                       # satir basinda "Usage: x [flags]" degil
    ["Show usage: apidiag [flags]"],                            # satir ortasinda
    ["java.net.UnknownHostException: example.org"],             # bilinen DB host adi degil
    ["key not found: \"lowercase\" (KeyError)"],                # ortam degiskeni adi degil
    ["panic: open /app/config.yml: no such file or directory"],  # dist degil
    ["dial tcp [::1]:389: connect: timeout"],                    # connection refused degil
]

# Gercek start_unknown ornegi: imza yok
UNKNOWN = [
    "[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8315",
    "RuntimeError: Hugging Face Space 必需模型准备失败，应用停止启动",  # mason369/ai-rvc
    "[ERROR] Application process exited unexpectedly (Exit code: 1).",
]


@pytest.mark.parametrize("expected,lines", POSITIVE)
def test_positive(expected, lines):
    assert classify_log(lines, "start") == expected


@pytest.mark.parametrize("lines", NEGATIVE)
def test_negative_stays_unknown(lines):
    assert classify_log(lines + ["[ERROR] Application process exited unexpectedly (Exit code: 1)."], "start") == "start_unknown"


def test_real_unknown():
    assert classify_log(UNKNOWN, "start") == "start_unknown"


def test_new_patterns_only_in_start_stage():
    assert classify_log(["Executable not found in $PATH: \"lsof\""], "install") == "install_other"


def test_superclass_groups():
    assert superclass("cli_not_server") == "arac_siniri"
    assert superclass("asset_not_built") == "arac_siniri"
    assert superclass("missing_system_lib") == "ortam"
    assert superclass("companion_service_down") == "insan_girdisi"
