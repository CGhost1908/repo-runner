"""Fix #484: compose'un yan servise bagladigi repo ici baslangic dosyalari kapsayiciya kopyalanir (baglanmaz)."""
import io
import tarfile
from types import SimpleNamespace

from backend.services import compose_details, sidecars

COMPOSE = '''services:
  mysql:
    image: mysql:8.0
    environment: {MYSQL_ROOT_PASSWORD: x}
    volumes:
      - mysql_data:/var/lib/mysql
      - ./schema.sql:/docker-entrypoint-initdb.d/001_schema.sql:ro
      - ./conf:/etc/mysql/conf.d
      - ./data:/var/lib/mysql
      - ../outside.sql:/docker-entrypoint-initdb.d/002.sql
      - ./missing.sql:/docker-entrypoint-initdb.d/003.sql
      - .:/src
      - /var/run/docker.sock:/var/run/docker.sock
      - ~/.ssh:/root/.ssh
'''


def _repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "conf").mkdir(parents=True)
    (repo / "data").mkdir()
    (repo / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    (repo / "schema.sql").write_text("CREATE TABLE t(id int);", encoding="utf-8")
    (repo / "conf" / "init.sh").write_bytes(b"#!/bin/sh\r\necho hi\r\n")
    (repo / "data" / "old").write_text("x", encoding="utf-8")
    (tmp_path / "outside.sql").write_text("secret", encoding="utf-8")
    return repo


def test_only_small_repo_internal_files_are_taken(tmp_path):
    files = sidecars.infra_services(_repo(tmp_path))[0]["files"]
    assert [t for _, t in files] == ["/docker-entrypoint-initdb.d/001_schema.sql", "/etc/mysql/conf.d/init.sh"]


def test_size_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(compose_details, "MAX_BYTES", 3)
    assert "files" not in sidecars.infra_services(_repo(tmp_path))[0]


def test_container_is_created_filled_then_started_without_host_mounts(monkeypatch, tmp_path):
    repo, calls, sent = _repo(tmp_path), [], {}
    monkeypatch.setattr(sidecars, "_docker", lambda args, timeout=0: calls.append(args) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a: True)

    def fake_cp(cmd, **kw):
        sent.update(cmd=cmd, data=kw["input"], after=[c[0] for c in calls])
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(sidecars.subprocess, "run", fake_cp)
    log = []
    sidecars.start_pod(repo, sidecars.infra_services(repo), [(8080, 8080)], log.append)
    order = [c[0] for c in calls]
    assert "create" in order and "start" in order and order.index("create") < order.index("start")
    assert "create" in sent["after"] and "start" not in sent["after"]
    assert sent["cmd"][:3] == ["docker", "cp", "-"] and sent["cmd"][3].endswith(":/")
    assert not any("-v" in c or "--mount" in c for c in calls)
    with tarfile.open(fileobj=io.BytesIO(sent["data"])) as tar:
        script = tar.getmember("etc/mysql/conf.d/init.sh")
        assert script.mode == 0o755 and tar.extractfile(script).read() == b"#!/bin/sh\necho hi\n"
        assert "docker-entrypoint-initdb.d/001_schema.sql" in tar.getnames()
    assert any("kopyalandı" in line for line in log)
