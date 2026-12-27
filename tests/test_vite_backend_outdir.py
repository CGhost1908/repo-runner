"""Fix #339: Vite outDir arka uc Python paketine derleniyorsa on yuz ayri servis olmaz, bir kez derlenir (ag yok, tmp_path).

Biçim fikstürleri: Soju06/codex-lb (outDir ../app/static + StaticFiles) tek sinyal; ip-radar, activist, healthysync,
workbuddy-manager biçimindeki çok servisli projeler (ayrı ön yüz + arka uç) DEĞİŞMEZ."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.vite_backend_outdir import backend_serves_dir, plan_build_service, vite_out_dir

PKG = {"scripts": {"dev": "vite", "build": "vite build"},
       "dependencies": {"react": "^18.0.0"}, "devDependencies": {"vite": "^5.0.0"}}


def _w(p: Path, text: str = "") -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _fastapi(root: Path, pkg: str = "app", mount: str = "") -> None:
    _w(root / "requirements.txt", "fastapi\nuvicorn\n")
    _w(root / pkg / "__init__.py")
    _w(root / pkg / "main.py", "from fastapi import FastAPI\nfrom starlette.staticfiles import StaticFiles\n"
                               "app = FastAPI()\n" + mount)


def _frontend(root: Path, vite_cfg: str, sub: str = "frontend") -> None:
    _w(root / sub / "package.json", json.dumps(PKG))
    _w(root / sub / "vite.config.ts", vite_cfg)


def _roles(root: Path) -> dict:
    info = StackDetector().analyze(root, port=8301)
    return {s["role"]: s for s in info.services}


def test_vite_outdir_into_mounted_backend_package_is_build_only(tmp_path):
    _fastapi(tmp_path, mount='static = Path(__file__).parent / "static"\napp.mount("/", StaticFiles(directory=static))\n')
    _frontend(tmp_path, 'export default defineConfig({ build: { outDir: "../app/static", emptyOutDir: true } });\n')
    roles = _roles(tmp_path)
    assert set(roles) == {"backend", "build"}  # ayri on yuz servisi yok
    b = roles["build"]
    assert b["run_command"] is None and b["build_command"] == "npm run build" and b["working_dir"] == "frontend"
    assert b["install_command"].split()[0] == "npm"
    assert roles["backend"]["run_command"] and roles["backend"]["port"] == 8301


def test_pm_follows_install_command(tmp_path):
    _fastapi(tmp_path, mount='app.mount("/", StaticFiles(directory="static"))\n')
    _frontend(tmp_path, 'export default { build: { outDir: "../app/static" } }\n')
    _w(tmp_path / "frontend" / "bun.lock", "")
    assert _roles(tmp_path)["build"]["build_command"] == "bun run build"


def test_jinja_templates_dir_counts_as_read(tmp_path):
    _w(tmp_path / "requirements.txt", "fastapi\nuvicorn\n")
    _w(tmp_path / "web" / "__init__.py")
    _w(tmp_path / "web" / "main.py", 'from fastapi import FastAPI\nfrom fastapi.templating import Jinja2Templates\n'
                                      'app = FastAPI()\ntemplates = Jinja2Templates(directory="templates")\n')
    _frontend(tmp_path, 'export default { build: { outDir: "../web/templates" } }\n')
    assert set(_roles(tmp_path)) == {"backend", "build"}


def test_default_dist_outdir_stays_two_services(tmp_path):  # ip-radar / activist bicimi
    _fastapi(tmp_path, mount='app.mount("/static", StaticFiles(directory="static"))\n')
    _frontend(tmp_path, "export default defineConfig({ server: { port: 5173 } });\n")
    roles = _roles(tmp_path)
    assert set(roles) == {"backend", "frontend"} and roles["frontend"]["run_command"]


def test_outdir_inside_frontend_stays_two_services(tmp_path):  # workbuddy-manager bicimi
    _fastapi(tmp_path, mount='app.mount("/", StaticFiles(directory="static"))\n')
    _frontend(tmp_path, 'export default { build: { outDir: "dist/static" } }\n')
    assert set(_roles(tmp_path)) == {"backend", "frontend"}


def test_outdir_at_repo_root_not_a_package_stays_two_services(tmp_path):  # healthysync bicimi
    _fastapi(tmp_path, mount='app.mount("/", StaticFiles(directory="static"))\n')
    _frontend(tmp_path, 'export default { build: { outDir: "../static" } }\n')
    assert set(_roles(tmp_path)) == {"backend", "frontend"}


def test_backend_that_never_mounts_the_folder_stays_two_services(tmp_path):
    _fastapi(tmp_path, mount="")  # StaticFiles import var ama 'static' adi gecmiyor
    _frontend(tmp_path, 'export default { build: { outDir: "../app/static" } }\n')
    assert set(_roles(tmp_path)) == {"backend", "frontend"}


def test_outdir_unresolvable_or_outside_repo_is_ignored(tmp_path):
    fe = tmp_path / "frontend"
    for cfg in ('export default { build: { outDir: "../../outside" } }', 'export default { build: { outDir: `${base}/x` } }',
                'export default { build: { outDir: "/abs/static" } }', "export default {}"):
        _w(fe / "vite.config.ts", cfg)
        out = vite_out_dir(fe)
        assert out is None or not backend_serves_dir(tmp_path, out, tmp_path)


def test_commented_outdir_is_ignored(tmp_path):
    fe = tmp_path / "frontend"
    _w(fe / "vite.config.ts", '// outDir: "../app/static"\nexport default {}\n')
    assert vite_out_dir(fe) is None


def test_no_build_script_or_unknown_pm_gives_no_plan(tmp_path):
    _fastapi(tmp_path, mount='app.mount("/", StaticFiles(directory="static"))\n')
    _frontend(tmp_path, 'export default { build: { outDir: "../app/static" } }\n')
    fe = {"working_dir": "frontend", "install_command": "npm install", "run_command": "npm run dev"}
    assert plan_build_service(tmp_path, fe, tmp_path)
    assert plan_build_service(tmp_path, {**fe, "install_command": "cargo fetch"}, tmp_path) is None
    assert plan_build_service(tmp_path, {**fe, "run_command": None}, tmp_path) is None
    _w(tmp_path / "frontend" / "package.json", json.dumps({"scripts": {"dev": "vite"}}))
    assert plan_build_service(tmp_path, fe, tmp_path) is None


def test_routes_build_services_run_install_then_build_and_stop_on_failure(tmp_path, monkeypatch):
    import asyncio

    from backend.api import routes
    from backend.models import RunRequest, ServiceConfig, StatusEnum

    build = ServiceConfig(id="frontend-build", role="build", name="b", working_dir=".", install_command="npm install",
                          build_command="npm run build", run_command=None, enabled=True)
    be = ServiceConfig(id="backend", role="backend", run_command="uvicorn app.main:app", port=8301)
    req = RunRequest(services=[be, build])

    class Info:
        services = []

    assert routes._build_only_services(req, Info()) == [build]
    assert routes._build_only_services(RunRequest(services=[be]), Info()) == []  # sinyal yoksa hicbir sey calismaz
    calls = []
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda d, c, log, rid: calls.append(c) or True)
    routes.active_runs["rb"] = {"logs": []}
    assert asyncio.run(routes._run_build_services("rb", [build], tmp_path, req, lambda m: None)) is True
    assert calls == ["npm install", "npm run build"]
    monkeypatch.setattr(routes.env_manager, "install_dependencies", lambda d, c, log, rid: False)
    monkeypatch.setattr(routes.ProjectMetaManager, "record_run_result", staticmethod(lambda **k: None))
    assert asyncio.run(routes._run_build_services("rb", [build], tmp_path, req, lambda m: None)) is False
    assert routes.active_runs["rb"]["status"] == StatusEnum.FAILED
    routes.active_runs.pop("rb")


def test_top_level_python_files_are_read_before_deep_ones(tmp_path, monkeypatch):
    from backend.services import vite_backend_outdir as v
    monkeypatch.setattr(v, "_MAX_PY_FILES", 3)
    _fastapi(tmp_path, mount='app.mount("/", StaticFiles(directory="static"))\n')
    for i in range(10):  # alfabetik olarak main.py'den once gelen derin dosyalar
        _w(tmp_path / "app" / "core" / f"m{i}.py", "x = 1\n")
    out = tmp_path / "app" / "static"
    assert v.backend_serves_dir(tmp_path, out.resolve(), tmp_path)
