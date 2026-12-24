"""Fix #483: compose `$$`, `${VAR}` ve `entrypoint:` yan servis komutunda compose'taki gibi islenir."""
from types import SimpleNamespace

from backend.services import compose_details, sidecars

# hhandhuan/ku-bbs docker-compose.yml (redis) ve safe-global/safe-client-gateway (db) kesitleri
REDIS = r'''services:
  redis:
    image: redis:7-alpine
    environment:
      REDIS_PASSWORD: "${REDIS_PASSWORD:-change_me_redis_password}"
    command: ["sh", "-c", "exec redis-server --requirepass \"$$REDIS_PASSWORD\""]
'''
ENTRY = r'''services:
  db:
    image: postgres:18-alpine
    entrypoint:
      - /bin/sh
      - -c
      - |
        exec docker-entrypoint.sh "$$@"
      - sh
    command: [postgres, -c, ssl=on]
    environment: {POSTGRES_PASSWORD: postgres}
'''


def _one(tmp_path, text):
    (tmp_path / "docker-compose.yml").write_text(text, encoding="utf-8")
    return sidecars.infra_services(tmp_path)[0]


def test_double_dollar_becomes_one_so_the_shell_reads_the_variable(tmp_path):
    svc = _one(tmp_path, REDIS)
    assert svc["command"] == ["sh", "-c", 'exec redis-server --requirepass "$REDIS_PASSWORD"']
    assert svc["env"] == ["REDIS_PASSWORD=change_me_redis_password"]


def test_command_variables_come_from_repo_files_then_default_then_empty(tmp_path):
    (tmp_path / ".env.example").write_text("REDIS_PASS=pw\n", encoding="utf-8")
    svc = _one(tmp_path, "services:\n  r:\n    image: redis:7\n    command: redis-server --requirepass ${REDIS_PASS} --port ${P:-6379} ${NONE}\n")
    assert svc["command"] == ["redis-server", "--requirepass", "pw", "--port", "6379", ""]


def test_entrypoint_is_passed_to_docker_run(monkeypatch, tmp_path):
    svc = _one(tmp_path, ENTRY)
    assert svc["entrypoint"] == "/bin/sh"
    calls = []
    monkeypatch.setattr(sidecars, "_docker", lambda args, timeout=0: calls.append(args) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a: True)
    sidecars.start_pod(tmp_path, [svc], [(8080, 8080)])
    run = next(c for c in calls if "postgres:18-alpine" in c)
    i = run.index("postgres:18-alpine")
    assert run[run.index("--entrypoint") + 1] == "/bin/sh" and run.index("--entrypoint") < i
    assert run[i + 1:] == ["-c", 'exec docker-entrypoint.sh "$@"\n', "sh", "postgres", "-c", "ssl=on"]


def test_no_entrypoint_means_no_flag(tmp_path):
    assert "entrypoint" not in _one(tmp_path, REDIS)
    assert compose_details.words(None, {}) == []
