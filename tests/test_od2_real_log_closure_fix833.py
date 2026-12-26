"""Fix #833 sonrasi kapanis testi (Madde 10ca): OD2 1892 sahte basarisi, gercek log satirlariyla; ag yok.

Kanit (OregonDigital/OD2 aea9372, kayit 1892, `aea9372.log`): Puma `* Listening on tcp://0.0.0.0:8308` dedi, `Yabeda ... metrics exporter on
http://0.0.0.0:9396/metrics` yan ucunu da acti; #308 yayimi 9396'ya cevirdi, olcum sunucusunun kokteki 404'u `success` yazdi.
Ayni log taramasinda #308'i kullanan dort kosunun ucu (green-ecolution e7d2f80, go-skeleton d97ca43, Honeypot aff98ce) GERCEK uygulama
portuna gecti ve basarili/dogru kaldi: bu test o uc bicimi korur. Yalniz sikilastirir, hicbir sinir gevsemez.
"""
import pytest

from backend.services import container_web_port_retry as rule

ESC = "\x1b"


def _cmd(port: int, cont: int | None = None) -> dict:
    cont = cont or port
    return {"run_command": f"docker run --rm -p 8308:{cont} -e PORT={cont} img sh -c start"}


# OD2 1892: uygulama istenen portta, yan uc baska portta
OD2 = [
    "* Listening on tcp://0.0.0.0:8308",
    "* Starting control server on unix:///tmp/puma-status-1798251932178-3262",
    "Use Ctrl-C to stop",
    "* Starting Yabeda Prometheus metrics exporter on http://0.0.0.0:9396/metrics",
]


def test_od2_side_endpoint_is_not_a_retry_target():
    assert rule.plan_retry({}, OD2, _cmd(8308)) is None


def test_od2_side_endpoint_alone_is_not_a_retry_target():
    assert rule.plan_retry({}, OD2[-1:], _cmd(8308)) is None


@pytest.mark.parametrize("lines, port", [
    # green-ecolution e7d2f80: Vite `Network: https://...:5173/` (istenen 8308 degil)
    (["  ➜  Local:   https://localhost:5173/", "  ➜  Network: https://172.17.0.3:5173/  eth0"], 5173),
    # go-skeleton d97ca43: Fiber kutusu, gercek bag alt satirda
    ([" │               http://127.0.0.1:9527               │",
      " │       (bound on host 0.0.0.0 and port 9527)       │"], 9527),
    # Honeypot aff98ce: `Web server starting on https://0.0.0.0:443`
    ([f"{ESC}[2m2026-12-23T22:34:37Z{ESC}[0m INFO honeypot::web: Web server starting on https://0.0.0.0:443"], 443),
])
def test_real_application_ports_still_move(lines, port):
    moved = rule.plan_retry({}, lines, _cmd(8308, 80 if port == 443 else 8308))
    assert moved is not None and moved[1] == port
    assert f"-p 8308:{port} -e PORT={port}" in moved[0]["run_command"]


def test_side_endpoint_next_to_real_port_does_not_confuse_the_choice():
    lines = ["Web server starting on https://0.0.0.0:443", *OD2[-1:]]
    moved = rule.plan_retry({}, lines, _cmd(8308, 80))
    assert moved is not None and moved[1] == 443
