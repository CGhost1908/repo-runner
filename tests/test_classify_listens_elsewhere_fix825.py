"""Fix #825: 'listens_elsewhere' yalniz uygulamanin istenen portun DISINDA dinledigini gosteren satirla kurulur.
OD2 2667a2c (kayit 1900): Puma `-p 8308:8308` ile istenen portu dinliyor, yan uc :9396/metrics ayrica aciliyor,
sorun dinlememek degil ilk sayfaya yanit verilmemesiydi. Gercek gunluk satirlari, aga ve sureci gerekmez."""
from tools.trials.classify import classify_log

_DOCKER = ("$ docker run --rm --name rr_od2_8308 -p 8308:8308 -e PORT=8308 -v C:/ws/OD2:/app -w /app ruby:3.2.2 "
           "sh -c (bundle exec rails server)")
_NO_RESPONSE = "[ERROR] 360 sn ek beklemeye rağmen :8308 portu yanıt vermedi. / No response on :8308 after 360 more seconds."
_PUMA = ["Puma starting in single mode...", "* Listening on tcp://0.0.0.0:8308",
         "* Starting control server on unix:///tmp/puma-status-1798258176770-3263",
         "* Starting Yabeda Prometheus metrics exporter on http://0.0.0.0:9396/metrics"]


def test_od2_listening_on_requested_container_port_is_not_elsewhere():
    lines = [_DOCKER, *_PUMA, 'Started GET "/" for 172.17.0.1 at 2026-12-26 04:09:39 +0000', _NO_RESPONSE]
    assert classify_log(lines, "start") != "listens_elsewhere"
    assert classify_log(lines, "start") == "port_never_opened"


def test_metrics_exporter_line_is_not_listening_evidence():
    lines = ["Server started, metrics endpoint listening on http://0.0.0.0:9396/metrics", _NO_RESPONSE]
    assert classify_log(lines, "start") != "listens_elsewhere"
    lines = ["prometheus exporter bound to 127.0.0.1:9100", "[ERROR] Sunucu yanit vermedi."]
    assert classify_log(lines, "health") != "listens_elsewhere"


def test_docker_app_on_other_port_than_requested_is_still_elsewhere():
    lines = [_DOCKER, "* Listening on tcp://0.0.0.0:3000", _NO_RESPONSE]
    assert classify_log(lines, "start") == "listens_elsewhere"


def test_real_shipkeep_1887_stays_listens_elsewhere():
    """shipkeep 25c4f0c: istenen :8301 degil, API :3000'de dinliyor (Node, Docker degil)."""
    lines = ["[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8301",
             '{"level":30,"component":"shipkeep-api","msg":"control plane listening on http://localhost:3000/api/v1, '
             'OpenAPI at /api/v1/openapi.json"}',
             "[ERROR] 300 sn ek beklemeye rağmen :8301 portu yanıt vermedi. / No response on :8301 after 300 more seconds."]
    assert classify_log(lines, "start") == "listens_elsewhere"


def test_real_crosswords_stays_listens_elsewhere_for_its_record_lines():
    """crosswords 38e81f0 (kayit 1864): ana makinede (Docker degil) Uvicorn satiri; Docker kurali uygulanmaz."""
    lines = ["2026-12-26 01:21:34.408 Uvicorn server started on 127.0.0.1:8301"]
    assert classify_log(lines, "start") == "listens_elsewhere"
