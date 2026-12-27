"""Fix #308: a container app that logs a concrete http(s)://0.0.0.0:P address other than the published port gets ONE retry on P."""
from backend.services import loopback_forward
from backend.services.container_web_port_retry import RETRY_KEY, plan_retry, web_ports_from_log
from backend.services.process_runner import ProcessRunner

CMD = ('docker run --rm --name rr_x_8308 -p 8308:80 -e PORT=80 -e CFLAGS=-Wno-error '
       '-v "/w:/app" -w /app rust:1 sh -c "cargo build && cargo run"')
LOG = ["\x1b[2m2026\x1b[0m INFO web: Web server starting on https://0.0.0.0:443",
       "INFO tcp: TCP listener started on port 161 (snmp)", "SSH honeypot started on 0.0.0.0:22"]


def test_retry_rewrites_publish_and_port_env_only():
    run = {}
    out = plan_retry(run, LOG, {"run_command": CMD})
    assert out is not None and out[1] == 443 and run[RETRY_KEY] == 443
    assert "-p 8308:443 " in out[0]["run_command"] and "-e PORT=443 " in out[0]["run_command"]
    assert out[0]["run_command"].replace("8308:443", "8308:80").replace("PORT=443", "PORT=80") == CMD


def test_plain_http_address_counts_too():
    out = plan_retry({}, ["Listening on http://0.0.0.0:9090"], {"run_command": CMD})
    assert out and "-p 8308:9090 " in out[0]["run_command"]


def test_one_retry_only():
    run = {RETRY_KEY: 443}
    assert plan_retry(run, LOG, {"run_command": CMD}) is None


def test_no_signal_changes_nothing():
    for lines in ([], ["TCP listener started on port 161"], ["on https://0.0.0.0:80"],           # same as published
                  ["a http://0.0.0.0:9000", "b https://0.0.0.0:9001"],                         # ambiguous
                  ["listening on http://127.0.0.1:9000"]):                                     # loopback: #233's job
        run = {}
        assert plan_retry(run, lines, {"run_command": CMD}) is None and run == {}


def test_non_docker_or_ambiguous_command_is_skipped():
    assert plan_retry({}, LOG, {"run_command": "cargo run"}) is None
    assert plan_retry({}, LOG, {"run_command": CMD.replace("-e PORT=80", "-e PORT=81")}) is None
    assert plan_retry({}, LOG, {"run_command": CMD + " -p 90:90"}) is None


def test_web_ports_prefers_https():
    assert web_ports_from_log(["http://0.0.0.0:55", "https://0.0.0.0:55"]) == {55: "https"}


def test_publish_pairs_and_https_host_mapping():
    cmd = ["docker", "run", "--rm", "-p", "8308:443", "img"]
    assert loopback_forward.publish_pairs(cmd) == [(8308, 443)]
    assert loopback_forward.publish_pairs(["cargo", "run"]) == []
    assert loopback_forward.loopback_publish(cmd)[4] == "127.0.0.1:8308:443"  # host side stays loopback-only (#233)


def test_fiber_startup_box_names_the_real_port():
    """Fix #610: kutu shunwatai/fiber-rest-boilerplate feffd61.log'dan; MQEnergy/go-skeleton ayni cerceve, port 9527."""
    box = [" │                   Fiber v2.52.5                   │", " │               http://127.0.0.1:7000               │",
           " │       (bound on host 0.0.0.0 and port 7000)       │"]
    out = plan_retry({}, box, {"run_command": CMD})
    assert out and out[1] == 7000 and "-p 8308:7000 " in out[0]["run_command"]
    assert plan_retry({}, [box[2].replace("0.0.0.0", "127.0.0.1")], {"run_command": CMD}) is None
    assert plan_retry({}, box, {"run_command": CMD.replace(":80 ", ":7000 ").replace("PORT=80", "PORT=7000")}) is None
