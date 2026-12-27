"""Fix #833/#834: olcum ucu uygulama portu sayilmaz (OD2); kendi sertifikasini ureten sunucuya https de sorulur (clipboardwire)."""
import pytest

from backend.services import container_web_port_retry as rule
from backend.services.process_runner import serves_own_certificate

CMD = "docker run --rm -p 8308:8308 -e PORT=8308 ruby:3.2.2 rails server"
METRICS = "* Starting Yabeda Prometheus metrics exporter on http://0.0.0.0:9396/metrics"


@pytest.mark.parametrize("lines", [
    [METRICS],
    ["* Listening on tcp://0.0.0.0:8308", "* Admin on http://0.0.0.0:9396"],
])
def test_side_endpoint_does_not_take_over_the_port(lines):
    assert rule.plan_retry({}, lines, {"run_command": CMD}) is None


def test_real_web_address_still_moves_the_port():
    new, port = rule.plan_retry({}, [METRICS, "Web server starting on https://0.0.0.0:443"], {"run_command": CMD})
    assert port == 443 and "-p 8308:443 -e PORT=443" in new["run_command"]


@pytest.mark.parametrize("line, expected", [
    ("INFO clipboardwire_core::server::tls: generated self-signed TLS cert for the hub", True),
    ("Using SSL certificate /etc/app.crt", True),
    ("installing ca-certificates", False),
    ("WARN: TLS disabled, no certificate configured", False),
    ("", False),
])
def test_own_certificate_line(line, expected):
    assert serves_own_certificate(line) is expected
