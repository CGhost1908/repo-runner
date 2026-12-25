"""Fix #688: Node betigi `cargo` cagiriyorsa ve depo iki araci birlikte kuran bir Dockerfile tasiyorsa o imaj calistirilir."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.api import routes
from backend.models import RunRequest
from backend.services import node_pm, node_rust_image, windows_container as wc

# kromatv/kroma: package.json, server/dev.ts, server/Dockerfile kesitleri
SCRIPTS = {"dev": "concurrently -k \"bun run server:watch\" \"bun run dev:web\"", "dev:web": "vite",
           "server:watch": "bun server/preflight.ts && bun server/dev.ts"}
DEV_TS = "function loop() {\n  return ['cargo', 'run'];\n}\n"
DOCKERFILE = """# docker build -f server/Dockerfile -t kroma .
FROM node:22-bookworm-slim AS web
RUN npm install -g bun@1.4.4
COPY . .
RUN bun install --frozen-lockfile
FROM rust:1.100-trixie AS builder
COPY .cargo ./.cargo
COPY server/Cargo.toml server/Cargo.lock ./server/
RUN cargo build --locked --release
FROM debian:trixie-slim AS runtime
COPY --from=web /app/dist /app/web
EXPOSE 4040 4443
ENTRYPOINT ["kroma-server"]
"""
LSOF = ['[server] error: Executable not found in $PATH: "lsof"']
SVC = {"id": "backend", "framework": "node", "install_command": "bun install", "run_command": "PORT=8301 bun run dev",
       "port": 8301, "working_dir": "."}


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(wc, "_is_windows", lambda: True)
    monkeypatch.setattr(wc.shutil, "which", lambda n: "docker")
    monkeypatch.setattr(node_pm, "docker_node_tag_exists", lambda tag: True)
    monkeypatch.setattr(node_pm, "native_node_major", lambda: 24)


def _repo(root, dockerfile=DOCKERFILE, dev=DEV_TS, scripts=SCRIPTS, where="server/Dockerfile"):
    repo = root / "kroma"
    for name, text in {"package.json": json.dumps({"scripts": scripts}), "server/dev.ts": dev, "server/preflight.ts": "x\n",
                       "server/Cargo.toml": "[package]\n", "server/Cargo.lock": "", ".cargo/config.toml": "",
                       **({where: dockerfile} if dockerfile else {})}.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    return repo


def test_own_image_replaces_the_node_container(tmp_path, win):
    out, _ = wc.plan_retry({}, LSOF, SVC, _repo(tmp_path))
    assert out["framework"] == "dockerfile"
    assert out["install_command"] == "docker build -t rr_kroma -f server/Dockerfile ."
    assert out["run_command"] == "docker run --rm --name rr_kroma_8301 -p 8301:4040 -e PORT=4040 rr_kroma"


@pytest.mark.parametrize("kw", [
    {"dev": "run(['vite'])\n"},                                                              # cargo gerekmiyor
    {"dockerfile": None},
    {"dockerfile": DOCKERFILE.replace("FROM rust:1.100-trixie AS builder", "FROM debian AS builder").replace("RUN cargo", "RUN make")},
    {"dockerfile": DOCKERFILE.replace("FROM node:22-bookworm-slim AS web\nRUN npm install -g bun@1.4.4", "FROM alpine AS web").replace("RUN bun install --frozen-lockfile\n", "")},
    {"dockerfile": DOCKERFILE.replace("EXPOSE 4040 4443\n", "")},                            # port bilinmiyor
    {"dockerfile": DOCKERFILE.replace("COPY .cargo", "COPY payload/amd64")},                 # hazir cikti ister (Dockerfile.runtime)
    {"dockerfile": DOCKERFILE.replace("RUN cargo", "RUN --mount=type=secret,id=t cargo")},   # gizli deger ister
])
def test_otherwise_the_node_container_stays(tmp_path, win, kw):
    out, _ = wc.plan_retry({}, LSOF, SVC, _repo(tmp_path, **kw))
    assert out["framework"] == "node_docker"


def test_direct_script_and_root_dockerfile(tmp_path):
    repo = _repo(tmp_path, where="Dockerfile", scripts={"start": "cd server && cargo run --release"})
    out = node_rust_image.plan({**SVC, "run_command": "npm start"}, repo)
    assert out["install_command"] == "docker build -t rr_kroma -f Dockerfile ."


def test_script_loop_ends(tmp_path):
    assert node_rust_image.plan(SVC, _repo(tmp_path, scripts={"dev": "bun run dev"})) is None


def test_multi_service_retry_keeps_the_node_container(tmp_path, win):
    out, _ = wc.plan_service_retry({"logs": LSOF}, LSOF, SVC, _repo(tmp_path))
    assert out["framework"] == "node_docker"                    # o yol kurulum (docker build) adimi kosmaz


def test_pipeline_receives_the_build_step(tmp_path, win, monkeypatch):
    seen, repo = [], _repo(tmp_path)

    async def pipeline(run_id, req):
        seen.append(req.services[0])

    monkeypatch.setitem(routes.active_runs, "r688", {"logs": list(LSOF), "status": "running"})
    monkeypatch.setattr(routes, "_execute_pipeline", pipeline)
    stack = SimpleNamespace(framework="node", install_command="bun install", run_command="PORT=8301 bun run dev")
    assert asyncio.run(routes._try_container_retry("r688", RunRequest(port=8301), repo, repo, stack, lambda m: None))
    assert seen[0].install_command.startswith("docker build ") and seen[0].framework == "dockerfile"
