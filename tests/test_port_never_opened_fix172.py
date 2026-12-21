"""Fix #172: yalniz https sunan yerel sunucular (vite server.https) saglik kontrolunden gecer.

Gercek ag ve surec yok: httpx istemcisi ve Popen sahtelenir.
"""
import asyncio
import io
import json
import sys
import types
from pathlib import Path

import httpx
import pytest

from backend.services import process_runner as pr
from backend.services.process_runner import ProcessRunner, https_ports_from_log_line, tls_verify_for_host

VITE = "  \x1b[32m➜\x1b[39m  \x1b[1mLocal\x1b[22m:   \x1b[36mhttps://localhost:\x1b[1m8301\x1b[22m/\x1b[39m"


# --- log satirindan https portu -------------------------------------------------------------
def test_vite_ansi_https_line_gives_port():
    assert https_ports_from_log_line(VITE) == {8301}


@pytest.mark.parametrize("line,expected", [
    ("Local: https://127.0.0.1:5173/", {5173}),
    ("listening on https://0.0.0.0:3000", {3000}),
    ("Server at https://[::1]:4443", {4443}),
    ("Local: http://localhost:5173/", set()),               # http: etkilenmez
    ("see https://example.com:8443/docs", set()),           # uzak ana makine: yok sayilir
    ("docs at https://vitejs.dev", set()),                  # portsuz
    ("", set()),
])
def test_https_line_cases(line, expected):
    assert https_ports_from_log_line(line) == expected


# --- TLS dogrulamasi: yalniz yerelde atlanir -------------------------------------------------
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "[::1]", "0.0.0.0", "LOCALHOST"])
def test_tls_verification_skipped_only_for_local(host):
    assert tls_verify_for_host(host) is False


@pytest.mark.parametrize("host", ["example.com", "192.168.1.3", "10.0.0.5", "evil.localhost.example.com", ""])
def test_tls_verification_kept_for_remote(host):
    assert tls_verify_for_host(host) is True


# --- check_health: sahte httpx -----------------------------------------------------------------
class FakeClient:
    calls: list = []
    constructed_verify: list = []
    https_ok = True

    def __init__(self, verify=True, **kw):
        FakeClient.constructed_verify.append(verify)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, timeout=None):
        FakeClient.calls.append(url)
        if url.startswith("https://") and FakeClient.https_ok:
            return types.SimpleNamespace(status_code=200)
        raise httpx.ConnectError("refused")  # http, https sunucusuna ulasamaz


@pytest.fixture
def fake_net(monkeypatch):
    FakeClient.calls, FakeClient.constructed_verify, FakeClient.https_ok = [], [], True
    monkeypatch.setattr(pr.httpx, "AsyncClient", FakeClient)
    return FakeClient


def run(coro):
    return asyncio.run(coro)


def test_https_only_app_becomes_healthy_and_skips_verify_locally(fake_net):
    r = ProcessRunner()
    r._https_ports["run1"] = {8301}
    assert run(r.check_health(8301, timeout_seconds=2.0, run_id="run1")) is True
    assert any(u.startswith("https://127.0.0.1:8301") for u in fake_net.calls)
    assert False in fake_net.constructed_verify          # yerel https: dogrulama atlandi
    assert all(u.split("://", 1)[1].startswith(("127.0.0.1", "localhost")) for u in fake_net.calls)  # uzak adres yok


def test_remote_host_never_probed_or_unverified(fake_net):
    # https adresleri her zaman yerel makine kalir; uzak bir ana makine icin dogrulama atlama yolu yoktur
    assert tls_verify_for_host("example.com") is True
    r = ProcessRunner()
    r._https_ports["run1"] = {8301}
    run(r.check_health(8301, timeout_seconds=1.0, run_id="run1"))
    assert not any("example" in u for u in fake_net.calls)


def test_unflagged_port_gets_no_https_probe_unchanged_behavior(fake_net):
    r = ProcessRunner()
    r._https_ports["run1"] = {9999}                     # baska port isaretli
    assert run(r.check_health(8301, timeout_seconds=1.0, run_id="run1")) is False
    assert all(u.startswith("http://") for u in fake_net.calls)
    assert fake_net.constructed_verify == [True]         # yalniz varsayilan istemci


def test_no_run_id_no_https_probe(fake_net):
    r = ProcessRunner()
    r._https_ports["run1"] = {8301}
    assert run(r.check_health(8301, timeout_seconds=1.0)) is False
    assert all(u.startswith("http://") for u in fake_net.calls)


def test_other_run_flags_do_not_leak(fake_net):
    r = ProcessRunner()
    r._https_ports["runA"] = {8301}
    assert run(r.check_health(8301, timeout_seconds=1.0, run_id="runB")) is False
    assert all(u.startswith("http://") for u in fake_net.calls)


def test_plain_http_app_still_healthy(monkeypatch):
    class Http(FakeClient):
        async def get(self, url, timeout=None):
            Http.calls.append(url)
            return types.SimpleNamespace(status_code=200)
    Http.calls = []
    monkeypatch.setattr(pr.httpx, "AsyncClient", Http)
    assert run(ProcessRunner().check_health(8301, timeout_seconds=1.0, run_id="r")) is True
    assert Http.calls == ["http://127.0.0.1:8301"]


def test_https_flag_but_server_down_stays_unhealthy(fake_net):
    fake_net.https_ok = False
    r = ProcessRunner()
    r._https_ports["run1"] = {8301}
    assert run(r.check_health(8301, timeout_seconds=1.0, run_id="run1")) is False


# --- start(): log akisindan isaretleme (sahte Popen) -----------------------------------------
def test_start_records_https_port_from_stream(monkeypatch, tmp_path):
    class FakeProc:
        pid = 1
        stdout = io.StringIO(VITE + "\n  ➜  Network: https://192.168.1.3:8301/\n")
        def poll(self):
            return None
    monkeypatch.setattr(pr.subprocess, "Popen", lambda *a, **k: FakeProc())
    monkeypatch.setattr(pr, "resolve_node_cmd", lambda c: c)
    monkeypatch.setattr(pr, "with_corepack_shims", lambda e: e)
    seen = []
    r = ProcessRunner()
    r.start("run1", ["node", "x.js"], tmp_path, log_cb=seen.append)
    for _ in range(100):
        if r._https_ports.get("run1"):
            break
        import time; time.sleep(0.02)
    assert r._https_ports["run1"] == {8301}              # ag adresi (192.168.1.3) isaretlenmez
    assert seen                                          # log yine iletilir


def test_start_http_only_log_records_nothing(monkeypatch, tmp_path):
    class FakeProc:
        pid = 1
        stdout = io.StringIO("Local: http://localhost:5173/\n")
        def poll(self):
            return None
    monkeypatch.setattr(pr.subprocess, "Popen", lambda *a, **k: FakeProc())
    monkeypatch.setattr(pr, "resolve_node_cmd", lambda c: c)
    monkeypatch.setattr(pr, "with_corepack_shims", lambda e: e)
    r = ProcessRunner()
    r.start("run1", ["node", "x.js"], tmp_path, log_cb=lambda m: None)
    import time; time.sleep(0.2)
    assert "run1" not in r._https_ports


# --- komut uretimi degismez (argumanlar/sabit port: Fix #77/#166 ile ayni) -------------------
def test_command_generation_unchanged(tmp_path):
    from backend.services.detector_node import _extract_script_port, _resolve_js_framework_run
    assert _extract_script_port("vite dev --port 5174") == 5174
    assert _resolve_js_framework_run({"dev": "vite"}, "vite", 8301, True) == ("npm run dev -- --host 0.0.0.0 --port 8301", 8301)
    assert _resolve_js_framework_run({"dev": "vite dev --port 5174"}, "vite", 8301, True) == (
        "npm run dev -- --host 0.0.0.0", 5174)
