"""Fix #645: myccarl/ai-shortVideo-pipeline (85bdd52) aynadaki postgres/redis imaji indirilemedi, uygulama db'ye ulasamadi."""
import subprocess

import pytest

from backend.services import image_mirror, sidecars

_MIRROR = "docker.m.daocloud.io/library/postgres:16-alpine"
_ERROR = (f"Unable to find image '{_MIRROR}' locally\ndocker: Error response from daemon: failed to resolve reference "
          f'"{_MIRROR}": failed to do request')


@pytest.mark.parametrize("image, error, expected", [
    (_MIRROR, _ERROR, "postgres:16-alpine"),
    ("registry.example.com:5000/hub/library/redis:7", "timed out after 300s", "redis:7"),
    (_MIRROR, "port is already allocated", None),
    ("harbor.example.com/library/our-app:1", _ERROR, None),
    ("quay.io/minio/minio:latest", _ERROR, None),
    ("postgres:16", _ERROR, None),
    ("docker.io/library/postgres:16", _ERROR, None),
])
def test_only_unreachable_mirrors_of_official_images(image, error, expected):
    assert image_mirror.official_image(image, error) == expected


@pytest.mark.parametrize("mirror_works", [False, True])
def test_sidecar_falls_back_once(monkeypatch, mirror_works):
    calls, lines = [], []

    def docker(args, timeout=0):
        calls.append(args)
        failed = args[0] == "run" and _MIRROR in args and not mirror_works
        return subprocess.CompletedProcess(args, 125 if failed else 0, "", _ERROR if failed else "")

    monkeypatch.setattr(sidecars, "_docker", docker)
    monkeypatch.setattr(sidecars, "_wait_in_pod", lambda *a: True)
    svc = {"name": "postgres", "image": _MIRROR, "env": ["POSTGRES_PASSWORD=x"], "command": [], "ports": ["5432:5432"], "files": []}
    sidecars._start_services("rr_pod_x", [(svc, "rr_pod_x_postgres")], lines.append)
    images = [next(t for t in c if "postgres:16" in t) for c in calls if c[0] == "run"]
    assert images == ([_MIRROR] if mirror_works else [_MIRROR, "postgres:16-alpine"])
    assert any("Fix #645" in x for x in lines) is not mirror_works and any("started" in x for x in lines)
