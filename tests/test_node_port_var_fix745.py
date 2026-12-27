"""Fix #745: ortam ornegi tek web portu degiskeni (`API_PORT`) bildiriyor ve kaynak onu okuyorsa arac portu ona da verilir.

Nerimity/nerimity-server (4866749): `template.env` API_PORT=8080, src/common/env.ts `process.env.API_PORT`; PORT=8301 yetmedi,
API :8080'de acildi, saglik hedefi :8301 yanit vermedi.
"""
import json
from pathlib import Path

import pytest

from backend.services.node_pm import containerize_node_service
from backend.services.node_port_var import app_port_var, with_app_port_var

NERIMITY_ENV = "DEV_MODE=true\nAPI_PORT=8080\nWS_PORT=8081\nDATABASE_URL=postgresql://u@localhost/db\n"
NERIMITY_SRC = "export default {\n  API_PORT: parseInt(process.env.API_PORT as string),\n  WS_PORT: parseInt(process.env.WS_PORT as string),\n}\n"
SCRIPTS = {"dev": 'concurrently "pnpm dev-api" "pnpm dev-ws"', "dev-api": "tsdown --watch", "dev-ws": "tsdown --watch"}


def _repo(root: Path, scripts=None, env=NERIMITY_ENV, env_name="template.env", src=NERIMITY_SRC):
    (root / "package.json").write_text(json.dumps({"name": "n", "scripts": scripts or SCRIPTS}), encoding="utf-8")
    if env is not None:
        (root / env_name).write_text(env, encoding="utf-8")
    if src is not None:
        (root / "src" / "common").mkdir(parents=True)
        (root / "src" / "common" / "env.ts").write_text(src, encoding="utf-8")


def test_declared_api_port_read_by_source_gets_tool_port(tmp_path):
    _repo(tmp_path)
    assert app_port_var(tmp_path, "pnpm run dev") == "API_PORT"
    assert with_app_port_var(tmp_path, "pnpm run dev", 8301) == "API_PORT=8301 pnpm run dev"


def test_container_gets_dash_e(tmp_path):
    _repo(tmp_path)
    out = containerize_node_service({"port": 8301, "run_command": "pnpm run dev", "install_command": "pnpm install",
                                     "framework": "node"}, tmp_path, 22)
    assert "-e API_PORT=8301 " in out["run_command"] and "-e PORT=8301 " in out["run_command"]


@pytest.mark.parametrize("kw", [
    {"env": None},                                                                   # ornek dosya yok
    {"src": None},                                                                   # kaynak okumuyor / yok
    {"src": "const p = process.env.API_PORT; const q = process.env.PORT"},           # PORT zaten okunuyor
    {"env": "API_PORT=1\nSERVER_PORT=2\n", "src": "process.env.API_PORT; process.env.SERVER_PORT"},  # belirsiz: iki aday
    {"env": "DB_PORT=5432\nWS_PORT=1\n", "src": "process.env.DB_PORT; process.env.WS_PORT"},         # web portu adi degil
    {"scripts": {"dev": "API_PORT=9 concurrently x"}},                               # betik zaten atiyor
])
def test_no_signal_leaves_command_unchanged(tmp_path, kw):
    _repo(tmp_path, **kw)
    assert with_app_port_var(tmp_path, "pnpm run dev", 8301) == "pnpm run dev"


def test_successful_plain_node_shape_is_unchanged(tmp_path):
    # anysub / nuxt-hub/core bicimi: ornek dosyada port degiskeni yok, framework kendi PORT'unu okur
    _repo(tmp_path, scripts={"dev": "nuxt dev"}, env="NUXT_SESSION_PASSWORD=x\n", src="export const a = 1\n")
    assert with_app_port_var(tmp_path, "pnpm run dev", 8301) == "pnpm run dev"
