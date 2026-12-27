"""Fix #603: cok servisli kosuda arayuz arka ucu gercek portunda bulur (yfge/ai-video-studio, TruePPM/trueppm, metton-app)."""
import asyncio

import pytest

from backend.services import companion_frontend, late_health, service_links as links

CLIENT = 'export const API_BASE_URL = process.env.NEXT_PUBLIC_API_URL || "";\n'
README = "Frontend:\n\n```bash\ncd ai-pic-frontend\nnpm install\n\nexport NEXT_PUBLIC_API_URL=http://localhost:8000\n\nnpm run dev\n```\n"


@pytest.fixture
def repo(tmp_path):
    ui = tmp_path / "web"
    (ui / "src").mkdir(parents=True)
    (ui / "src" / "client.ts").write_text(CLIENT, encoding="utf-8")
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    return tmp_path


def test_documented_browser_variable_gets_the_real_port(repo):
    assert links.frontend_env(repo / "web", repo, 8301) == {"NEXT_PUBLIC_API_URL": "http://localhost:8301"}
    assert links.frontend_env(repo / "web", repo, 8301, native=False) == {"NEXT_PUBLIC_API_URL": "http://localhost:8301"}


@pytest.mark.parametrize("change", ["declared", "given", "unread", "two_ports", "proxy"])
def test_variable_is_left_alone(repo, change):
    ui, given = repo / "web", ()
    if change == "declared":
        (ui / ".env").write_text("NEXT_PUBLIC_API_URL=https://api.example.com\n", encoding="utf-8")
    elif change == "given":
        given = ("NEXT_PUBLIC_API_URL",)
    elif change == "unread":
        (ui / "src" / "client.ts").write_text("fetch('/api')\n", encoding="utf-8")
    elif change == "two_ports":
        (repo / "README.md").write_text(README + "NEXT_PUBLIC_WS_SERVER=ws://localhost:9000\n", encoding="utf-8")
    else:
        (ui / "vite.config.ts").write_text("proxy: {'/api': 'http://localhost:8000'}\n", encoding="utf-8")
    assert links.frontend_env(ui, repo, 8301, given) == {}


def test_compose_host_in_api_address_becomes_the_backend(tmp_path):  # metton-app
    ui = tmp_path / "src" / "frontend"
    ui.mkdir(parents=True)
    (ui / ".env").write_text("API_BASE_URL=http://nginx:80/api/v1\nAPP_URL=\nOTHER_API_URL=http://intranet/api\n", encoding="utf-8")
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  postgres: {image: postgres}\n  nginx: {build: .}\n  python: {build: .}\n", encoding="utf-8")
    assert links.frontend_env(ui, tmp_path, 8301) == {"API_BASE_URL": "http://localhost:8301/api/v1"}
    assert links.frontend_env(ui, tmp_path, 8301, native=False) == {}


def test_fixed_proxy_port_is_forwarded_to_the_live_backend(tmp_path, monkeypatch):  # TruePPM vite.config.ts
    (tmp_path / "vite.config.ts").write_text(
        "// falls back to http://localhost:9999\nconst apiUrl = process.env['API_URL'] ?? 'http://localhost:8000';\n", encoding="utf-8")
    made = []

    async def forward(listen, target):
        made.append((listen, target))
        return object()

    monkeypatch.setattr(companion_frontend, "forward", forward)
    monkeypatch.setattr(late_health, "start", lambda coro: coro.close())
    logs = []

    async def go(wanted, live, busy):
        await links.connect(tmp_path, tmp_path, 5173, wanted, live, busy, lambda: False, logs.append)

    asyncio.run(go(8308, 8308, {8308, 5173}))
    assert made == [(8000, 8308)] and "iletiliyor" in logs[0]
    made.clear()
    asyncio.run(go(8308, 8400, {8400, 5173}))      # uygulama baska portu acti: verilen port da iletilir
    assert made == [(8000, 8400), (8308, 8400)]
    made.clear()
    asyncio.run(go(8000, 8000, {8000, 5173}))
    assert made == []
