from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app, frontend_dist

pytestmark = pytest.mark.skipif(not (Path(frontend_dist) / "index.html").exists(), reason="frontend build yok")


def test_router_paths_serve_index_and_api_stays_404():
    client = TestClient(app)
    page = client.get("/runner")
    assert page.status_code == 200 and "<div id=\"root\"" in page.text
    assert client.get("/api/does-not-exist").status_code == 404
    assert client.get("/api/health").status_code == 200


def test_spa_does_not_serve_files_outside_dist():
    res = TestClient(app).get("/..%2F..%2Fpyproject.toml")
    assert "[project]" not in res.text
