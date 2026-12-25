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
def _isolated_contribution_store(monkeypatch, tmp_path):
    """Katki kayitlari gercek ~/.repo-runner'a yazilmasin; her test bos bellek ve bos dosyayla baslar."""
    from backend.services import contribution

    monkeypatch.setattr(contribution, "_store_file", lambda: tmp_path / "contributions.json")
    contribution._REGISTRY.clear()
    yield
    contribution._REGISTRY.clear()


@pytest.fixture(autouse=True)
def _min_free_space_zero(monkeypatch):
    """Birim testler gercek surucu bos alanina takilmasin; disk kontrolu testleri kendi esigini monkeypatch'ler."""
    monkeypatch.setenv("REPO_RUNNER_MIN_FREE_MB", "0")


@pytest.fixture(autouse=True)
def _loop_never_touches_real_folders(monkeypatch, tmp_path):
    """Deneme dongusunun gercek onbellek klasorleri ve gunlugu testlere kapalidir.

    2026-12-25: bir test `prune_caches(busy=False)`i gercek CACHE_DIRS ile cagiriyordu; her test kosusu bilgisayarin pnpm/pip
    depolarini siliyor, o sirada suren deneme kurulumu ENOENT ile dusebiliyordu (Crossmint/crossmint-sdk 9bcc522)."""
    from tools.trials import loop

    monkeypatch.setattr(loop, "CACHE_DIRS", ())
    monkeypatch.setattr(loop, "LOG_DIR", tmp_path)


@pytest.fixture(autouse=True)
def _no_engine_memory_query(monkeypatch):
    """Fix #804: birim testleri gercek Docker motoruna bellek sormaz; komutlar sinirsiz halleriyle karsilastirilir."""
    from backend.services import container_memory
    monkeypatch.setattr(container_memory, "_engine_memory", container_memory_unknown)


def container_memory_unknown() -> int:
    raise ValueError("motor bellegi testte bilinmez")
