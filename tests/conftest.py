"""Testler gercek aga cikamaz: GitHub'a yanlislikla fork/push/PR gitmesin."""
import socket

import pytest

_LOCAL = ("127.0.0.1", "::1", "localhost")
_real_connect = socket.socket.connect


def _guarded_connect(self, address):
    host = address[0] if isinstance(address, tuple) else address
    if self.family in (socket.AF_INET, socket.AF_INET6) and host not in _LOCAL:
        raise RuntimeError(f"Testte ag erisimi yasak: {address}")
    return _real_connect(self, address)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)


@pytest.fixture(autouse=True)
def _testclient_host(monkeypatch):
    """TestClient varsayilan Host'u `testserver`; uretim izin listesine eklenmez, yalniz testte env ile (Fix #45)."""
    monkeypatch.setenv("REPO_RUNNER_ALLOWED_HOSTS", "testserver")


@pytest.fixture(autouse=True)
def _min_free_space_zero(monkeypatch):
    """Birim testler gercek surucu bos alanina takilmasin; disk kontrolu testleri kendi esigini monkeypatch'ler."""
    monkeypatch.setenv("REPO_RUNNER_MIN_FREE_MB", "0")
