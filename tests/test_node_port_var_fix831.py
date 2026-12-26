"""Fix #831: web portunu yapilandirma servisi okuyorsa (`config.get('API_PORT')`) arac portu o degiskene de verilir.

shipkeepdev/shipkeep 25c4f0c (kayit 1887): .env.example `API_PORT=3000`, apps/api/src/main.ts `config.get('API_PORT')`; arac yalniz
PORT=8301 verdi, kontrol duzlemi :3000'de acildi (`control plane listening on http://localhost:3000`), saglik hedefi yanit vermedi.
Ag yok, tmp_path.
"""
import json
from pathlib import Path

import pytest

from backend.services.node_port_var import app_port_var, with_app_port_var

MAIN = "const config = app.get(AppConfig);\nconst port = config.get('API_PORT');\nawait app.listen(port);\n"


def _repo(root: Path, env="API_PORT=3000\nSMTP_PORT=1465\n", src=MAIN, extra=None):
    (root / "package.json").write_text(json.dumps({"name": "m", "scripts": {"dev": "nx run-many -t serve -p api web"}}), encoding="utf-8")
    if env is not None:
        (root / ".env.example").write_text(env, encoding="utf-8")
    (root / "apps" / "api" / "src").mkdir(parents=True)
    if src is not None:
        (root / "apps" / "api" / "src" / "main.ts").write_text(src, encoding="utf-8")
    for rel, text in (extra or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")


def test_config_service_read_gets_tool_port(tmp_path):
    _repo(tmp_path)
    assert app_port_var(tmp_path, "pnpm run dev") == "API_PORT"
    assert with_app_port_var(tmp_path, "pnpm run dev", 8301) == "API_PORT=8301 pnpm run dev"


def test_get_or_throw_with_type_argument_counts(tmp_path):
    _repo(tmp_path, src="const port = config.getOrThrow<number>('API_PORT');\n")
    assert app_port_var(tmp_path, "pnpm run dev") == "API_PORT"


def test_sample_data_reading_port_is_not_the_app(tmp_path):
    _repo(tmp_path, extra={"agent/internal/testdata/node/index.js": "require('http').createServer().listen(process.env.PORT ?? 3000)\n"})
    assert app_port_var(tmp_path, "pnpm run dev") == "API_PORT"


def test_source_beyond_first_files_is_still_found(tmp_path):
    _repo(tmp_path, extra={f"apps/web/src/f{i}.ts": "export const a = 1;\n" for i in range(450)})
    assert app_port_var(tmp_path, "pnpm run dev") == "API_PORT"


@pytest.mark.parametrize("kw", [
    {"env": None},                                                    # ornek dosya yok
    {"src": "const x = config.get('API_URL');\n"},                    # baska anahtar okunuyor
    {"src": MAIN + "const p = process.env.PORT;\n"},                  # uygulama PORT'u zaten okuyor
    {"env": "API_PORT=1\nSERVER_PORT=2\n", "src": "config.get('API_PORT'); config.get('SERVER_PORT')"},  # belirsiz: iki aday
])
def test_no_signal_leaves_command_unchanged(tmp_path, kw):
    _repo(tmp_path, **kw)
    assert app_port_var(tmp_path, "pnpm run dev") is None
    assert with_app_port_var(tmp_path, "pnpm run dev", 8301) == "pnpm run dev"
