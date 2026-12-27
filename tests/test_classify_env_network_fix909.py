"""Fix #909: Maven ag/TLS aktarim hatasi BUILD FAILURE'a golgelenip build_failed olmasin (openanalytics/shinyproxy 715b5ee). Agsiz."""
from tools.trials.classify import classify_log, superclass

TRANSFER = ("[ERROR] Caused by: The following artifacts could not be resolved: x:y:pom:1.0 (absent): "
            "Could not transfer artifact x:y:pom:1.0 from/to some-repo (https://repo.example/releases): "
            "Remote host terminated the handshake")


def test_maven_build_failure_with_transfer_error_is_env_network():
    lines = ["[INFO] Scanning for projects...", "[ERROR] BUILD FAILURE", TRANSFER]
    for stage in ("install", "start", None):
        assert classify_log(lines, stage) == "env_network"
    assert superclass("env_network") == "ortam"


def test_handshake_alone_is_env_network():
    assert classify_log(["javax.net.ssl.SSLHandshakeException: Remote host terminated the handshake"], "start") == "env_network"


def test_real_compile_error_stays_build_failed():
    lines = ["[ERROR] COMPILATION ERROR :", "[ERROR] Foo.java:[3,5] cannot find symbol", "[ERROR] BUILD FAILURE"]
    assert classify_log(lines, "install") == "build_failed"
    assert classify_log(lines, "start") == "build_failed"
