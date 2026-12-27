import asyncio
import shlex
import os
import re
import subprocess
import sys
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Callable, Optional
from fastapi import APIRouter, WebSocket, HTTPException
from backend.models import (
    RunRequest, StatusEnum, ExecutionMode, OpenBrowserRequest,
    DetectRequest, DetectResponse, SavedRecipe, ServiceConfig, EnvVarItem, AIRequirements, CommunityRecipe,
    CommandsAssessRequest,
)
from backend.services import command_risk, path_guard, recipes
from backend.services import geodjango_direct, phase_marks, root_verdict
from backend.services import windows_container as _windows_container
from backend.services.config_templates import provision_config_templates
from backend.services.env_template_names import ENV_TEMPLATE_FILES
from backend.services.readme_env_copy import provision_documented_env_copies
from backend.services.env_manager import (provision_required_env_files, provision_tool_config_from_template,
                                          provision_workspace_env_files)
from backend.services import build_progress, documented_config, early_verdict, env_placeholders, error_page, go_copied_package, late_health, local_secret, named_env_retry, placeholder_login, sqlx_migrate, step_stream, port_adoption, service_links, service_retry, shared_pod
from backend.services.url_guard import is_allowed_browser_url, normalize_browser_url
from backend.services.recipes import RecipeStore, RecipeStoreError
from backend.config import get_settings
from backend.services.ai_planner import AIPlanner
from backend.services import sidecars, own_address_port
from backend.services.repo_manager import RepoManager
from backend.services.detector import StackDetector
from backend.services.env_manager import EnvManager
from backend.services.process_runner import (
    PortBusyError, ProcessRunner, UnsafeShimArgsError, shell_metachars, shell_refusal_message,
)
from backend.services.project_meta import ProjectMetaManager
from backend.services import desktop_runner
from backend.services.scope import OUT_OF_SCOPE_REASONS  # noqa: F401 - /run ve testler buradan okur

router = APIRouter(prefix="/api")

active_runs: dict[str, dict] = {}
ws_connections: dict[str, list[WebSocket]] = {}

settings = get_settings()
repo_manager = RepoManager(settings)
detector = StackDetector()
env_manager = EnvManager()
process_runner = ProcessRunner()
ai_planner = AIPlanner()
recipe_store = RecipeStore()
# /detect'in kullaniciya gosterdigi topluluk tariflerinin parmak izleri: degistirilmeden calistirilirsa onay sart.
pending_community: set[str] = set()



def _community_recipe(req: DetectRequest, target_dir: Path) -> Optional[tuple[list[dict], CommunityRecipe]]:
    """Arama sirasinin 2. adimi: merkezi tarif (yapilandirilmissa ve repo URL'si verildiyse)."""
    if not (recipe_store.enabled and req.repo_url):
        return None
    name, owner, _ = ProjectMetaManager.parse_repo_info(req.repo_url)
    if not owner or owner == "Local":
        return None
    commit = recipes.repo_commit(target_dir)
    try:
        row = recipe_store.find(f"{owner}/{name}", commit)
    except RecipeStoreError as exc:
        print(f"[recipes] {exc}")
        return None
    if not row:
        return None
    services = recipes.community_services(row, req.port)
    if any(recipes.safe_service_dir(target_dir, s.get("working_dir")) is None for s in services):
        return None  # Fix #55: guvensiz dizinli tarif atlanir, arama sirasi algilayiciya duser
    fp = recipes.services_fingerprint(services)
    pending_community.add(fp)
    success_runs = total_runs = 0
    if row.get("id"):
        try:
            success_runs, total_runs = recipe_store.run_stats(row["id"])
        except RecipeStoreError as exc:
            print(f"[recipes] {exc}")
    info = CommunityRecipe(id=row.get("id"), repo=row.get("repo", f"{owner}/{name}"), commit=row.get("commit"),
                           same_commit=bool(commit and row.get("commit") == commit),
                           commands=recipes.recipe_commands({"services": services}),
                           env_keys=row.get("env_keys") or [], fingerprint=fp,
                           success_runs=success_runs, total_runs=total_runs)
    return services, info

def broadcast_log(run_id: str, message: str):
    try:
        print(f"[{run_id}] {message}", flush=True)
    except Exception:
        pass

    if run_id in active_runs:
        active_runs[run_id]["logs"].append(message)

    if run_id in ws_connections and ws_connections[run_id]:
        loop = getattr(broadcast_log, "loop", None)
        for ws in list(ws_connections[run_id]):
            try:
                if loop and loop.is_running():
                    asyncio.run_coroutine_threadsafe(
                        ws.send_json({"run_id": run_id, "message": message}),
                        loop
                    )
            except Exception:
                pass

@router.get("/health")
def health():
    return {"status": "ok"}

@router.post("/open-browser")
def open_browser_endpoint(req: OpenBrowserRequest):
    """
    Sistem varsayilan web tarayicisinda verilen URL'yi acar.
    Tauri WebView veya masaustu calisma ortamlarinda target='_blank' engellendiginde calisir.
    """
    url = req.url.strip()
    # Fix #43: yalnizca yerel http(s) adresleri; dogrulamadan once hicbir acici cagrilmaz.
    if not is_allowed_browser_url(url):
        raise HTTPException(status_code=400, detail="Geçersiz ya da izin verilmeyen adres")
    target = normalize_browser_url(url)

    opened = False
    # 1. Windows uzerinde en saglikli yontem: os.startfile
    if hasattr(os, "startfile"):
        try:
            os.startfile(target)
            opened = True
        except Exception:
            pass

    # 2. Python webbrowser modul destegi
    if not opened:
        try:
            opened = webbrowser.open(target)
        except Exception:
            pass

    # 3. Windows fallback: kabuk yok (shell=False, arguman listesi), cmd metakarakterleri yorumlanmaz
    if not opened and sys.platform == "win32":
        try:
            subprocess.Popen(["rundll32", "url.dll,FileProtocolHandler", target], shell=False)
            opened = True
        except Exception:
            pass

    return {"status": "ok", "url": url, "opened": opened}

@router.get("/open-browser")
def open_browser_get(url: str):
    return open_browser_endpoint(OpenBrowserRequest(url=url))

def _sync_env_vars_to_files(dirs: list[Path], user_env: dict[str, str], log_cb=None,
                            repo_root: Optional[Path] = None) -> dict[str, str]:
    """
    Writes non-empty user-supplied environment variables into .env files in the target directories
    (seeding from .env.example if .env does not exist yet) and returns the cleaned key-value dictionary.
    Fix #56: repo_root verilirse repo disindaki klasor, .env ya da sablon (symlink dahil) yazilmaz/okunmaz.
    """
    def _outside(p: Path) -> bool:
        if repo_root is None or path_guard.is_inside(repo_root, p):
            return False
        if log_cb:
            log_cb(f"[ERROR] {path_guard.refusal_message(p)}; .env yazılmadı.")
        return True

    if log_cb:
        log_cb("--> Synchronizing .env & API key configuration...")

    clean_env = {
        k.strip(): str(v).strip()
        for k, v in (user_env or {}).items()
        if k and k.strip() and v is not None and str(v).strip() != ""
    }

    for d in dict.fromkeys(dirs):
        if not d or not d.exists() or _outside(d):
            continue
        provision_config_templates(d, log_cb)  # Fix #129: configs/*.yaml.sample -> configs/*.yaml
        documented_config.provision(d, log_cb)  # Fix #472: belgede tam ornegi verilen yapilandirma dosyasi
        env_path = d / ".env"
        if _outside(env_path):
            continue
        if not env_path.exists():
            for tpl_name in ENV_TEMPLATE_FILES:
                tpl_path = d / tpl_name
                if tpl_path.exists() and not _outside(tpl_path):
                    try:
                        content, dropped = env_placeholders.neutralize(  # Fix #521, #522, #686
                            tpl_path.read_text(encoding="utf-8", errors="ignore"), clean_env)
                        content, made = local_secret.lengthen_samples(content, repo_root or d)
                        env_path.write_text(content, encoding="utf-8")
                        if log_cb:
                            log_cb(f"[ENV] Provisioned {env_path.name} from {tpl_name} in '{d.name}'")
                            if dropped:
                                log_cb(f"[ENV] Yer tutucu değer kullanılmadı (Fix #521/#522/#686): {', '.join(dropped)}")
                            if made:
                                log_cb(f"[ENV] Örnek değer uygulamanın istediğinden kısa; .env'e rastgele değer yazıldı (Fix #843): {', '.join(made)}")
                    except Exception:
                        pass
                    break

        provision_required_env_files(d, log_cb, repo_root)  # Fix #163: zorunlu okunan env dosyasi yoksa olustur
        provision_workspace_env_files(d, log_cb)  # Fix #249: ayni kural workspace alt paketleri icin (sablon sart)
        provision_documented_env_copies(d, log_cb)  # Fix #489: README'deki `cp .env.example apps/x/.env`

        if not clean_env:
            continue

        existing_lines: list[str] = []
        seen_keys: set[str] = set()
        if env_path.exists():
            try:
                existing_lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                existing_lines = []

        new_lines: list[str] = []
        for line in existing_lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k_part = stripped.split("=", 1)[0].strip()
                if k_part in clean_env:
                    new_lines.append(f"{k_part}={clean_env[k_part]}")
                    seen_keys.add(k_part)
                    continue
            new_lines.append(line)

        for k, v in clean_env.items():
            if k not in seen_keys:
                new_lines.append(f"{k}={v}")

        try:
            env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        except Exception:
            pass

    if log_cb:
        if clean_env:
            log_cb(f"[ENV] Injected {len(clean_env)} configured variable(s): {', '.join(clean_env.keys())}")
        else:
            log_cb("[ENV] Optional API keys skipped — launching with default environment settings.")
    return clean_env


@router.post("/detect", response_model=DetectResponse)
async def detect_project_stack(req: DetectRequest):
    """
    Projeyi çalıştırmadan önce teknolojilerini, giriş noktasını, bağımlılıklarını
    ve çalıştırma komutlarını tespit eden ön analiz API'si.
    Daha önce başarıyla çalıştırılmış repolar için analizi atlayarak doğrudan kayıtlı talimatları döndürür.
    """
    if not req.repo_url and not req.local_path:
        raise HTTPException(status_code=400, detail="Either 'repo_url' or 'local_path' must be provided.")

    # 1. Önceden başarıyla çalıştırılmış kayıtlı reçete var mı kontrol et
    query = req.repo_url or req.local_path
    cached_match = next((m for m in (ProjectMetaManager.find_cached_recipe(query, root)
                                     for root in settings.workspace_roots) if m), None)  # Fix #897: eski kok da aranir
    if cached_match:
        target_dir, recipe, meta = cached_match
        fw = recipe.get("framework", "generic_python")
        saved_services = recipe.get("services") or []
        fresh_info = detector.analyze(target_dir, port=recipe.get("port", req.port))
        if not saved_services:
            saved_services = getattr(fresh_info, "services", []) or [
                {
                    "id": "backend",
                    "role": "backend",
                    "name": f"Backend Service ({fw.upper()})",
                    "framework": fw,
                    "working_dir": ".",
                    "install_command": recipe.get("install_command"),
                    "run_command": recipe.get("run_command"),
                    "port": recipe.get("port", req.port),
                    "enabled": True
                }
            ]
        raw_env_vars = getattr(fresh_info, "env_vars", []) or []
        saved_env_map = recipe.get("env_vars") or {}
        for item in raw_env_vars:
            if item["key"] in saved_env_map and saved_env_map[item["key"]]:
                item["value"] = saved_env_map[item["key"]]
                item["is_empty"] = False

        raw_ai_reqs = getattr(fresh_info, "ai_requirements", None)

        return DetectResponse(
            framework=fw,
            is_standard=recipe.get("is_standard", True),
            install_command=recipe.get("install_command"),
            run_command=recipe.get("run_command"),
            has_dockerfile=(target_dir / "Dockerfile").exists(),
            entrypoint=recipe.get("entrypoint"),
            detected_files=getattr(fresh_info, "detected_files", []),
            project_name=meta.get("repo_name", target_dir.name),
            path=target_dir.as_posix(),
            repo_owner=meta.get("repo_owner"),
            cached=True,
            last_run_status="SUCCESS",
            saved_recipe=SavedRecipe(**{**recipe, "services": saved_services}),
            services=[ServiceConfig(**s) for s in saved_services],
            env_vars=[EnvVarItem(**e) for e in raw_env_vars],
            ai_requirements=AIRequirements(**raw_ai_reqs) if raw_ai_reqs else None,
            recipe_source="local_cache"
        )

    # 2. Kayıtlı reçete yoksa repoyu hazırla ve StackDetector ile analiz et
    run_id = f"det_{uuid.uuid4().hex[:8]}"
    try:
        run_req = RunRequest(repo_url=req.repo_url, local_path=req.local_path, port=req.port)
        target_dir = await asyncio.to_thread(repo_manager.prepare_repo, run_req, run_id)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    stack_info = detector.analyze(target_dir, port=_own_address_port(target_dir, req.port, run_id))
    meta = ProjectMetaManager.get_meta(target_dir)
    raw_services = getattr(stack_info, "services", []) or []
    raw_env_vars = getattr(stack_info, "env_vars", []) or []
    raw_ai_reqs = getattr(stack_info, "ai_requirements", None)

    # 3. Merkezi tarif varsa kural tabanli tespitin onune gecer (komutlar onay kartinda gosterilir)
    community = _community_recipe(req, target_dir)
    if community:
        raw_services = community[0]
        primary = raw_services[0]
        install_command, run_command = primary.get("install_command"), primary.get("run_command")
    else:
        install_command, run_command = stack_info.install_command, stack_info.run_command

    return DetectResponse(
        framework=stack_info.framework,
        is_standard=stack_info.is_standard,
        install_command=install_command,
        run_command=run_command,
        has_dockerfile=stack_info.has_dockerfile,
        entrypoint=stack_info.entrypoint,
        detected_files=getattr(stack_info, "detected_files", []),
        project_name=meta.get("repo_name", target_dir.name),
        path=target_dir.as_posix(),
        repo_owner=meta.get("repo_owner"),
        cached=False,
        last_run_status=meta.get("last_run_status", "NEVER_RUN"),
        services=[ServiceConfig(**s) for s in raw_services],
        env_vars=[EnvVarItem(**e) for e in raw_env_vars],
        ai_requirements=AIRequirements(**raw_ai_reqs) if raw_ai_reqs else None,
        recipe_source="community" if community else "detector",
        community_recipe=community[1] if community else None
    )

def _request_commands(request: RunRequest) -> list[Optional[str]]:
    cmds = [request.custom_run_command, request.custom_install_command]
    for s in request.services or []:
        if s.enabled:
            cmds += [s.install_command, s.run_command]
    return cmds


@router.post("/commands/assess")
def assess_commands(body: CommandsAssessRequest):
    """Arayuz onay karti icin: komutlardaki riskler ve onaya baglanacak parmak izi."""
    return {"risks": command_risk.assess(body.commands), "fingerprint": command_risk.fingerprint(body.commands)}


@router.post("/run")
async def start_run(request: RunRequest):
    """
    Kullanıcı 'Projeyi Çalıştır' butonuna bastığında çağrılan ana API uç noktası.
    Hemen bir işlem kimliği (run_id) üretir ve asıl ağır işi arka plana (background task) bırakır.
    """
    need = command_risk.gate(_request_commands(request), request.approved_risky)
    if need:
        raise HTTPException(status_code=409, detail=need)
    if request.services:
        fp = recipes.services_fingerprint([s.model_dump() for s in request.services])
        if fp in pending_community and request.approved_recipe != fp:
            raise HTTPException(status_code=403, detail="Topluluk tarifinin komutları onaylanmadan çalıştırılamaz.")
    broadcast_log.loop = asyncio.get_running_loop()
    run_id = str(uuid.uuid4())[:8]

    # İşlem durumunu ilk başta 'Klonlanıyor' olarak kaydediyoruz
    active_runs[run_id] = {
        "status": StatusEnum.CLONING,
        "logs": [],
        "port": request.port,
        "framework": None,
        "is_healthy": False,
        "is_desktop": False,
    }

    # Sunucu kilitlenmesin diye pipeline'ı arka planda bağımsız bir görev olarak başlatıyoruz:
    asyncio.create_task(_pipeline_with_report(run_id, request))
    return {"run_id": run_id, "status": "started"}


async def _pipeline_with_report(run_id: str, request: RunRequest):
    """Pipeline'i calistirir; onaylanmis topluluk tarifiyse sonucu "bende calisti" kaydi olarak depoya yazar."""
    started = time.monotonic()
    await _execute_pipeline(run_id, request)
    if not (request.community_recipe_id and request.approved_recipe and recipe_store.user_token):
        return
    run = active_runs.get(run_id, {})
    ok = run.get("is_healthy") and run.get("status") != StatusEnum.FAILED
    try:
        await asyncio.to_thread(recipe_store.record_run, request.community_recipe_id,
                                "SUCCESS" if ok else "FAILED", round(time.monotonic() - started, 1))
    except RecipeStoreError as exc:
        print(f"[recipes] {exc}")

def _prepare_python_cmd_and_env(
    raw_cmd_str: str,
    svc_dir: Path,
    target_dir: Path,
    entrypoint: Optional[str],
    injected_env: dict[str, str],
) -> tuple[list[str], dict[str, str]]:
    """Resolve virtual environment Python executable, wrap module runners, and configure PYTHONPATH."""
    py_bin = env_manager.get_python_bin(svc_dir)
    if not py_bin.exists():
        py_bin = env_manager.get_python_bin(target_dir)
    py_exec = str(py_bin) if py_bin.exists() else sys.executable

    # Quoted args (docker ... sh -c "a && b") need shell-style splitting; plain split keeps Windows backslashes
    cmd = shlex.split(raw_cmd_str.strip()) if '"' in raw_cmd_str else raw_cmd_str.strip().split()
    if cmd:
        # Fix #165: bastaki KEY=VALUE atamalari (GRADIO_SERVER_PORT=... python app.py) komut adi sayilmaz
        env_count = next((i for i, t in enumerate(cmd) if not re.match(r"[A-Za-z_]\w*=", t)), 0)
        env_prefix, cmd = cmd[:env_count], cmd[env_count:]
        head = cmd[0].lower()
        # Auto-inject --app for flask if entrypoint is in a subfolder (e.g. src/app.py) and --app wasn't specified
        if head == "flask" and "--app" not in cmd and entrypoint:
            cmd = ["flask", "--app", entrypoint] + cmd[1:]
        if head in ("uvicorn", "flask", "streamlit"):
            cmd = [py_exec, "-m", head] + cmd[1:]
        elif head in ("python", "python3", "py"):
            cmd[0] = py_exec
        elif py_bin.exists():
            from backend.services.console_server import venv_script
            cmd[0] = venv_script(py_bin, cmd[0]) or cmd[0]  # Fix #540: paketin konsol betigi PATH'te degil
        cmd = env_prefix + cmd

    py_paths = [str(target_dir.resolve()), str(svc_dir.resolve())]
    existing_py_path = os.environ.get("PYTHONPATH", "")
    if existing_py_path:
        py_paths.append(existing_py_path)

    from backend.services import django_allowed_hosts  # Fix #618
    hosts = django_allowed_hosts.values(cmd, svc_dir, target_dir)
    hosts = {k: v for k, v in hosts.items() if not injected_env.get(k) and k not in os.environ and not any(t.startswith(f"{k}=") for t in cmd)}
    svc_extra_env = {**injected_env, **hosts}
    svc_extra_env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(py_paths))
    return cmd, svc_extra_env


async def _django_makemigrations_step(raw_cmd: str, cmd_before: list[str], cmd_after: list[str], svc_dir: Path,
                                      target_dir: Path, entrypoint: Optional[str], extra_env: dict[str, str],
                                      approved_risky, log: Callable[[str], None]) -> None:
    """Fix #357: repo that declares `manage.py makemigrations` but does not commit migrations -> `makemigations --noinput` +
    `migrate --noinput` once before runserver. Only when a Runner-owned sidecar database was just started (it added the
    `KEY=value` prefix to the command), so a real or remote database is never migrated. A failure only logs a warning."""
    from backend.services import django_makemigrations
    if len(cmd_after) <= len(cmd_before):
        return
    steps = await asyncio.to_thread(django_makemigrations.plan, raw_cmd, target_dir, svc_dir)
    if not steps or command_risk.gate(steps, approved_risky):
        return
    env = {**os.environ, **extra_env}
    for tok in cmd_after:
        m = re.match(r"([A-Za-z_]\w*)=(.*)$", tok)
        if not m:
            break
        env[m.group(1)] = m.group(2)
    log("[MIGRATE] Repo `makemigrations` çalıştırıyor ama göç dosyalarını tutmuyor (Fix #357): sunucudan önce "
        "`makemigrations --noinput` ve `migrate --noinput` yan servis veritabanında bir kez çalışıyor.")
    for step in steps:
        cmd, step_env = _prepare_python_cmd_and_env(step, svc_dir, target_dir, entrypoint, {})
        try:
            done = await asyncio.to_thread(
                subprocess.run, cmd, cwd=str(svc_dir), env={**env, **step_env}, capture_output=True, text=True,
                encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=300)
        except (OSError, subprocess.SubprocessError) as exc:
            log(f"[WARNING] {step.split()[2]} çalıştırılamadı: {exc}")
            return
        for line in ((done.stdout or "") + (done.stderr or "")).splitlines()[-8:]:
            log(f"[migrate] {line}")
        if done.returncode != 0:
            log(f"[WARNING] {step.split()[2]} başarısız (çıkış {done.returncode}); sunucu yine de başlatılıyor.")
            return


async def _schema_step(run_key: str, raw_cmd: Optional[str], svc_dir: Path, target_dir: Path, entrypoint: Optional[str],
                       extra_env: dict[str, str], approved_risky, log: Callable[[str], None], server_cmd: Optional[list] = None) -> None:
    """Fix #488: deponun commit'li Alembic/Prisma gocu, bu kosunun kendi pod veritabaninda sunucudan once bir kez calisir.
    Kosullar ve guvenlik siniri schema_step modulunde; basarisizlik yalniz uyari yazar."""
    from backend.services import schema_step
    from backend.services.node_pm import resolve_node_cmd, with_corepack_shims
    pod = sidecars.pod_name(target_dir)
    if pod not in getattr(process_runner, "_containers", {}).get(run_key, []):
        return
    step = await asyncio.to_thread(schema_step.plan, raw_cmd, target_dir, svc_dir)
    if step is None:
        await _go_schema_step(pod, raw_cmd, svc_dir, target_dir, extra_env, approved_risky, log, server_cmd)  # Fix #917
        return
    if command_risk.gate([step.command], approved_risky):
        return
    declared = {**sidecars.read_dotenv(target_dir / ".env"), **sidecars.read_dotenv(svc_dir / ".env"), **extra_env}
    declared = placeholder_login.declared_with(declared, server_cmd or [])  # Fix #608
    pinned = schema_step.pinned_env(declared, await asyncio.to_thread(sidecars.pod_host_ports, pod))
    if pinned is None:
        return
    if step.python:
        cmd, step_env = _prepare_python_cmd_and_env(step.command, svc_dir, target_dir, entrypoint, {})
    else:
        cmd, step_env = resolve_node_cmd(step.command.split()), {}
    env = with_corepack_shims({**os.environ, **extra_env, **step_env, **pinned})
    log(f"[MIGRATE] Fix #488: `{step.command}` yan servis veritabanında sunucudan önce bir kez çalışıyor.")
    try:
        code = await asyncio.to_thread(step_stream.run, cmd, cwd=str(svc_dir), env=env, timeout=600, cap=900, log=log)  # Fix #769
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"[WARNING] şema göçü çalıştırılamadı: {type(exc).__name__}")
        return
    if code != 0:
        log(f"[WARNING] şema göçü başarısız (çıkış {code}); sunucu yine de başlatılıyor.")


async def _go_schema_step(pod: str, raw_cmd: Optional[str], svc_dir: Path, target_dir: Path, extra_env: dict[str, str],
                          approved_risky, log: Callable[[str], None], server_cmd: Optional[list] = None) -> None:
    """Fix #917: Go API'nin kendi `cmd/migrate` (+ `cmd/seed`) paketleri, API'den once ayni dizinde bir kez; adresler `.env.example`
    yerel degerleri, portlari bu kosunun pod'unun gercek portlari. Kosullar go_schema_step modulunde; basarisizlik yalniz uyari."""
    from backend.services import go_schema_step
    steps = await asyncio.to_thread(go_schema_step.plan, raw_cmd, target_dir, svc_dir)
    if not steps or command_risk.gate([s.command for s in steps], approved_risky):
        return
    declared = {**go_schema_step.local_env(svc_dir), **sidecars.read_dotenv(svc_dir / ".env"), **extra_env, **os.environ}
    declared = placeholder_login.declared_with(declared, server_cmd or [])
    pinned = go_schema_step.pinned_env(declared, await asyncio.to_thread(sidecars.pod_host_ports, pod))
    if pinned is None:
        return
    env = {**go_schema_step.local_env(svc_dir), **os.environ, **extra_env, **pinned}
    for step in steps:
        log(f"[MIGRATE] Fix #917: `{step.command}` yan servis veritabanında API'den önce bir kez çalışıyor.")
        try:
            code = await asyncio.to_thread(step_stream.run, step.command.split(), cwd=str(svc_dir), env=env, timeout=600, cap=900, log=log)
        except (OSError, subprocess.SubprocessError) as exc:
            log(f"[WARNING] Go {step.name} çalıştırılamadı: {type(exc).__name__}")
            return
        if code != 0:
            log(f"[WARNING] Go {step.name} başarısız (çıkış {code}); sunucu yine de başlatılıyor.")
            return


async def _ef_step(run_key: str, raw_cmd: Optional[str], target_dir: Path, extra_env: dict[str, str], approved_risky,
                   log: Callable[[str], None]) -> None:
    """Fix #780: commit'li EF Core gocleri, uygulama uygulamiyorsa sunucudan once bir kez. Kosullar dotnet_ef modulunde."""
    if not re.match(r"\s*dotnet\s+run\b", raw_cmd or ""):
        return
    from backend.services import dotnet_ef
    pod = sidecars.pod_name(target_dir)
    owned = pod in getattr(process_runner, "_containers", {}).get(run_key, [])
    published = await asyncio.to_thread(sidecars.pod_host_ports, pod) if owned else {}
    steps = await asyncio.to_thread(dotnet_ef.plan, raw_cmd, target_dir, extra_env, published)
    if steps and not command_risk.gate([s.label for s in steps], approved_risky):
        await asyncio.to_thread(dotnet_ef.apply, steps, target_dir, extra_env, log)


async def _start_sidecars_if_needed(
    cmd: list[str], run_key: str, svc_dir: Path, target_dir: Path, log: Callable[[str], None], companions: bool = True,
    explicit_env: Optional[dict] = None, retry_run: Optional[dict] = None,
    pod: Optional[shared_pod.SharedPod] = None, others: Optional[list] = None,
) -> list[str]:
    """Bring up compose-declared databases/caches before the app; containerized apps join their network.

    `pod`/`others` (Fix #607): the run's shared pod and its other services that may need it."""
    from backend.services import ci_services_sidecar, companion_sidecar, compose_published_app, dotenv_override, script_compose, source_volume, symlink_clone
    if pod is not None and pod.names:
        return await _use_shared_pod(cmd, run_key, svc_dir, target_dir, log, explicit_env, pod)
    await asyncio.to_thread(dotenv_override.restore, target_dir, svc_dir)  # Fix #601
    cmd = symlink_clone.rewrite(cmd, target_dir)  # Fix #539: git baglari Windows'ta duz dosya; sinyal yoksa cmd ayni
    cmd, note = await asyncio.to_thread(source_volume.rewrite, cmd, target_dir)
    if note:
        log(note)
    others = others or []
    infra = pod.plan(target_dir, svc_dir, others) if pod is not None else (
        sidecars.infra_for(svc_dir, target_dir))
    if companions:  # Fix #496: the frontend's own backend; a multi-service run already starts it itself
        infra = infra + companion_sidecar.services(svc_dir, target_dir)
    infra = infra + compose_published_app.companions(cmd, target_dir, infra)  # Fix #651
    # Fix #624; cok servisli kosuda (Fix #600) deneme kaydi servise aittir
    recorded = retry_run if retry_run is not None else active_runs.get(run_key.split(":", 1)[0])
    infra = infra + ci_services_sidecar.for_run(recorded, target_dir, infra)
    infra = script_compose.without_owned(infra, cmd, svc_dir, target_dir, log)  # Fix #660
    if not infra or not await asyncio.to_thread(env_manager.ensure_docker_daemon, log):
        return cmd
    is_docker_app = bool(cmd) and cmd[0] == "docker"
    app_ports = sidecars.published_ports(cmd) if is_docker_app else []
    access = {}
    if pod is not None:  # Fix #607
        pod.infra = infra
        joined = pod.joinable(app_ports, others)
        for host, _ in joined:
            await asyncio.to_thread(process_runner.free_port, host, log)
        app_ports = app_ports + joined
        if app_ports and (not is_docker_app or any(not o.in_docker for o in others)):
            access = {"host_access": True}
        infra = shared_pod.visible_to(infra, svc_dir)
    # Fix #304: a retry reuses the run key; clean the previous attempt BEFORE the pod exists, not inside process_runner.start()
    await asyncio.to_thread(process_runner.release_previous, run_key)
    names = await asyncio.to_thread(sidecars.start_pod, target_dir, infra, app_ports, log, **access)
    if pod is not None:
        pod.started(run_key, names, app_ports)
    process_runner.track_containers(run_key, names)
    await asyncio.to_thread(sqlx_migrate.apply, infra, names, svc_dir, target_dir, log)  # Fix #770
    if is_docker_app:
        return sidecars.join_pod(script_compose.with_compose_skipped(cmd, infra, svc_dir, target_dir, log), target_dir, infra)  # Fix #864
    return await _with_native_sidecar_env(cmd, svc_dir, target_dir, log, explicit_env, infra, names)


async def _use_shared_pod(cmd: list[str], run_key: str, svc_dir: Path, target_dir: Path, log: Callable[[str], None],
                          explicit_env: Optional[dict], pod: shared_pod.SharedPod) -> list[str]:
    """Fix #607: pod baska servis icin kuruldu; bu servise yalniz adresleri verilir."""
    infra = shared_pod.visible_to(pod.infra, svc_dir)
    await asyncio.to_thread(sqlx_migrate.apply, pod.infra, pod.names, svc_dir, target_dir, log)  # Fix #770
    if cmd and cmd[0] == "docker":
        if not pod.can_join(sidecars.published_ports(cmd)):
            log("[SIDECAR] bu servis kapsayıcıda çalışıyor ve portu pod'da yayımlı değil; yan servislere bağlanamaz (Fix #607)")
            return cmd
        pod.join(run_key)
        return sidecars.join_pod(cmd, target_dir, infra)
    pod.join(run_key)
    process_runner.share_pod(run_key, pod.owner)
    return await _with_native_sidecar_env(cmd, svc_dir, target_dir, log, explicit_env, infra, pod.names)


async def _with_native_sidecar_env(cmd: list[str], svc_dir: Path, target_dir: Path, log: Callable[[str], None],
                                   explicit_env: Optional[dict], infra: list[dict], names: list[str]) -> list[str]:
    """Yerel (kapsayicisiz) uygulamanin komutuna yan servis baglanti degerlerini `KEY=deger` onekleri olarak ekler."""
    from backend.services import compose_native_env, dotenv_override, native_sibling_port
    native = sidecars.native_host_env(svc_dir, infra) or sidecars.native_host_env(target_dir, infra)  # Fix #292
    own_envs = [d / n for d in (svc_dir, target_dir) for n in (".env", ".env.example", ".env.sample", ".env.template")]
    lead = [a.split("=", 1)[0] for a in cmd[:next((i for i, a in enumerate(cmd) if "=" not in a or a.startswith("-")), len(cmd))]]
    declared = compose_native_env.app_environment(  # Fix #368: other `environment:` keys of the compose app (healthysync: API_TOKEN)
        target_dir, infra, own_envs, [*lead, *(explicit_env or {}), *os.environ])
    native = {**sidecars.compose_env_file_env(target_dir, infra, own_envs),  # Fix #352
              **sidecars.compose_app_host_env(target_dir, infra, own_envs), **native}  # Fix #355 (compose environment wins over env_file)
    native = native_sibling_port.published_urls(native, infra)  # Fix #685
    declared = native_sibling_port.published_urls(declared, infra)
    native = {**{k: v for s in infra if s.get("native_env") for k, v in s["app_env"].items()}, **native}  # Fix #492
    native = {**declared, **native}  # Fix #368: lowest priority, every rule above keeps its value
    native.update(placeholder_login.env((svc_dir, target_dir), infra, [*lead, *(explicit_env or {})]))  # Fix #608
    if native:  # Fix #538: the sibling X_PORT of every X_HOST turned into 127.0.0.1 (repo-stated container port only)
        own_env = next((e for d in (svc_dir, target_dir) for n in (".env", ".env.example", ".env.sample", ".env.template")
                        if (e := sidecars.read_dotenv(d / n))), {})
        native.update(native_sibling_port.sibling_port_env(
            native, {**own_env, **sidecars.compose_app_env(target_dir)}, infra, [*lead, *(explicit_env or {}), *os.environ], declared))
    if native:
        log("[SIDECAR] yerel uygulama: yan servis adı 127.0.0.1'e çevrildi: " + ", ".join(native))
    given = {**native, **{k: str(v) for k, v in (explicit_env or {}).items() if k in native}}
    if pinned := await asyncio.to_thread(dotenv_override.pin, target_dir, svc_dir, given, sidecars.port_overrides(names)):
        log(f"[SIDECAR] uygulama .env dosyasını süreç ortamının üstüne yazıyor (Fix #601): {', '.join(pinned)} .env içinde güncellendi")
    return [f"{k}={v}" for k, v in native.items()] + cmd


CONTAINER_HEALTH_TIMEOUT_S = 900.0  # single source: trial loop derives its hard cap from this (Fix #211)


async def _try_container_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                               stack_info, log, presig=None) -> bool:
    """Fix #225+: Windows'a ozgu imzayla dusen tek servisli kosuyu AYNI komutla resmi Linux imajinda bir kez dener.

    Yalniz Windows + Docker + bu kosuda henuz denenmemis + taninan imza + riskli komut kapisindan gecen komut varsa True
    doner (yeniden deneme calistirildi, sonuc o cagrida yazildi). Aksi halde False: yerel yol eskisi gibi biter."""
    from backend.services import windows_container
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(windows_container.plan_retry, run, run.get("logs", []), svc, target_dir,
                                   True, presig)
    if plan is None:
        return False
    out, sig = plan
    own_image = out["framework"] == "dockerfile"  # Fix #688: once `docker build`
    install = out["install_command"] if own_image else None
    if command_risk.gate([c for c in (install, out["run_command"]) if c], request.approved_risky):
        run.pop(windows_container.RETRY_KEY, None)
        return False
    if presig is not None:
        log(geodjango_direct.LOG_LINE)  # Fix #911: ana makine kurulumu hic denenmedi
    elif own_image:
        log(f"[RETRY] Windows imzasi ({sig.family}, Fix {sig.fix}); betikler Node ve Rust istiyor: deponun kendi Dockerfile'i "
            "bir kez deneniyor (Fix #688).")
    else:
        log(f"[RETRY] Windows imzasi ({sig.family}, Fix {sig.fix}): ayni komut resmi Linux imajinda bir kez yeniden deneniyor.")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=".", install_command=install,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _service_container_retry(run_id: str, request: RunRequest, target_dir: Path, svc: ServiceConfig,
                                   lines: list[str], log) -> Optional[ServiceConfig]:
    """Fix #461: cok servisli kosuda Windows'a ozgu imzayla dusen TEK servisin konteynerde kosacak hali; yoksa None.
    Yalniz plan yapar: hicbir servisi durdurmaz ya da baslatmaz, riskli komut kapisi burada da gecerlidir."""
    from backend.services import windows_container
    run = active_runs[run_id]
    if run.get("status") == StatusEnum.STOPPED:
        return None
    plan = await asyncio.to_thread(windows_container.plan_service_retry, run, lines, svc.model_dump(), target_dir)
    if plan is None or command_risk.gate([plan[0]["run_command"]], request.approved_risky):
        return None
    out, sig = plan
    log(f"[RETRY] [{svc.role.upper()}] Windows imzasi ({sig.family}, Fix {sig.fix}): yalniz bu servis ayni komutla resmi "
        "Linux imajinda bir kez yeniden deneniyor; oteki servisler calismaya devam ediyor.")
    return svc.model_copy(update={"framework": out["framework"], "install_command": None,
                                  "run_command": out["run_command"]})


async def _try_hugo_version_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                  stack_info, log) -> bool:
    """Fix #251: `is not compatible with this Hugo version: Min X` imzasiyla dusen Hugo konteynerini X surumune uyan
    imajda bir kez yeniden dener (hugo_retry.plan_retry kosullari). Yoksa False: kosu eskisi gibi biter."""
    from backend.services import hugo_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(hugo_retry.plan_retry, run, run.get("logs", []), svc, target_dir)
    if plan is not None:
        out, need = plan
        message = f"[RETRY] Hugo modülü en az {need} istiyor (Fix #251): site bir kez uygun Hugo imajında yeniden deneniyor."
    else:
        # Fix #310: #251 imzasi yoksa Hugo'nun kaldirdigi/sonradan ekledigi ozellik imzasi (tek sabit tablo) denenir.
        from backend.services import hugo_removed_feature
        plan310 = await asyncio.to_thread(hugo_removed_feature.plan_retry, run, run.get("logs", []), svc, target_dir)
        if plan310 is None:
            return False
        out, need, why = plan310
        message = (f"[RETRY] Hugo sürüm imzası: {why}; site {need} imajında bir kez yeniden deneniyor (Fix #310).")
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(hugo_retry.RETRY_KEY, None)
        return False
    log(message)
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=".", install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_go_runtime_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                stack_info, log) -> bool:
    """Fix #283 (baglanti #284): `undefined: GoMapIterator` / `runtime.*` imzasiyla dusen Go KONTEYNERINI go.mod'daki
    `go 1.X` surumuyle `golang:1.X` imajinda bir kez yeniden dener (polyglot.plan_go_runtime_retry kosullari).
    Yoksa False: kosu eskisi gibi biter. Yeniden deneme yeni bir `$ docker run` satiri yazar; bekleme tavani #258'in
    `_single_service_health_timeout` kuralindan gelir (framework `*_docker`)."""
    if not str(stack_info.framework).endswith("_docker"):
        return False
    from backend.services import polyglot
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(polyglot.plan_go_runtime_retry, run, run.get("logs", []), svc, svc_work_dir)
    if plan is None:
        return False
    out, image = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(polyglot.GO_RUNTIME_RETRY_KEY, None)
        return False
    log(f"[RETRY] Go çalışma zamanı imzası: derleme go.mod sürümüne uyan {image} imajında bir kez yeniden deneniyor (Fix #283).")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=wd, install_command=out.get("install_command"),
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_missing_env_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                 stack_info, log) -> bool:
    """Fix #466: uygulama eksik ortam degiskeninin adini soyleyip acilmadiysa ve depo ona ornek deger yaziyorsa, ayni
    komut o degerle yeniden denenir (named_env_retry.plan). Gunluge yalniz degisken adlari yazilir."""
    from backend.services import named_env_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    run = active_runs[run_id]
    is_docker = str(stack_info.run_command or "").startswith("docker ")
    plan = await asyncio.to_thread(named_env_retry.plan, run, run.get("logs", []), target_dir, svc_work_dir, is_docker)
    if plan is None:
        return False
    env, source = plan
    run[named_env_retry.ENV_KEY] = {**run.get(named_env_retry.ENV_KEY, {}), **env}
    log(f"[RETRY] Eksik ortam değişkeni ({', '.join(run[named_env_retry.RETRY_KEY][-1])}): değer kaynağı {source}; "
        "yeniden deneniyor (Fix #466).")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({stack_info.framework})",
                                        framework=_running_framework(request, stack_info), working_dir=wd,
                                        install_command=stack_info.install_command,
                                        run_command=stack_info.run_command, port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_go_app_env_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                stack_info, log) -> bool:
    """Fix #287: 'config file not found' ile dusen Go KONTEYNERINDE repo config/ altinda tek local/dev ortam dizini varsa
    ve kaynak APP_ENV okuyorsa, ayni komut `-e APP_ENV=<dizin>` ile bir kez yeniden denenir (polyglot.plan_go_app_env_retry)."""
    if not str(stack_info.framework).endswith("_docker"):
        return False
    from backend.services import polyglot
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(polyglot.plan_go_app_env_retry, run, run.get("logs", []), svc, svc_work_dir)
    if plan is None:
        return False
    out, env = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(polyglot.GO_APP_ENV_RETRY_KEY, None)
        return False
    log(f"[RETRY] Yapılandırma dosyası bulunamadı: config/{env} dizini APP_ENV={env} ile bir kez yeniden deneniyor (Fix #287).")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({stack_info.framework})",
                                        framework=stack_info.framework, working_dir=wd, install_command=out.get("install_command"),
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_rust_local_exit_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                     stack_info, log) -> bool:
    """Fix #342: yerelde derlenip baslayan ama port acmadan sifirdan farkli kodla biten cargo uygulamasi, ayni plan
    resmi rust imajinda bir kez denenir (polyglot.plan_rust_local_exit_retry). Yoksa False: kosu eskisi gibi biter."""
    if stack_info.framework != "rust":
        return False
    from backend.services import polyglot
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    out = await asyncio.to_thread(polyglot.plan_rust_local_exit_retry, run, run.get("logs", []), svc, target_dir)
    if out is None:
        return False
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(polyglot.RUST_LOCAL_EXIT_RETRY_KEY, None)
        return False
    log("[RETRY] Yerel Rust uygulaması derlendi ama port açmadan çıktı; aynı plan resmi rust imajında bir kez yeniden deneniyor (Fix #342).")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=".", install_command=out.get("install_command"),
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_rust_build_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                stack_info, log) -> bool:
    """Fix #525/#526: bagimliligin derleyici ya da ozellik uyumsuzluguyla dusen Rust derlemesi, nedeni gideren
    degisiklikle resmi imajda yeniden denenir (rust_build_retry.plan_retry)."""
    if not str(stack_info.framework).startswith("rust"):
        return False
    from backend.services import rust_build_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(rust_build_retry.plan_retry, run, run.get("logs", []), svc, target_dir)
    if plan is None:
        return False
    out, note = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        return False
    log(f"[RETRY] Rust derlemesi: {note}; yeniden deneniyor.")
    await asyncio.to_thread(process_runner.stop, run_id)  # Fix #578: surec hala derliyor olabilir
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=wd, install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


def _running_framework(request: RunRequest, stack_info) -> str:
    """Fix #574: tek servisli yeniden denemede kosan servisin catisi (`node_docker`); saglik bekleme suresi ona bagli."""
    services = request.services or []
    return str(services[0].framework or stack_info.framework) if len(services) == 1 else str(stack_info.framework)


async def _try_container_web_port_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                        stack_info, log) -> bool:
    """Fix #308: konteynerdeki uygulama gunlukte kesin bir `http(s)://0.0.0.0:P` dinleme adresi bildiriyor ve P yayimlanan
    konteyner portu degilse, yayim/PORT P'ye cevrilip ayni komut bir kez yeniden denenir (container_web_port_retry)."""
    # Fix #574: kapsayiciya tasinan servis yeniden denemede algilanan yerel catiyla ("node") gelir; komuta bakilir
    if not str(stack_info.run_command or "").startswith("docker run "):
        return False
    from backend.services import container_web_port_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(container_web_port_retry.plan_retry, run,
                                   early_verdict.last_launch(run.get("logs", [])), svc)
    if plan is None:
        return False
    out, app_port = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(container_web_port_retry.RETRY_KEY, None)
        return False
    log(f"[RETRY] Uygulama günlükte :{app_port} portunda dinlediğini bildirdi; yayım ve PORT bu porta çevrilip bir kez yeniden deneniyor (Fix #308).")
    await asyncio.to_thread(process_runner.stop, run_id)
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({stack_info.framework})",
                                        framework=_running_framework(request, stack_info), working_dir=wd, install_command=out.get("install_command"),
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_log_dir_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                             stack_info, log) -> bool:
    """Fix #254: `FileNotFoundError ... logs/<x>.log` + `Unable to configure handler` imzasiyla dusen Python kosusunda
    repo ICINDEKI eksik log dizini (yalniz o dizin) olusturulur ve AYNI komut bir kez yeniden denenir."""
    from backend.services import log_dir_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(log_dir_retry.plan_retry, run, run.get("logs", []), svc, target_dir)
    if plan is None:
        return False
    out, made = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        return False
    log(f"[RETRY] Uygulamanın beklediği klasör yoktu (Fix #254/#571): {made.name}/ oluşturuldu, aynı komut bir kez yeniden deneniyor.")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=wd, install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _live_sidecar_env(run_id: str) -> Optional[dict[str, str]]:
    """Fix #359: Runner'in kurdugu yan servis ayaktaysa sunucunun ortami (yoksa None: eski durdur+yeniden baslat yolu)."""
    has_sidecar = getattr(process_runner, "has_sidecar", None)
    if not has_sidecar or not await asyncio.to_thread(has_sidecar, run_id):
        return None
    return await asyncio.to_thread(process_runner.process_env, run_id)


async def _run_migrate(cmd: list[str], cwd: Path, env: dict[str, str], log, timeout_s: float = 300) -> bool:
    """`migrate --noinput` bir kez; ciktisi gunluge akar (Fix #769). Basarisizsa False."""
    from backend.services.django_migrate_retry import EXEC_MIGRATE_S
    try:
        code = await asyncio.to_thread(step_stream.run, cmd, cwd=str(cwd), env={**os.environ, **env}, timeout=timeout_s,
                                       cap=EXEC_MIGRATE_S, log=log)
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"[WARNING] migrate çalıştırılamadı: {exc}")
        return False
    if code != 0:
        log(f"[WARNING] migrate başarısız (çıkış {code}); yeniden denenmiyor.")
    return code == 0


async def _django_migrate_in_place(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                   stack_info, log, cmd: list[str], env: dict[str, str],
                                   timeout_s: float = 300, note: Optional[str] = None) -> bool:
    """Fix #359: yan servis (PostgreSQL) VARKEN `migrate --noinput` sunucunun kendi ortamiyla (tasinan port/ad dahil)
    calisir. Sunucu ve yan servis durdurulmaz (eskiden `stop` pod'u siliyor, migrate olmayan veritabanina baglaniyordu,
    yeniden deneme bos bir pod kuruyordu); Django yeniden baslamadan yeni semayi gorur, saglik kontrolu yinelenir."""
    run = active_runs[run_id]
    run.pop("app_error", None)  # deneme dongusu bu isareti gorunce kosuyu bitirip /stop cagiriyor
    run["status"] = StatusEnum.INSTALLING
    log(note or "[RETRY] Veritabanı şeması yok (Fix #290/#315/#359): sunucu ve yan servis AYAKTA bırakıldı, `migrate --noinput` "
        "yan servis veritabanında bir kez çalıştırılıyor.")

    def _give_up() -> bool:
        run["app_error"] = "http_500"
        run["status"] = StatusEnum.RUNNING
        return False

    if not await _run_migrate(cmd, svc_work_dir, env, log, timeout_s):
        return _give_up()
    run["status"] = StatusEnum.RUNNING
    healthy, live_port = await _health_with_port_discovery(
        request.port, run_id, _single_service_health_timeout(_health_timeout(stack_info.framework), stack_info.framework), log)
    if healthy:
        request.port = live_port
        run["port"] = live_port
        run["open_scheme"] = await asyncio.to_thread(root_verdict.local_scheme, live_port)  # Fix #895
        run["is_healthy"] = True
        log(f"[SUCCESS] Application is live at {run['open_scheme']}://localhost:{request.port}")
        ProjectMetaManager.record_run_result(
            repo_dir=target_dir, status="SUCCESS", repo_url=request.repo_url,
            recipe={"framework": stack_info.framework, "install_command": stack_info.install_command,
                    "run_command": stack_info.run_command, "port": request.port, "entrypoint": stack_info.entrypoint,
                    "is_standard": stack_info.is_standard, "services": getattr(stack_info, "services", []), "env_vars": {}})
    return True


async def _boxed_django_target(run_id: str, target_dir: Path, svc_work_dir: Path,
                               run_command: Optional[str]) -> tuple[Optional[list[str]], bool]:
    """Fix #687: (ayaktaki kapsayicida kosacak migrate komutu, veritabani bu kosunun mu); kapsayici sorulamazsa (None, False)."""
    from backend.services import django_migrate_retry as retry
    container = getattr(process_runner, "container_name", lambda key: None)(run_id)
    manage = retry.boxed_manage(run_command)
    if not container or not manage:
        return None, False
    shell = ["docker", "exec", container, "sh", "-c"]
    target = None
    for script in (f"{manage} shell -c {shlex.quote(retry.TARGET_PROBE)}", retry.settings_probe(manage)):  # Fix #781
        try:
            probe = await asyncio.to_thread(subprocess.run, [*shell, script], capture_output=True, text=True, encoding="utf-8",
                                            errors="replace", stdin=subprocess.DEVNULL, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return None, False
        target = retry.parse_target(probe.stdout or "")
        if target is not None:
            break
    if target is None:
        return None, False
    names: list[str] = []
    if process_runner.has_sidecar(run_id):
        infra = await asyncio.to_thread(sidecars.infra_for, svc_work_dir, target_dir)
        names = [sidecars.LOOPBACK, "localhost", *sidecars._host_names(infra)]
    return [*shell, f"{manage} migrate --noinput"], retry.is_own_boxed_database(target, names)


async def _try_django_container_migrate(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                        stack_info, log) -> bool:
    """Fix #609: kapsayicidaki Django semasiz (HTTP 500): ayni komut, sunucudan once `migrate --noinput` ile bir kez."""
    from backend.services import django_migrate_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    run = active_runs[run_id]
    cmd = await asyncio.to_thread(django_migrate_retry.container_plan, run, run.get("logs", []), stack_info.run_command)
    if cmd is None:
        return False
    if command_risk.gate([cmd], request.approved_risky):
        run.pop(django_migrate_retry.RETRY_KEY, None)
        return False
    # Fix #781: sorgu saniyeler surer; izleyen taraf isareti gorup /stop cagiriyordu (#480 ile ayni neden)
    error = run.pop("app_error", None)
    inside, own = await _boxed_django_target(run_id, target_dir, svc_work_dir, stack_info.run_command)
    stopped = run.get("status") == StatusEnum.STOPPED
    if error and (stopped or inside and not own):
        run["app_error"] = error
    if stopped:  # sorgu sirasinda durdurulan kosu bastan kurulmaz
        return False
    if inside and not own:
        log("[WARNING] Veritabanı şeması yok ama veritabanının bu koşuya ait olduğu doğrulanamadı; göç çalıştırılmadı (Fix #687).")
        return False
    if inside:
        return await _django_migrate_in_place(
            run_id, request, target_dir, svc_work_dir, stack_info, log, inside, {}, django_migrate_retry.EXEC_MIGRATE_S,
            "[RETRY] Kapsayıcıdaki Django'nun veritabanı şeması yok (Fix #609/#687): `migrate --noinput` aynı kapsayıcının "
            "içinde bir kez çalıştırılıyor; kurulum yinelenmiyor.")
    log("[RETRY] Kapsayıcıdaki Django'nun veritabanı şeması yok (Fix #609): aynı komut, önce `migrate --noinput` ile bir kez yeniden deneniyor.")
    await asyncio.to_thread(process_runner.stop, run_id)
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    framework = _running_framework(request, stack_info)
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({framework})", framework=framework,
                                        working_dir=wd, install_command=None, run_command=cmd, port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_django_migrate_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                    stack_info, log) -> bool:
    """Fix #290: Django `runserver` ayakta, gunlukte `unapplied migration(s)` + `sqlite3.OperationalError: no such table`
    (HTTP 500) imzasi varsa surec durdurulur, `<manage.py> migrate --noinput` bir kez calisir ve ayni komut yeniden
    denenir. migrate basarisizsa yeniden baslatilmaz (False: kosu eskisi gibi biter)."""
    from backend.services import django_migrate_retry
    if str(stack_info.run_command or "").startswith("docker run "):
        return await _try_django_container_migrate(run_id, request, target_dir, svc_work_dir, stack_info, log)
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    run = active_runs[run_id]
    raw = await asyncio.to_thread(django_migrate_retry.plan, run, run.get("logs", []), stack_info.run_command)
    if raw is None:
        return False
    cmd, extra_env = _prepare_python_cmd_and_env(raw, svc_work_dir, target_dir, stack_info.entrypoint, {})
    if command_risk.gate([raw], request.approved_risky):
        run.pop(django_migrate_retry.RETRY_KEY, None)
        return False
    live_env = await _live_sidecar_env(run_id)
    if live_env is not None:
        return await _django_migrate_in_place(run_id, request, target_dir, svc_work_dir, stack_info, log,
                                              cmd, {**extra_env, **live_env})
    # Fix #480: izleyen taraf (deneme dongusu, arayuz) `app_error`u gorunce kosuyu bitirip /stop cagiriyor; isaret migrate
    # SURERKEN duruyordu, kosu yeniden denemeden once kesiliyordu (juntagrico: gunluk bu [RETRY] satirinda bitiyor).
    run.pop("app_error", None)
    run["status"] = StatusEnum.INSTALLING
    await asyncio.to_thread(process_runner.stop, run_id)
    log("[RETRY] SQLite şeması yok (Fix #290): sunucu durduruldu, `migrate --noinput` bir kez çalıştırılıyor.")

    def _migrate_failed() -> bool:
        run["app_error"] = "http_500"
        run["status"] = StatusEnum.FAILED  # sunucu durduruldu; "running" gorunmesin
        return False

    if not await _run_migrate(cmd, svc_work_dir, extra_env, log):
        return _migrate_failed()
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({stack_info.framework})",
                                        framework=stack_info.framework, working_dir=wd, install_command=None,
                                        run_command=stack_info.run_command, port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_prepare_step_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                  stack_info, log) -> bool:
    """Fix #577: uygulama "once `X index` calistir" deyip ciktiysa kendi alt komutu bir kez kosulur, ayni komut yinelenir."""
    from backend.services import prepare_step_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    run = active_runs[run_id]
    raw = await asyncio.to_thread(prepare_step_retry.plan, run, run.get("logs", []), stack_info.run_command)
    if raw is None or command_risk.gate([raw], request.approved_risky):
        return False
    cmd, extra_env = _prepare_python_cmd_and_env(raw, svc_work_dir, target_dir, stack_info.entrypoint, {})
    run["status"] = StatusEnum.INSTALLING
    log(f"[RETRY] Uygulama önce `{raw}` komutunu istiyor (Fix #577): bir kez çalıştırılıyor.")
    try:
        done = await asyncio.to_thread(
            subprocess.run, cmd, cwd=str(svc_work_dir), env={**os.environ, **extra_env}, capture_output=True, text=True,
            encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=prepare_step_retry.TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"[WARNING] `{raw}` tamamlanamadı: {exc}")
        return False
    for line in ((done.stdout or "") + (done.stderr or "")).splitlines()[-15:]:
        log(f"[prepare] {line}")
    if done.returncode != 0 or run.get("status") == StatusEnum.STOPPED:
        log(f"[WARNING] `{raw}` başarısız (çıkış {done.returncode}); yeniden denenmiyor.")
        return False
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({stack_info.framework})",
                                        framework=_running_framework(request, stack_info), working_dir=wd,
                                        install_command=None, run_command=stack_info.run_command, port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_node_missing_build_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                        stack_info, log) -> bool:
    """Fix #862: Node uygulamasi eksik uretim ciktisi icin `Run <arac> build` dediyse o derleme bir kez kosulur, baslatma yinelenir."""
    from functools import partial
    from types import SimpleNamespace
    from backend.services import node_missing_build_retry as rule
    planner = SimpleNamespace(RETRY_KEY=rule.RETRY_KEY, plan_retry=partial(rule.plan_retry, repo_dir=target_dir))
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, planner,
        "[RETRY] Uygulama eksik üretim çıktısı için kendi derleme komutunu söyledi (Fix #862, tek seferlik): o derleme bir kez "
        "çalıştırılıp başlatma yeniden deneniyor; süre ve bellek sınırları aynı.")


async def _try_dockerfile_lib_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                    stack_info, log) -> bool:
    """Fix #581/#921: Dockerfile derlemesi eksik sistem kitapligi ya da kopyalanmamis depo dosyasiyla dustuyse gecici kopyayla
    bir kez yeniden derlenir."""
    from backend.services import dockerfile_lib_retry, dockerfile_missing_copy
    if svc_work_dir.resolve() != target_dir.resolve():
        return False
    svc = {"install_command": stack_info.install_command}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(dockerfile_lib_retry.plan_retry, run, run.get("logs", []), svc, target_dir)
    if plan is not None:
        out, packages = plan
        log(f"[RETRY] Dockerfile derlemesinde sistem kitaplığı eksik (Fix #581): {', '.join(packages)} geçici bir Dockerfile "
            "kopyasında kurulup bir kez yeniden derleniyor (repo dosyasına yazılmaz).")
    else:
        plan = await asyncio.to_thread(dockerfile_missing_copy.plan_retry, run, run.get("logs", []), svc, target_dir)
        if plan is None:
            return False
        out, folders = plan
        log(f"[RETRY] Dockerfile derlemenin istediği depo dosyalarını kopyalamıyor (Fix #921): {', '.join(folders)} geçici bir "
            "Dockerfile kopyasına eklenip bir kez yeniden derleniyor (repo dosyasına yazılmaz).")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({stack_info.framework})",
                                        framework=_running_framework(request, stack_info), working_dir=".",
                                        install_command=out["install_command"], run_command=stack_info.run_command,
                                        port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_readme_source_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                   stack_info, log) -> bool:
    """Fix #922: Dockerfile yolu deponun kendi hatasiyla dustuyse (derleme ya da `exec: X: not found`) README'nin kaynak
    komut dizisi kapsayicida bir kez denenir; port yalniz 127.0.0.1'e baglanir, sure/bellek siniri ayni."""
    from backend.services import readme_source_fallback as rule
    if svc_work_dir.resolve() != target_dir.resolve():
        return False
    svc = {"install_command": stack_info.install_command, "run_command": stack_info.run_command, "port": request.port,
           "framework": stack_info.framework}
    run = active_runs[run_id]
    notes: list[str] = []
    plan = await asyncio.to_thread(rule.plan_retry, run, run.get("logs", []), svc, target_dir, None, notes)
    for note in notes:
        log(f"[FALLBACK] {note}")
    if plan is None or run.get("status") == StatusEnum.STOPPED:
        return False
    out, heading = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(rule.RETRY_KEY, None)
        return False
    log(f"[FALLBACK] README kaynak yolu (#922): {heading}")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=".", install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_published_image_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                     stack_info, log) -> bool:
    """Fix #943: kaynak derlemesi deponun kendi koduyla dustu ve zincirde baska yedek kalmadi -> README'deki, repo sahibine ait
    yayimlanmis imaj SON yedek olarak bir kez denenir (README komutu ham calistirilmaz; 127.0.0.1; sure/bellek/olcut ayni)."""
    from backend.services import local_secret, named_env_retry, published_image_fallback as rule
    if svc_work_dir.resolve() != target_dir.resolve() or not request.repo_url:
        return False
    run = active_runs[run_id]
    svc = {"port": request.port, "framework": stack_info.framework}
    files = await asyncio.to_thread(named_env_retry.sample_env_files, target_dir, svc_work_dir)

    def values(names: list[str]) -> dict[str, str]:  # yalniz yerel atilabilir uretici + deponun kendi compose degerleri
        known = {**rule.database_url(sidecars.infra_services(target_dir)), **sidecars.compose_app_env(target_dir)}
        own = {k: v for k, v in known.items() if k in names}
        return {**local_secret.generate([n for n in names if n not in own], target_dir, files)[0], **own}

    notes: list[str] = []
    plan = await asyncio.to_thread(rule.plan_retry, run, run.get("logs", []), svc, target_dir, rule.owner_of(request.repo_url),
                                   values, notes)
    for note in notes:
        log(f"[FALLBACK] {note}")
    if plan is None or run.get("status") == StatusEnum.STOPPED:
        return False
    out, cand = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(rule.RETRY_KEY, None)
        return False
    log(rule.mark_line(cand["image"]))
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=".", install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    created = await asyncio.to_thread(rule.created, cand["image"])
    log(rule.mark_line(cand["image"], created))  # imaj artik yerelde; tarih docker inspect Created
    return True


async def _try_ruby_ffi_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                             stack_info, log) -> bool:
    """Fix #255: `Could not open library 'libX.so'` (ruby ffi) imzasiyla dusen Ruby KONTEYNERINDE, tablodaki kutuphanenin
    Debian paketi konteyner icinde apt ile kurulup ayni komut bir kez yeniden denenir (ruby_ffi_lib.plan_retry)."""
    from backend.services import ruby_ffi_lib
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(ruby_ffi_lib.plan_retry, run, run.get("logs", []), svc)
    if plan is None:
        return False
    out, pkgs = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(ruby_ffi_lib.RETRY_KEY, None)
        return False
    log(f"[RETRY] ffi kütüphanesi eksik (Fix #255): konteyner içinde {', '.join(pkgs)} kurulup aynı komut bir kez yeniden deneniyor.")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=".", install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_missing_command_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                     stack_info, log) -> bool:
    """Fix #782: kapsayicida olmayan harici komut (f3d) acilisi dusurduyse ayni adli Debian paketi kurulup bir kez yeniden denenir."""
    from backend.services import missing_command
    run = active_runs[run_id]
    svc = {"run_command": stack_info.run_command}
    plan = await asyncio.to_thread(missing_command.plan_retry, run, run.get("logs", []), svc)
    if plan is None or run.get("status") == StatusEnum.STOPPED or command_risk.gate([plan[0]["run_command"]], request.approved_risky):
        return False
    out, name = plan
    source = await asyncio.to_thread(missing_command.repo_evidence, target_dir, name) or "apt paket içeriği"
    log(f"[RETRY] `{name}` komutu kapsayıcıda yok (Fix #782, kanıt: {source}): Debian paketi kurulup aynı komut bir kez yeniden deneniyor.")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({stack_info.framework})",
                                        framework=_running_framework(request, stack_info), working_dir=".", install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_repo_env_file_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                 stack_info, log) -> bool:
    """Fix #441: uygulama eksik ortam degiskeni bildirip cikti; degeri repodaki env dosyasinda/compose'ta varsa o
    dosyanin degerleri surece verilip yeniden denenir (missing_env_retry.plan_retry, en cok MAX_TRIES)."""
    from backend.services import missing_env_retry
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    plan = await asyncio.to_thread(missing_env_retry.plan_retry, run, run.get("logs", []), svc, target_dir, svc_work_dir,
                                   tuple(request.env_vars or {}))
    if plan is None:
        return False
    out, name, source = plan
    if command_risk.gate([out["run_command"]], request.approved_risky):
        return False
    log(f"[RETRY] Uygulama {name} ortam değişkenini bulamadı (Fix #441): değerler repodaki {source} kaynağından sürece "
        "verilip yeniden deneniyor.")
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=wd, install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _rerun_same_command(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path, stack_info,
                              log, planner, message: str) -> bool:
    """`planner.plan_retry` imzayi taniyorsa AYNI komutu kurulumsuz bir kez yeniden calistirir."""
    try:
        wd = svc_work_dir.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        return False
    svc = {"framework": stack_info.framework, "install_command": stack_info.install_command,
           "run_command": stack_info.run_command, "port": request.port, "working_dir": wd}
    run = active_runs[run_id]
    out = await asyncio.to_thread(planner.plan_retry, run, run.get("logs", []), svc)
    if out is None:
        return False
    if command_risk.gate([out["run_command"]], request.approved_risky):
        run.pop(planner.RETRY_KEY, None)
        return False
    log(message)
    retry_req = request.model_copy(deep=True)
    retry_req.local_path, retry_req.custom_run_command, retry_req.custom_install_command = str(target_dir), None, None
    retry_req.services = [ServiceConfig(id="backend", role="backend", name=f"Service ({out['framework']})",
                                        framework=out["framework"], working_dir=wd, install_command=None,
                                        run_command=out["run_command"], port=request.port)]
    run["status"] = StatusEnum.CLONING
    await _execute_pipeline(run_id, retry_req)
    return True


async def _try_next_nudge_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                stack_info, log) -> bool:
    """Fix #256: Next CLI'nin tek seferlik yukseltme onerisiyle (`Retry the same command`) duran komut AYNEN bir kez
    yeniden denenir (next_nudge_retry.plan_retry). Uyari gunlukte kalir; yukseltme calistirilmaz."""
    from backend.services import next_nudge_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, next_nudge_retry,
        "[RETRY] Next.js yükseltme önerisi gösterip durdu (Fix #256, tek seferlik): aynı komut bir kez yeniden deneniyor; "
        "uyarı yukarıda duruyor, yükseltme çalıştırılmıyor.")


async def _try_rejected_host_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                   stack_info, log) -> bool:
    """Fix #799: uygulama eklenen `--host` secenegini tanimiyorsa ayni komut o secenek olmadan (rejected_host_retry)."""
    from backend.services import rejected_host_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, rejected_host_retry,
        "[RETRY] Uygulama `--host` seçeneğini tanımıyor (Fix #799, tek seferlik): komut bu seçenek olmadan yeniden deneniyor.")


async def _try_gradle_memory_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                   stack_info, log) -> bool:
    """Fix #813: Gradle sureci bellekten olduruldu -> ayni komut paralelsiz bir kez (gradle_memory_retry)."""
    from backend.services import gradle_memory_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, gradle_memory_retry,
        "[RETRY] Gradle derlemesi bellek yetmediği için sonlandırıldı (Fix #813, tek seferlik): derlenenler korunarak "
        "paralelsiz sürdürülüyor.")


async def _try_documented_certs_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                      stack_info, log) -> bool:
    """Fix #844: eksik sertifikalar README'deki depo betigiyle kapsayicida uretilir (documented_certs_retry)."""
    from types import SimpleNamespace

    from backend.services import documented_certs_retry
    rule = SimpleNamespace(RETRY_KEY=documented_certs_retry.RETRY_KEY, plan_retry=lambda run, lines, svc:
                           documented_certs_retry.plan_retry(run, lines, svc, target_dir))
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, rule,
        "[RETRY] Uygulama yerel sertifika dosyalarını arıyor (Fix #844, tek seferlik): README'deki betikle kapsayıcıda üretiliyor.")


async def _try_spawn_shim_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                stack_info, log) -> bool:
    """Fix #652: Windows'ta kabuksuz `spawn pnpm ENOENT` -> ayni komut yerelde, node yonlendirmesiyle (spawn_shim_retry)."""
    from backend.services import spawn_shim_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, spawn_shim_retry,
        "[RETRY] Betik paket yöneticisini kabuksuz çağırıyor ve Windows onu bulamıyor (Fix #652, tek seferlik): "
        "aynı komut yerelde yönlendirmeyle yeniden deneniyor; kurulum tekrarlanmıyor.")


async def _try_node_heap_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                               stack_info, log) -> bool:
    """Fix #857: Node kendi yigin sinirinda duserse (node_heap_retry)."""
    from backend.services import node_heap_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, node_heap_retry,
        "[RETRY] Node kendi bellek sınırına ulaştı ve makinede boş bellek var (Fix #857, tek seferlik): sınır artırılıp "
        "aynı komut yeniden deneniyor; kurulum tekrarlanmıyor.")


async def _try_foreground_flag_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                     stack_info, log) -> bool:
    """Fix #855: systemd disinda `--foreground` isteyen sunucu (foreground_flag_retry)."""
    from backend.services import foreground_flag_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, foreground_flag_retry,
        "[RETRY] Uygulama systemd olmadan açılmak için `--foreground` istiyor (Fix #855, tek seferlik): aynı komut bu "
        "seçenekle yeniden deneniyor.")


async def _try_drive_confirm_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                   stack_info, log) -> bool:
    """Fix #849: Google Drive'in buyuk dosya onay sayfasinda dusen indirme (drive_confirm_retry)."""
    from backend.services import drive_confirm_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, drive_confirm_retry,
        "[RETRY] Google Drive büyük dosya için onay sayfası gösterdi ve indirme düştü (Fix #849, tek seferlik): aynı dosya "
        "onaylı adresten indiriliyor. Drive bu boyutta virüs taraması yapmaz.")


async def _try_dated_packages_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                    stack_info, log) -> bool:
    """Fix #877: kurulu paketin icinde surum uyumsuzlugu (dated_packages_retry)."""
    from functools import partial
    from types import SimpleNamespace
    from backend.services import dated_packages_retry as rule
    reinstall = rule.reinstaller(env_manager, svc_work_dir, stack_info.install_command, log, run_id)
    planner = SimpleNamespace(RETRY_KEY=rule.RETRY_KEY, plan_retry=partial(rule.plan_retry, reinstall=reinstall))
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, planner,
        "[RETRY] Uygulama kurulu bir paketin içinde sürüm uyumsuzluğuyla düştü (Fix #877, tek seferlik): yardımcı paketler, "
        "deponun sabitlediği sürümlerin yayın tarihine çekildi; aynı komut yeniden deneniyor.")


async def _try_private_file_mode_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                       stack_info, log) -> bool:
    """Fix #818: uygulama gizli dosyasinin baskalarina kapali olmasini istiyor (private_file_mode_retry)."""
    from functools import partial
    from types import SimpleNamespace
    from backend.services import private_file_mode_retry as rule
    planner = SimpleNamespace(RETRY_KEY=rule.RETRY_KEY, plan_retry=partial(rule.plan_retry, repo_dir=target_dir))
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, planner,
        "[RETRY] Uygulama gizli dosyasını yalnız sahibinin okuyabilmesini istiyor (Fix #818, tek seferlik): dosyanın Windows erişimi "
        "kullanıcıyla sınırlandı ve doğrulandı; aynı komut yeniden deneniyor.")


async def _try_docker_pull_retry(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path,
                                 stack_info, log) -> bool:
    """Fix #409: imaj indirmesi gecici ag hatasiyla kesildi -> ayni komut bir kez (docker_pull_retry.plan_retry)."""
    from backend.services import docker_pull_retry
    return await _rerun_same_command(
        run_id, request, target_dir, svc_work_dir, stack_info, log, docker_pull_retry,
        "[RETRY] Docker imajı indirilirken ya da kapsayıcı beklenirken bağlantı kesildi (Fix #409, #644, tek seferlik): aynı komut yeniden deneniyor; "
        "inen katmanlar korunur.")


async def _retry_after_exit(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path, stack_info,
                            log) -> bool:
    """Hata koduyla cikan tek servis icin tek seferlik yeniden denemeler, sirayla; ilk uyan calisir -> True.

    Fix #408: hem ilk saglik beklemesinde hem de gec (arka plan izlemesi) cikista ayni zincir kullanilir."""
    attempts = (
        _try_spawn_shim_retry,  # Fix #652: kabuksuz spawn('pnpm'); kurulum hazir, konteynerden once yerelde
        _try_container_retry,  # Fix #225+: Windows imzasi -> resmi Linux imaji
        _try_repo_env_file_retry,  # Fix #441: eksik adi tasiyan repo env dosyasinin/compose servisinin degerleriyle
        _try_missing_env_retry,  # Fix #466: depodaki ornek degerle
        _try_hugo_version_retry,  # Fix #251
        _try_go_runtime_retry,  # Fix #283/#284: golang:1.X
        _try_go_app_env_retry,  # Fix #287: config/<local|dev> dizini APP_ENV ile
        _try_rust_build_retry,  # Fix #525/#526
        _try_rust_local_exit_retry,  # Fix #342: port acmadan cikan yerel cargo uygulamasi
        _try_log_dir_retry,  # Fix #254
        _try_prepare_step_retry,  # Fix #577: uygulamanin istedigi kendi alt komutu
        _try_node_missing_build_retry,  # Fix #862: eksik uretim ciktisi icin soylenen `Run <arac> build`
        _try_ruby_ffi_retry,  # Fix #255
        _try_missing_command_retry,  # Fix #782
        _try_next_nudge_retry,  # Fix #256
        _try_rejected_host_retry,  # Fix #799
        _try_gradle_memory_retry,  # Fix #813
        _try_private_file_mode_retry,  # Fix #818
        _try_documented_certs_retry,  # Fix #844
        _try_drive_confirm_retry,  # Fix #849
        _try_foreground_flag_retry,  # Fix #855
        _try_node_heap_retry,  # Fix #857
        _try_dated_packages_retry,  # Fix #877
        _try_docker_pull_retry,  # Fix #409: imaj indirirken gecici ag hatasi
        _try_readme_source_retry,  # Fix #922: Dockerfile yolu deponun hatasiyla dustu -> README kaynak yolu
        _try_published_image_retry,  # Fix #943: zincirin SON halkasi; README'deki yayimlanmis imaj
    )
    for attempt in attempts:
        if await attempt(run_id, request, target_dir, svc_work_dir, stack_info, log):
            return True
    return False


async def _retry_after_crash(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path, stack_info,
                             log) -> bool:
    """Fix #766: uygulama coktu, yalniz yeniden yukleyicisi yasiyor; surec durdurulur ve kosu cikmis gibi yeniden denenir."""
    await asyncio.to_thread(process_runner.stop, run_id)
    return await _retry_after_exit(run_id, request, target_dir, svc_work_dir, stack_info, log)


async def _retry_while_alive(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path, stack_info,
                             log) -> bool:
    """Surec yasiyor ama port acilmadi: bu durumda da guvenle denenebilen kurallar, sirayla; ilk uyan calisir -> True."""
    from backend.services import log_dir_retry, rust_build_retry, windows_container
    args = (run_id, request, target_dir, svc_work_dir, stack_info, log)
    run = active_runs[run_id]
    if await _try_container_web_port_retry(*args):  # Fix #308: gunlukteki http(s) dinleme portu
        return True
    if windows_container.retryable_while_alive(run, run.get("logs", [])) and await _try_container_retry(*args):
        return True  # Fix #462: acilis istisnasi sureci oldurmedi (Django yeniden yukleyicisi)
    if await asyncio.to_thread(rust_build_retry.doomed, run, run.get("logs", [])) and await _try_rust_build_retry(*args):
        return True  # Fix #578: bagimlilik derlenemedi, cargo oteki isleri bitiriyor
    if await _try_missing_env_retry(*args):  # Fix #466: yeniden yukleyici sureci yasatiyor (runserver, uvicorn --reload)
        return True
    if not await asyncio.to_thread(log_dir_retry.retryable_while_alive, run, run.get("logs", []), target_dir):
        return False
    await asyncio.to_thread(process_runner.stop, run_id)  # Fix #278
    return await _try_log_dir_retry(*args)


async def _retry_after_install_failure(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path, stack_info,
                                       log) -> bool:
    """Kurulum/derleme adimi dustu: ilk uyan yeniden deneme calisir -> True."""
    for attempt in (_try_container_retry, _try_rust_build_retry, _try_dockerfile_lib_retry, _try_readme_source_retry,
                    _try_published_image_retry):  # Fix #943: son halka
        if await attempt(run_id, request, target_dir, svc_work_dir, stack_info, log):
            return True
    return False


async def _service_rule_retry(rules, run_id: str, request: RunRequest, target_dir: Path, svc_dir: Path, svc: ServiceConfig,
                              state: dict, lines: list[str], stack_info, log) -> Optional[ServiceConfig]:
    """Fix #600: tek servisli kosunun kural zinciri (`rules`) yalniz bu servise uygulanir; servisin yeni hali ya da None.
    Hicbir servisi baslatmaz ya da durdurmaz; kuralin istedigi kurulum burada calisir."""
    with service_retry.scope(active_runs, run_id, svc, state, lines) as (key, captured):
        await rules(key, service_retry.service_request(request, svc), target_dir, svc_dir,
                    service_retry.stack_view(stack_info, svc), log)
    plan = service_retry.planned(svc, captured)
    if plan is None or active_runs[run_id].get("status") == StatusEnum.STOPPED:
        return None
    moved, install = plan
    if values := state.get(named_env_retry.ENV_KEY):  # Fix #621: uretilen parola kullaniciya durum kaydinda gorunur
        active_runs[run_id][named_env_retry.ENV_KEY] = {**active_runs[run_id].get(named_env_retry.ENV_KEY, {}), **values}
    if install and not await asyncio.to_thread(env_manager.install_dependencies, svc_dir, install, log, run_id):
        return None
    log(f"[RETRY] [{svc.role.upper()}] Fix #600: yalnız bu servis yeniden başlatılıyor; öteki servisler çalışmaya devam ediyor.")
    return moved


async def _service_late_watch(run_id: str, proc_key: str, svc: ServiceConfig, proc, log_start: int, budget_s: float,
                              log) -> tuple[str, int]:
    """Fix #606 (davidefiocco/streamlit-fastapi-model-serving: arka uc modeli port acmadan once indiriyor): tek servisli
    kosunun gec izlemesi (#138) bu servis icin; (sonuc, port). Kosu bu sirada basarili ya da basarisiz isaretlenmez."""
    run, found = active_runs[run_id], [svc.port]
    prefix = f"[{svc.role.upper()} :{svc.port}] "
    view = late_health.ServiceView(run, lambda: service_retry.own_lines(run["logs"][log_start:], prefix, with_sidecars=False))
    log(late_health.late_wait_line(svc.role, svc.port, budget_s))
    outcome = await late_health.watch(
        view, proc_key, proc, svc.port, process_runner.check_health, log, on_healthy=lambda: None, on_failed=log,
        budget_s=budget_s, on_port=found.append,
        discover=lambda: asyncio.to_thread(process_runner.discover_listening_ports, proc_key),
        serves_page=getattr(process_runner, "serves_page", None), spent_s=_running_seconds(proc_key),
        **late_health.answer_hooks(process_runner, proc_key))
    return outcome, found[-1]


async def _service_migrate(run_id: str, proc_key: str, request: RunRequest, target_dir: Path, svc_dir: Path, svc: ServiceConfig,
                           state: dict, lines: list[str], entrypoint: Optional[str], log) -> bool:
    """Fix #600 (#290/#315/#359): cok servisli kosuda semasi olmayan Django arka ucu; `migrate` sunucunun kendi ortamiyla bir
    kez calisir, hicbir servis durmaz. Sema kurulduysa True (saglik kontrolu yinelenir)."""
    from backend.services import django_migrate_retry
    raw = await asyncio.to_thread(django_migrate_retry.plan, state, lines, svc.run_command)
    if raw is None or command_risk.gate([raw], request.approved_risky):
        return False
    cmd, extra_env = _prepare_python_cmd_and_env(raw, svc_dir, target_dir, entrypoint, {})
    live_env = await asyncio.to_thread(process_runner.process_env, proc_key) or {}
    run = active_runs[run_id]
    error = run.pop("app_error", None)  # Fix #480: izleyen taraf bu isareti gorunce kosuyu durduruyor
    log(f"[RETRY] [{svc.role.upper()}] Veritabanı şeması yok (Fix #600): `migrate --noinput` bir kez çalıştırılıyor; servisler açık.")
    if await _run_migrate(cmd, svc_dir, {**extra_env, **live_env}, log):
        return True
    run["app_error"] = error or "http_500"
    return False


async def _quiet_django_migrate(run_id: str, proc_key: str, request: RunRequest, target_dir: Path, svc_dir: Path,
                                run_command: Optional[str], state: dict, lines: list[str], entrypoint: Optional[str], log) -> None:
    """Fix #680: sunucu saglikli ama `unapplied migration(s)` diyor; veritabani bu kosunun pod'uysa `migrate --noinput` sunucunun
    kendi ortamiyla bir kez calisir. Sunucu durmaz; basarisizlik yalniz uyari yazar."""
    from backend.services import django_migrate_retry as retry
    has_sidecar = getattr(process_runner, "has_sidecar", None)
    if not has_sidecar or not has_sidecar(proc_key):
        return
    raw = retry.quiet_plan(state, lines, run_command)
    if raw is None or command_risk.gate([raw], request.approved_risky):
        return
    cmd, extra_env = _prepare_python_cmd_and_env(raw, svc_dir, target_dir, entrypoint, {})
    env = {**os.environ, **extra_env, **(await asyncio.to_thread(process_runner.process_env, proc_key) or {})}
    try:
        probe = await asyncio.to_thread(
            subprocess.run, [*cmd[:-2], "shell", "-c", retry.TARGET_PROBE], cwd=str(svc_dir), env=env, capture_output=True,
            text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"[WARNING] Uygulanmamış göç var, veritabanı adresi okunamadı ({type(exc).__name__}); göç çalıştırılmadı (Fix #680).")
        return
    published = await asyncio.to_thread(sidecars.pod_host_ports, sidecars.pod_name(target_dir))
    if not retry.is_own_database(retry.parse_target(probe.stdout or ""), published):
        log("[WARNING] Uygulanmamış göç var ama veritabanının bu koşunun yan servisi olduğu doğrulanamadı; göç çalıştırılmadı (Fix #680).")
        return
    log("[MIGRATE] Sunucu açık ama veritabanı şeması eksik (Fix #680): `migrate --noinput` yan servis veritabanında bir kez "
        "çalıştırılıyor; sunucu durmuyor.")
    await _run_migrate(cmd, svc_dir, env, log)


def _with_retry_env(run: dict, cmd: list[str], extra_env: dict[str, str], svc_dir: Path, target_dir: Path,
                    port: int) -> tuple[list[str], dict[str, str]]:
    """Yeniden deneme kurallarinin buldugu ortam degerleri (#441, #466) komuta/ortama eklenir; degerler gunluge yazilmaz."""
    from backend.services import missing_env_retry
    if run.get(missing_env_retry.ENV_KEY):
        infra = sidecars.infra_for(svc_dir, target_dir)
        cmd, extra_env = missing_env_retry.apply(run, cmd, extra_env, infra, port)
    return named_env_retry.apply(cmd, extra_env, run.get(named_env_retry.ENV_KEY, {}))


def _health_timeout(framework: str) -> float:
    """Seconds to wait for the port: containers compile/install inside the run step, so they get far longer."""
    if framework.endswith("_docker") or framework == "dockerfile":
        return CONTAINER_HEALTH_TIMEOUT_S
    if framework in ("dotnet", "rust", "java_maven", "java_gradle", "nextjs"):
        return 90.0
    return 40.0


async def _ensure_nuxt_content_sqlite(run_id: str, work_dir: Path, install_command: str, log) -> bool:
    """Fix #259: @nuxt/content v3 bagimliligi var ve better-sqlite3 yoksa, kurulumdan ONCE paket eklenir.
    `nuxt prepare` (postinstall) better-sqlite3 olmadan `process.exit(1)` yapar. Eklenemezse uyari yazilir ve
    normal kurulum eskisi gibi surer. Plan yoksa hicbir sey yapilmaz (False)."""
    from backend.services import node_pm
    first = (install_command or "").strip().split()[:1]
    plan = await asyncio.to_thread(node_pm.nuxt_content_sqlite_plan, work_dir, first[0] if first else "")
    if not plan:
        return False
    log(f"[RULE] @nuxt/content v3 bagimliligi var, {plan['package']} yok: kurulumdan once ekleniyor (`{plan['command']}`). "
        f"{plan['package']} derleme betigi bu pakete ozel izinlidir. / @nuxt/content v3 needs {plan['package']}.")
    ok = await asyncio.to_thread(env_manager.install_dependencies, work_dir, plan["command"], log, run_id)
    if not ok and plan["fallback"] != plan["command"]:
        log(f"[WARNING] `{plan['command']}` basarisiz; izin bayragi olmadan deneniyor: `{plan['fallback']}`.")
        ok = await asyncio.to_thread(env_manager.install_dependencies, work_dir, plan["fallback"], log, run_id)
    if not ok:
        log(f"[WARNING] {plan['package']} eklenemedi; normal kurulum eskisi gibi deneniyor (hata sürebilir).")
    return ok


def _single_service_health_timeout(base: float, svc_framework: str) -> float:
    """Fix #258: tek servis konteyner komutuysa (Windows yeniden denemesi dahil) kurulum konteynerin icinde surer;
    istek tek serviste algilanan yerel catiyi (node: 40 sn) birakir, bekleme servisin kendi cati ile belirlenir.
    Konteyner olmayan servislerde `base` aynen doner."""
    if svc_framework.endswith("_docker") or svc_framework == "dockerfile":
        return max(base, CONTAINER_HEALTH_TIMEOUT_S)
    return base


async def _attach_frontend(run_id: str, request: RunRequest, target_dir: Path, svc_work_dir: Path, log) -> bool:
    """Fix #555: arka uc saglikli, kok 404 -> ayri klasordeki web arayuzu `<kosu>:frontend` anahtariyla eklenir."""
    from backend.services import companion_frontend, documented_entry
    key = f"{run_id}:frontend"
    launched: list[int] = []

    def announce() -> None:  # Fix #740
        log(f"{companion_frontend.UI_WAIT_MARKER} (en çok {int(companion_frontend.UI_HEALTH_S)} sn).")

    async def install(ui_dir: Path, command: str) -> bool:
        log(f"[FRONTEND] $ {command}")
        return await asyncio.to_thread(env_manager.install_dependencies, ui_dir, command, log, run_id)

    async def launch(ui, extra_env: dict[str, str]) -> None:
        await asyncio.to_thread(process_runner.free_port, ui.port, log)
        cmd, env = _prepare_python_cmd_and_env(ui.run, ui.path, target_dir, None, extra_env)
        log(f"[FRONTEND] $ {' '.join(cmd)}")
        launched.append(ui.port)
        process_runner.start(key, cmd, ui.path, log_cb=lambda line: log(f"[FRONTEND :{ui.port}] {line}"), extra_env=env)

    async def wait(ui) -> tuple[bool, int]:
        announce()
        return await _health_with_port_discovery(ui.port, key, companion_frontend.UI_HEALTH_S, log, companion_frontend.UI_IDLE_S)

    def stopped() -> bool:
        return active_runs.get(run_id, {}).get("status") in (None, StatusEnum.STOPPED, StatusEnum.FAILED)

    published = next((p for s in active_runs[run_id].get("services") or [] if (p := (s.get("extra_ports") or {}).get("ui"))), None)
    if published:  # Fix #559: arayuz ayni kapsayicida, kendi portunda
        announce()
        if await _wait_port(published, run_id, companion_frontend.UI_HEALTH_S, log, None, companion_frontend.UI_IDLE_S):
            active_runs[run_id].update(open_port=published, ports=[request.port, published])
            log(f"[UI] Web arayüzü hazır: http://localhost:{published}")
            return True
        log(f"[UYARI] Kapsayıcıdaki arayüz :{published} portunda yanıt vermedi; yalnız arka uç açık.")
        return False
    opened = await companion_frontend.attach(
        active_runs[run_id], target_dir, svc_work_dir, request.port, request.approved_risky,
        companion_frontend.Tools(detector.analyze, install, launch, wait, stopped, log, detector.analyze_root_package))
    if not opened:
        opened = await _build_spa_in_project(run_id, request, target_dir, log, stopped)  # Fix #560
    if not opened and (page := await documented_entry.open_path(target_dir, request.port)):  # Fix #558
        active_runs[run_id]["open_path"] = page
        log(f"[UI] Kök adres 404; README'deki arayüz adresi: http://localhost:{request.port}{page}")
    if launched:
        active_runs[run_id].pop("app_error", None)  # arayuzun hatasi arka ucun kaydina yazilmaz
        if not opened:
            await asyncio.to_thread(process_runner.stop, key)
    return opened


async def _build_spa_in_project(run_id: str, request: RunRequest, target_dir: Path, log, stopped) -> bool:
    """Fix #560: ASP.NET projesinin icindeki SPA'yi derler; kok adres artik 404 degilse True."""
    from backend.services import command_risk, companion_frontend, spa_in_project
    services = active_runs[run_id].get("services") or []
    run_command = str(services[0].get("run_command") or "") if services else ""
    spa = await asyncio.to_thread(spa_in_project.plan, target_dir, run_command, env_manager.repo_commit_date(target_dir))
    if spa is None or not await companion_frontend.root_is_missing(request.port):
        return False
    if command_risk.gate(spa.commands, request.approved_risky):
        log(f"[UYARI] '{spa.rel}' arayüzünün derleme komutu onay gerektiriyor; yalnız arka uç açık.")
        return False
    log(f"[UI] Kök adres 404 veriyor; '{spa.rel}' içindeki arayüz derlenmemiş (wwwroot boş), derleniyor.")
    for command in spa.commands:
        log(f"[FRONTEND] $ {command}")
        if stopped() or not await asyncio.to_thread(env_manager.install_dependencies, spa.path, command, log, run_id):
            log("[UYARI] Arayüz derlenemedi; yalnız arka uç açık.")
            return False
    return not await companion_frontend.root_is_missing(request.port)


def _build_only_services(request: RunRequest, stack_info) -> list[ServiceConfig]:
    """Fix #339: role="build" servisleri (calistirilmaz, yalniz kurulum + derleme). Istekteki liste varsa o, yoksa algilayici."""
    src = request.services or [ServiceConfig(**s) for s in (getattr(stack_info, "services", None) or [])]
    return [s for s in src if s.enabled and s.role == "build" and not s.run_command and s.build_command]


async def _run_build_services(run_id: str, builds: list[ServiceConfig], target_dir: Path, request: RunRequest,
                              log: Callable[[str], None]) -> bool:
    """Fix #339: her derleme servisi icin `install_command`, sonra `build_command` (servis dizininde). Hata -> FAILED, False."""
    active_runs[run_id]["status"] = StatusEnum.INSTALLING
    for svc in builds:
        svc_dir = recipes.safe_service_dir(target_dir, svc.working_dir) or target_dir
        for label, cmd in (("Installing", svc.install_command), ("Building", svc.build_command)):
            if not (cmd and cmd.strip()):
                continue
            log(f"--> Step 3 [BUILD]: {label} frontend in '{svc.working_dir or '.'}' (served by the backend): $ {cmd}")
            ok = await asyncio.to_thread(env_manager.install_dependencies, svc_dir, cmd, log, run_id)
            if not ok:
                log(f"[ERROR] Frontend {label.lower()} failed for {svc.name}!")
                active_runs[run_id]["status"] = StatusEnum.FAILED
                ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)
                return False
    return True


def _running_seconds(run_key: str) -> float:
    """Fix #840: surecin baslangicindan beri gecen sure (sn); bilinmiyorsa 0."""
    return getattr(process_runner, "running_seconds", lambda key: 0.0)(run_key)


async def _wait_port(port: int, run_id: str, timeout: float, log: Callable[[str], None], server_error,
                     idle_s: Optional[float] = None) -> bool:
    """Portu `timeout` sn bekler; kapsayicida derleme ilerliyorsa bekleme uzar (services/build_progress.py).
    `idle_s` (Fix #691): kisa sureli arayuz beklemesi de uzar, son derleme izi en cok bu kadar eskiyse."""
    async def check(seconds: float) -> bool:
        return await process_runner.check_health(port, timeout_seconds=seconds, run_id=run_id)

    run = active_runs.get(run_id.split(":", 1)[0])
    if run is None or (timeout < CONTAINER_HEALTH_TIMEOUT_S and idle_s is None):
        return await check(timeout)

    def alive() -> bool:
        proc = getattr(process_runner, "_processes", {}).get(run_id)
        return (run.get("status") not in (StatusEnum.STOPPED, StatusEnum.FAILED)
                and not (proc is not None and proc.poll() is not None)
                and not (server_error and server_error(run_id)))

    options = {} if idle_s is None else {"idle_s": idle_s}
    progress = build_progress.BuildProgress(lambda: list(run.get("logs") or []), port, **options)
    # Fix #574/#575; ek arayuzde gunluk arka ucundur, onun karari arayuzu bitirmez
    settled = None
    if idle_s is None:
        single = len(run.get("services") or []) <= 1
        settled = early_verdict.watcher(run) if single else early_verdict.service_watcher(run, port)  # Fix #766
    container = getattr(process_runner, "container_name", lambda key: None)(run_id)

    async def installing() -> bool:  # Fix #682
        from backend.services import container_install
        return container is not None and await asyncio.to_thread(container_install.probe, container)

    return await build_progress.wait_healthy(check, progress, timeout, alive, log, settled=settled, installing=installing)


async def _health_with_port_discovery(
    port: int, run_id: str, timeout: float, log: Callable[[str], None], idle_s: Optional[float] = None
) -> tuple[bool, int]:
    """Port yaniti + (Fix #467) Streamlit'te betigin istisnasiz calistiginin dogrulanmasi."""
    healthy, live_port = await _port_health_with_discovery(port, run_id, timeout, log, idle_s)
    script_failed = getattr(process_runner, "script_failed", None)  # sahte calistiricilarda olmayabilir
    if not healthy or script_failed is None or not await script_failed(live_port, run_id):
        return healthy, live_port
    log(f"[ERROR] Streamlit :{live_port} portunda yanıt veriyor ama uygulama betiği hata atıyor (script-health-check: "
        "error; yukarıdaki günlüğe bakın). / Streamlit answers but the app script raises an exception.")
    base_id = run_id.split(":", 1)[0]
    if base_id in active_runs:
        active_runs[base_id]["app_error"] = "script_error"
    return False, live_port


async def _port_health_with_discovery(
    port: int, run_id: str, timeout: float, log: Callable[[str], None], idle_s: Optional[float] = None
) -> tuple[bool, int]:
    """Health-check the requested port; if the app bound a different one (hardcoded :8080 etc.), find and use it."""
    server_error = getattr(process_runner, "server_error", None)  # sahte calistiricilarda olmayabilir
    if await _wait_port(port, run_id, timeout, log, server_error, idle_s):
        return True, port
    if server_error and server_error(run_id):  # Fix #131: port dogru, uygulama hata veriyor; port aramasi gereksiz
        said = getattr(process_runner, "error_page_reason", lambda key: "")(run_id)
        if said:
            log(error_page.log_line(500, said))  # Fix #839
        log(f"[ERROR] Sunucu :{port} portunda ayakta ama isteklere HTTP 500 dönüyor: uygulama hatası "
            f"(eksik veritabanı/şema, ulaşılamayan servis vb.; yukarıdaki günlüğe bakın). / The server is up on "
            f":{port} but answers HTTP 500: application error.")
        base_id = run_id.split(":", 1)[0]  # cok servisli calistirmada anahtar "<run_id>:<servis>"
        if base_id in active_runs:
            active_runs[base_id]["app_error"] = "http_500"
        return False, port
    found = await asyncio.to_thread(process_runner.discover_listening_ports, run_id)
    run = active_runs.get(run_id.split(":", 1)[0]) or {}
    adoption = port_adoption.Adoption(port, lambda: run.get("logs") or [], getattr(process_runner, "serves_page", None))  # Fix #663
    candidates = adoption.ordered(found)
    if candidates and adoption.requested_announced():
        return await process_runner.check_health(port, timeout_seconds=port_adoption.RECHECK_S, run_id=run_id), port
    for alt in candidates:
        if await process_runner.check_health(alt, timeout_seconds=4.0, run_id=run_id) and await adoption.settle(alt):
            log(f"[PORT] App ignored requested port :{port} and is listening on :{alt}; using it.")
            return True, alt
    return False, port


def _backend_down_behind_frontend(outcomes: list[tuple[str, bool]]) -> bool:
    """Fix #323: (rol, saglikli) listesi. On yuz + arka uc koşusunda hicbir arka uc servisi yanit vermediyse True.
    Yalniz on yuzlu ya da arka ucu saglikli (en az biri) kosularda False; basari olcutu yalniz sikilasir."""
    backends = [ok for role, ok in outcomes if role == "backend"]
    has_frontend = any(role == "frontend" for role, _ in outcomes)
    return has_frontend and bool(backends) and not any(backends)


async def _broken_page(outcomes: list[tuple], log: Callable[[str], None]) -> bool:
    """Fix #779: (servis, saglikli, surec anahtari); arka uc olmayan bir servisin koku kalici 5xx ise True."""
    last = getattr(process_runner, "last_status", None)  # sahte calistiricilarda olmayabilir
    for svc, status in root_verdict.suspects(outcomes, last) if last else []:
        if code := await asyncio.to_thread(root_verdict.lasting_error, svc.port, status):
            log(root_verdict.error_line(svc.port, code))
            return True
    return False


def _extra_ports(services) -> list[int]:
    return [p for s in services for p in (getattr(s, "extra_ports", None) or {}).values()]


def _warn_backstage_ports(ports: list[int], log) -> None:
    """Backstage portlari sabit: doluysa --port ile kacilamaz, kullaniciya acik uyari ver."""
    busy = [p for p in ports if process_runner.inspect_port(p).get("in_use")]
    if busy:
        log(f"[WARNING] Backstage sabit {'/'.join(map(str, ports))} portlarini kullanir, bu portlari bosaltin "
            f"(dolu: {', '.join(map(str, busy))}).")


def _refuse_outside_repo(run_id: str, raw, target_dir: Path, request: RunRequest, log) -> None:
    """Fix #56: calisma klasoru repo disinda; servis baslatilmaz, Turkce hata durum kaydina yazilir."""
    msg = path_guard.refusal_message(raw)
    log(f"[ERROR] {msg}. Servis başlatılmadı.")
    active_runs[run_id]["error"] = msg
    active_runs[run_id]["status"] = StatusEnum.FAILED
    ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)


def _refuse_unsafe_command(run_id: str, msg: str, target_dir: Optional[Path], request: RunRequest, log) -> None:
    """Fix #57: guvenilmeyen komut kabuga ulasmadan reddedildi; Turkce hata durum kaydina yazilir."""
    log(f"[ERROR] {msg}" + ("" if msg.endswith(".") else ". Komut çalıştırılmadı."))
    active_runs[run_id]["error"] = msg
    active_runs[run_id]["status"] = StatusEnum.FAILED
    if target_dir and target_dir.exists():
        ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)


async def _run_desktop_pipeline(
    run_id: str,
    request: RunRequest,
    target_dir: Path,
    svc_work_dir: Path,
    stack_info,
    log: Callable[[str], None],
) -> bool:
    """Build and launch a native/Electron/Tauri desktop app. Returns False to fall back to out-of-scope."""
    plan = desktop_runner.select_desktop_plan(svc_work_dir)
    if plan is None and not request.custom_run_command and not stack_info.run_command:
        return False

    active_runs[run_id]["framework"] = "desktop"
    active_runs[run_id]["is_desktop"] = True
    active_runs[run_id]["desktop_window_found"] = False

    custom_install = (request.custom_install_command or "").strip()
    custom_run = (request.custom_run_command or "").strip()

    # Fix #57: derleme ve calistirma komutlarinda kabuk metakarakterlerine izin verilmez
    plan_cmds: list[str] = []
    if custom_install:
        plan_cmds.append(custom_install)
    elif plan:
        plan_cmds.extend(" ".join(c) for c in plan.build_commands)
    if custom_run:
        plan_cmds.append(custom_run)
    elif plan and plan.run_command:
        plan_cmds.append(" ".join(plan.run_command))
    bad = next((b for b in map(shell_metachars, plan_cmds) if b), None)
    if bad:
        _refuse_unsafe_command(run_id, shell_refusal_message(bad), target_dir, request, log)
        return True

    if plan and not custom_install:
        tc_ok, tc_hint = await asyncio.to_thread(desktop_runner.validate_plan_toolchain, plan)
        if not tc_ok:
            msg = tc_hint or "Eksik masaüstü derleme araç zinciri."
            log(f"[ERROR] {msg}")
            active_runs[run_id]["error"] = msg
            active_runs[run_id]["status"] = StatusEnum.FAILED
            ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)
            return True

    build_started_ts = time.time()
    build_cmds: list[list[str]] = []
    if custom_install:
        build_cmds = [
            [t.strip('"') for t in shlex.split(custom_install, posix=False)]
            if '"' in custom_install
            else custom_install.split()
        ]
    elif plan:
        build_cmds = desktop_runner.prepare_build_commands(plan)

    work_dir = plan.working_dir if plan else svc_work_dir
    if build_cmds:
        log("--> Step 3: Building desktop application...")
        active_runs[run_id]["status"] = StatusEnum.INSTALLING
        for bcmd in build_cmds:
            if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
                return True
            cmd_str = " ".join(f'"{t}"' if " " in t else t for t in bcmd)
            log(f"$ {cmd_str}")
            ok = await asyncio.to_thread(env_manager.install_dependencies, work_dir, cmd_str, log, run_id)
            if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
                return True
            if not ok:
                msg = f"Masaüstü derleme/kurulum adımı başarısız oldu: {cmd_str}"
                log(f"[ERROR] {msg}")
                active_runs[run_id]["error"] = msg
                active_runs[run_id]["status"] = StatusEnum.FAILED
                ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)
                return True
    else:
        log("--> Step 3: Skipping desktop build step.")

    if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
        return True

    log("--> Step 4: Launching desktop application...")
    active_runs[run_id]["status"] = StatusEnum.RUNNING

    launch_cmd: Optional[list[str]] = None
    if request.custom_run_command:
        raw_cmd = request.custom_run_command.strip()
        launch_cmd = shlex.split(raw_cmd) if '"' in raw_cmd else raw_cmd.split()
    elif stack_info.run_command:
        raw_cmd = stack_info.run_command.strip()
        launch_cmd = shlex.split(raw_cmd) if '"' in raw_cmd else raw_cmd.split()
    elif plan and plan.needs_exe_discovery:
        exe_path = await asyncio.to_thread(desktop_runner.find_newest_executable, work_dir, build_started_ts)
        if not exe_path:
            msg = "Derleme sonrası çalıştırılabilir .exe dosyası bulunamadı."
            log(f"[ERROR] {msg}")
            active_runs[run_id]["error"] = msg
            active_runs[run_id]["status"] = StatusEnum.FAILED
            ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)
            return True
        launch_cmd = [str(exe_path)]
    elif plan and plan.run_command:
        launch_cmd = desktop_runner.resolve_node_cmd(list(plan.run_command))

    if not launch_cmd:
        return False

    injected_env = _sync_env_vars_to_files([target_dir, work_dir], request.env_vars or {}, log_cb=log, repo_root=target_dir)
    log(f"$ {' '.join(launch_cmd)}")
    proc = process_runner.start(run_id, launch_cmd, work_dir, log_cb=log, extra_env=injected_env)
    active_runs[run_id]["pid"] = proc.pid
    active_runs[run_id]["executable"] = Path(launch_cmd[0]).name if launch_cmd else None

    log("--> Performing desktop process health check...")
    healthy, window_found = await desktop_runner.check_desktop_health(
        proc,
        wait_seconds=2.0,
        descendant_fn=getattr(process_runner, "_descendant_pids", None),
    )
    active_runs[run_id]["is_healthy"] = healthy
    active_runs[run_id]["desktop_window_found"] = window_found
    if healthy:
        win_note = " (pencere algılandı)" if window_found else ""
        log(f"[SUCCESS] Desktop application is running in its own window (PID: {proc.pid}){win_note}.")
        ProjectMetaManager.record_run_result(
            repo_dir=target_dir,
            status="SUCCESS",
            recipe={
                "framework": "desktop",
                "install_command": " ".join(build_cmds[0]) if len(build_cmds) == 1 else None,
                "run_command": " ".join(launch_cmd),
                "port": request.port,
                "entrypoint": stack_info.entrypoint,
                "is_standard": True,
                "services": [],
                "env_vars": injected_env,
            },
            repo_url=request.repo_url,
        )
    else:
        active_runs[run_id]["status"] = StatusEnum.FAILED
        msg = f"Desktop application exited unexpectedly (Exit code: {proc.returncode})."
        log(f"[ERROR] {msg}")
        active_runs[run_id]["error"] = msg
        ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)
    return True


def _own_address_port(target_dir: Path, port: int, run_id: str, log: Optional[Callable[[str], None]] = None) -> int:
    """Fix #901: depo kendi adresini sabit bir yerel porta kuruyorsa (development.rb) o port bossa ana makine portu o olur."""
    others = {r.get("port") for rid, r in active_runs.items()
              if rid != run_id and r.get("status") not in (StatusEnum.STOPPED, StatusEnum.FAILED)}
    return own_address_port.choose(target_dir, port, lambda p: process_runner.inspect_port(p)["in_use"], others, log)


async def _in_phase(ph: "phase_marks.PhaseClock", name: str, coro):
    """Fix #918: bir eszamanli cagrinin suresini `[PHASE]` isaretiyle sarar; sonucu ve istisnayi degistirmez."""
    ph.start(name)
    try:
        return await coro
    finally:
        ph.end(name)


def _install_phase(install_command: Optional[str]) -> str:
    """Fix #918: kurulum komutu `docker build/compose` ise imaj derlemesi, degilse bagimlilik kurulumu (yeni asama degil, ad)."""
    words = str(install_command or "").split()
    return "image_build" if words[:1] == ["docker"] and any(w in ("build", "buildx") for w in words[1:3]) else "install"


async def _execute_pipeline(run_id: str, request: RunRequest):
    """
    ANA ÇALIŞTIRMA BORU HATTI (4 Basit Adım):
    1. Repoyu Hazırla (Git Clone veya Yerel Dizin)
    2. Projeyi Tanı (FastAPI / Flask / Django / Node / HTML)
    3. Bağımlılıkları Yükle (Sanal Ortam .venv + pip install)
    4. Uygulamayı Başlat ve Port Sağlık Kontrolü Yap
    """
    if service_retry.capture(run_id, request):  # Fix #600: cok servisli kosuda yalniz o servis yeniden baslatilir
        return

    def log(msg: str):
        broadcast_log(run_id, msg)

    ph = phase_marks.PhaseClock(active_runs[run_id], run_id)  # Fix #918: yalniz olcum

    try:
        # ==========================================
        # 1. ADIM: PROJEYİ HAZIRLA
        # ==========================================
        log("--> Step 1: Preparing repository...")
        # Git clone uzun sürebileceği için sunucuyu dondurmamak adına thread'de çalıştırıyoruz
        ph.start("clone")
        target_dir = await asyncio.to_thread(repo_manager.prepare_repo, request, run_id)
        ph.end("clone")
        active_runs[run_id]["target_dir"] = target_dir
        log(f"Repository ready: {target_dir}")
        missing_submodules = ProjectMetaManager.get_meta(target_dir).get("missing_submodules")  # Fix #440
        if missing_submodules:
            log(f"[UYARI] Alt modüller indirilemedi (silinmiş ya da özel depo), onlarsız devam ediliyor: {', '.join(missing_submodules)}")

        # ==========================================
        # 2. ADIM: TEKNOLOJİYİ TESPİT ET
        # ==========================================
        log("--> Step 2: Analyzing technology stack...")
        ph.start("analyze")
        request.port = await asyncio.to_thread(_own_address_port, target_dir, request.port, run_id, log)  # Fix #901
        active_runs[run_id]["port"] = request.port
        stack_info = detector.analyze(target_dir, port=request.port)
        active_runs[run_id]["framework"] = stack_info.framework
        log(f"Detected framework: {stack_info.framework} (Standard Mode: {stack_info.is_standard})")

        ai_reqs = getattr(stack_info, "ai_requirements", None) or {}
        if ai_reqs.get("ollama_models"):
            for m in ai_reqs["ollama_models"]:
                if m.get("is_primary") or not m.get("installed"):
                    status_tag = "INSTALLED" if m.get("installed") else f"MISSING -> Run: {m.get('pull_command')}"
                    log(f"[AI Detection] Ollama Model ({m.get('role', 'llm').upper()}): {m.get('name')} [{status_tag}]")
            if ai_reqs.get("missing_pull_command"):
                log(f"[AI Detection] Required model install command: {ai_reqs['missing_pull_command']}")

        # Eğer proje standart kurallarımıza uymuyorsa Yapay Zeka Planlayıcı devreye girer
        if not stack_info.is_standard or request.mode == ExecutionMode.DEEP_AI:
            log("[AI Planner] Autonomous analysis engine engaged...")
            ai_stack_info, decision_logs = ai_planner.plan(target_dir, port=request.port)
            for dlog in decision_logs:
                log(dlog)
            stack_info = ai_stack_info
            active_runs[run_id]["framework"] = stack_info.framework
            # Fix #57: AI planlayici komutlari onay kartindan gecmez; kabuk metakarakteri iceren komut calismaz
            ai_cmds = [] if request.custom_run_command else [stack_info.run_command]
            if request.custom_install_command is None:
                ai_cmds.append(stack_info.install_command)
            if not request.services and not request.custom_run_command:
                ai_cmds += [c for s in (getattr(stack_info, "services", None) or [])
                            for c in (s.get("install_command"), s.get("run_command"))]
            bad = next((b for b in map(shell_metachars, ai_cmds) if b), None)
            if bad:
                _refuse_unsafe_command(run_id, shell_refusal_message(bad), target_dir, request, log)
                return

        ph.end("analyze")
        # Kullanıcı tespit pop-up'ında komutları özelleştirdiyse uygula
        if request.custom_run_command:
            stack_info.run_command = request.custom_run_command
            log(f"Custom run command applied: {request.custom_run_command}")
        if request.custom_install_command is not None:
            stack_info.install_command = request.custom_install_command
            log(f"Custom install command applied: {request.custom_install_command}")

        enabled_services = [s for s in (request.services or []) if s.enabled and s.run_command]
        if not enabled_services and not request.custom_run_command and getattr(stack_info, "services", None):
            enabled_services = [
                ServiceConfig(**s)
                for s in stack_info.services
                if s.get("enabled", True) and s.get("run_command")
            ]
        # Fix #55/#56: repo kokunun disina cikan working_dir'li servis calistirilmaz. Fix #56: kaynak ne olursa
        # olsun (/run govdesi, tarif, algilayici, AI planlayici) hat kapali hata verir, baska komuta dusmez.
        refused = [s for s in enabled_services if recipes.safe_service_dir(target_dir, s.working_dir) is None]
        if refused:
            for s in refused:
                log(f"[ERROR] Güvenlik: tarif yolu reddedildi ({s.working_dir}); {s.name} servisi başlatılmadı.")
            _refuse_outside_repo(run_id, refused[0].working_dir, target_dir, request, log)
            return
        # Fix #339: derleme-yalniz servisler (Vite outDir arka uc paketine derleniyor); sunucu degil, once bir kez calisir
        build_services = _build_only_services(request, stack_info)
        # Riskli komut kapisi: algilayici/README/tarif kaynakli komutlar da onaysiz calismaz.
        if enabled_services:
            effective = [c for s in enabled_services for c in (s.install_command, s.run_command)]
            effective += [c for s in build_services for c in (s.install_command, s.build_command)]
        else:
            effective = [stack_info.install_command, stack_info.run_command]
        need = command_risk.gate(effective, request.approved_risky)
        if need:
            active_runs[run_id]["approval"] = {"risks": need["risks"], "fingerprint": need["fingerprint"]}
            _refuse_unsafe_command(run_id, need["message"], target_dir, request, log)
            return

        for folder in [recipes.safe_service_dir(target_dir, s.working_dir) for s in enabled_services] or [target_dir]:
            await asyncio.to_thread(go_copied_package.prepare, target_dir, folder or target_dir, log)  # Fix #690

        if build_services and not await _run_build_services(run_id, build_services, target_dir, request, log):
            return

        def _prepare_dotnet_cmd_and_env(
            cmd_list: list[str],
            install_cmd: Optional[str],
            svc_port: int,
            extra_env: dict[str, str],
            all_services: Optional[list] = None
        ) -> list[str]:
            if not cmd_list or cmd_list[0].lower() not in ("dotnet", "dotnet.exe"):
                return cmd_list
            out_cmd = list(cmd_list)
            if len(out_cmd) >= 2 and out_cmd[1].lower() == "run":
                if "--no-launch-profile" not in out_cmd:
                    out_cmd.insert(2, "--no-launch-profile")
                if install_cmd and "build" in install_cmd.lower() and "--no-build" not in out_cmd:
                    out_cmd.insert(2, "--no-build")
                if "--urls" not in out_cmd and not any(t.startswith("--urls=") for t in out_cmd):
                    out_cmd.extend(["--urls", f"http://0.0.0.0:{svc_port}"])

            extra_env.setdefault("ASPNETCORE_ENVIRONMENT", "Development")
            extra_env.setdefault("DOTNET_ENVIRONMENT", "Development")
            extra_env.setdefault("DOTNET_ROLL_FORWARD", "LatestMajor")
            extra_env.setdefault("DOTNET_CLI_TELEMETRY_OPTOUT", "1")
            extra_env.setdefault("DOTNET_NOLOGO", "1")
            extra_env.setdefault("ASPNETCORE_URLS", f"http://0.0.0.0:{svc_port}")
            extra_env.setdefault("UseOnlyInMemoryDatabase", "true")

            if all_services:
                fe_svc = next((s for s in all_services if getattr(s, "role", "") == "frontend"), None)
                be_svc = next((s for s in all_services if getattr(s, "role", "") == "backend"), None)
                web_p = fe_svc.port if fe_svc else svc_port
                api_p = be_svc.port if be_svc else svc_port
                extra_env.setdefault("baseUrls__webBase", f"http://localhost:{web_p}/")
                extra_env.setdefault("baseUrls__apiBase", f"http://localhost:{api_p}/api/")
            else:
                extra_env.setdefault("baseUrls__webBase", f"http://localhost:{svc_port}/")
                extra_env.setdefault("baseUrls__apiBase", f"http://localhost:{svc_port}/api/")
            return out_cmd

        # Multi-service execution path when multiple tiers are configured
        if len(enabled_services) > 1:
            active_runs[run_id]["ports"] = [s.port for s in enabled_services]
            active_runs[run_id]["services"] = [s.model_dump() for s in enabled_services]
            active_runs[run_id]["status"] = StatusEnum.INSTALLING
            retry_state: dict[str, dict] = {}  # Fix #600: servis kimligi -> kurallarin deneme kaydi ve buldugu ortam
            wanted_ports = {s.id: s.port for s in enabled_services}  # `svc.port` acilan gercek porta guncellenir
            launched_at: dict[str, int] = {}  # servisin son baslatmasinin gunlukteki yeri
            pod = shared_pod.SharedPod()  # Fix #607
            launched_time: dict[str, float] = {}  # Fix #606: gec izlemenin ust siniri son baslatmadan sayilir

            for idx, svc in enumerate(enabled_services):
                if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
                    return
                svc_dir = recipes.safe_service_dir(target_dir, svc.working_dir) or target_dir
                if not svc_dir.exists():
                    svc_dir = target_dir

                if svc.install_command and svc.install_command.strip():
                    log(f"--> Step 3 [{svc.role.upper()}]: Installing dependencies in '{svc.working_dir or '.'}'...")
                    first_tok = svc.install_command.strip().split()[0].lower()
                    if first_tok in ("pip", "python"):
                        ph.start("install")
                        await asyncio.to_thread(env_manager.create_venv, svc_dir, log, run_id)
                        ph.end("install")
                    log(f"[{svc.role.upper()}] $ {svc.install_command}")
                    log_start = len(active_runs[run_id]["logs"])
                    ph.start(_install_phase(svc.install_command))
                    ok = await asyncio.to_thread(
                        env_manager.install_dependencies, svc_dir, svc.install_command, log, run_id
                    )
                    ph.end(_install_phase(svc.install_command))
                    if not ok:
                        moved = await _in_phase(ph, "retry", _service_container_retry(  # Fix #461
                            run_id, request, target_dir, svc, active_runs[run_id]["logs"][log_start:], log))
                        moved = moved or await _in_phase(ph, "retry", _service_rule_retry(  # Fix #600
                            _retry_after_install_failure, run_id, request, target_dir, svc_dir, svc,
                            retry_state.setdefault(svc.id, {}), active_runs[run_id]["logs"][log_start:], stack_info, log))
                        if moved is not None:
                            enabled_services[idx] = moved
                            continue
                        log(f"[ERROR] Dependency installation failed for {svc.name} ({svc.role.upper()})!")
                        # Fix #84: single environmental hint (disk -> OOM) + FAILED record, as in single-service
                        from backend.services.oom_classify import pick_install_hint
                        _env_hint = pick_install_hint(active_runs[run_id]["logs"][-40:])
                        if _env_hint:
                            log(f"[HINT] {_env_hint}")
                        active_runs[run_id]["status"] = StatusEnum.FAILED
                        ProjectMetaManager.record_run_result(
                            repo_dir=target_dir,
                            status="FAILED",
                            repo_url=request.repo_url
                        )
                        return

            if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
                return

            all_svc_dirs = [target_dir] + [recipes.safe_service_dir(target_dir, s.working_dir) or target_dir
                                          for s in enabled_services]
            injected_env = _sync_env_vars_to_files(all_svc_dirs, request.env_vars or {}, log_cb=log,
                                                   repo_root=target_dir)

            active_runs[run_id]["status"] = StatusEnum.RUNNING
            spawned_procs = []

            def _proc_key(idx: int, svc: ServiceConfig) -> str:
                return run_id if idx == 0 else f"{run_id}:{svc.id}"

            async def _launch_service(idx: int, svc: ServiceConfig) -> tuple:
                svc_dir = recipes.safe_service_dir(target_dir, svc.working_dir) or target_dir
                if not svc_dir.exists():
                    svc_dir = target_dir

                proc_key = _proc_key(idx, svc)
                if pod.owner == proc_key:
                    pod.reset()  # pod sahibiyle birlikte durdu; yeniden kurulacak
                if svc.port not in pod.app_hosts:  # Fix #607: portu bizim pod'umuz yayimliyorsa bosaltmak pod'u kaldirirdi
                    await asyncio.to_thread(process_runner.free_port, svc.port, log)
                prefix = f"[{svc.role.upper()} :{svc.port}] "
                cmd, svc_extra_env = _prepare_python_cmd_and_env(
                    svc.run_command, svc_dir, target_dir, stack_info.entrypoint, injected_env
                )
                cmd = _prepare_dotnet_cmd_and_env(cmd, svc.install_command, svc.port, svc_extra_env, enabled_services)
                launched_at[svc.id] = len(active_runs[run_id]["logs"])
                log(f"--> Step 4 [{svc.role.upper()} :{svc.port}]: Launching $ {' '.join(cmd)}")
                cmd, svc_extra_env = _with_retry_env(  # Fix #600
                    retry_state.get(svc.id, {}), cmd, svc_extra_env, svc_dir, target_dir, svc.port)
                backend = next((s for s in enabled_services if s.role == "backend"), None)
                if svc.role == "frontend" and backend is not None:  # Fix #603
                    links = await asyncio.to_thread(service_links.frontend_env, svc_dir, target_dir, backend.port,
                                                    svc_extra_env, cmd[:1] != ["docker"])
                    if links:
                        cmd, svc_extra_env = named_env_retry.apply(cmd, svc_extra_env, links)
                        log(f"[UI] Arayüze arka uç adresi verildi (Fix #603, :{backend.port}): {', '.join(links)}")
                if cmd and cmd[0] == "docker":
                    await asyncio.to_thread(env_manager.ensure_docker_daemon, log)
                if idx == 0 or svc.role != "frontend":
                    pre_sidecar_cmd = cmd
                    others = [shared_pod.member(_proc_key(i, s), recipes.safe_service_dir(target_dir, s.working_dir) or target_dir,
                                                s.run_command)
                              for i, s in enumerate(enabled_services) if i != idx and s.role != "frontend"]
                    ph.start("sidecar")
                    cmd = await _start_sidecars_if_needed(cmd, proc_key, svc_dir, target_dir, log, companions=False,
                                                          explicit_env=svc_extra_env, retry_run=retry_state.get(svc.id, {}),
                                                          pod=pod, others=others)
                    ph.end("sidecar")
                    ph.start("prepare")
                    await _django_makemigrations_step(svc.run_command, pre_sidecar_cmd, cmd, svc_dir, target_dir,
                                                      stack_info.entrypoint, svc_extra_env, request.approved_risky, log)
                    await _schema_step(pod.owner or proc_key, svc.run_command, svc_dir, target_dir, stack_info.entrypoint, svc_extra_env,
                                       request.approved_risky, log, server_cmd=cmd)
                    await _ef_step(pod.owner or proc_key, svc.run_command, target_dir, svc_extra_env,
                                   request.approved_risky, log)
                    ph.end("prepare")

                launched_time[svc.id] = time.monotonic()
                ph.start("launch")
                proc = process_runner.start(
                    proc_key,
                    cmd,
                    svc_dir,
                    log_cb=lambda m, pfx=prefix: log(f"{pfx}{m}"),
                    extra_env=svc_extra_env
                )
                ph.end("launch")
                return svc, proc, proc_key

            for idx, svc in enumerate(enabled_services):
                spawned_procs.append(await _launch_service(idx, svc))

            log("--> Performing multi-service port health checks...")
            ph.start("health")
            any_healthy = False
            all_healthy = True
            svc_health: list[tuple] = []
            page_health: list[tuple] = []  # Fix #779
            for idx, (svc, proc, proc_key) in enumerate(spawned_procs):
                hc_timeout = max(_health_timeout(svc.framework), _health_timeout(stack_info.framework))
                h, live_port = await _health_with_port_discovery(svc.port, proc_key, hc_timeout, log)
                crashed = False  # Fix #766: uygulama coktu, yeniden yukleyicisi yasiyor
                for _ in range(service_retry.MAX_ROUNDS):
                    # baska port: uygulama degil, dev sunucusunun HMR ucu olabilir (yalniz #461 bakar)
                    if (h and live_port == svc.port) or active_runs[run_id].get("status") == StatusEnum.STOPPED:
                        break
                    svc_dir = recipes.safe_service_dir(target_dir, svc.working_dir) or target_dir
                    state = retry_state.setdefault(svc.id, {})
                    own = service_retry.own_lines(active_runs[run_id]["logs"][launched_at[svc.id]:],
                                                  f"[{svc.role.upper()} :{svc.port}] ", with_sidecars=idx == 0 or proc_key == pod.owner)
                    moved = await _in_phase(ph, "retry", _service_container_retry(run_id, request, target_dir, svc, own, log))
                    if moved is None and not h:  # Fix #600
                        server_error = getattr(process_runner, "server_error", None)
                        failing = proc.poll() is None and server_error and server_error(proc_key)
                        if failing and str(svc.run_command or "").startswith("docker run "):  # Fix #609
                            error = active_runs[run_id].pop("app_error", None)  # Fix #781
                            moved = await _in_phase(ph, "retry", _service_rule_retry(
                                _try_django_container_migrate, run_id, request, target_dir, svc_dir, svc, state, own, stack_info, log))
                            if moved is None:
                                active_runs[run_id]["app_error"] = error or "http_500"
                                break
                        elif failing:
                            if not await _in_phase(ph, "retry", _service_migrate(
                                    run_id, proc_key, request, target_dir, svc_dir, svc, state, own, stack_info.entrypoint, log)):
                                break
                            h, live_port = await _health_with_port_discovery(
                                svc.port, proc_key, _health_timeout(svc.framework), log)
                            continue
                        if moved is None and proc.poll() == 0 and not late_health.ended_with_exception(own):  # Fix #592
                            break
                        moved = moved or await _in_phase(ph, "retry", _service_rule_retry(
                            _retry_after_crash if crashed else _retry_while_alive if proc.poll() is None else _retry_after_exit,
                            run_id, request, target_dir, svc_dir, svc, state, own, stack_info, log))
                    if moved is None:
                        budget = (launched_time[svc.id] + max(hc_timeout, _health_timeout(svc.framework))
                                  + late_health.LATE_HEALTH_S - time.monotonic())
                        if h or crashed or proc.poll() is not None or active_runs[run_id].get("app_error") or budget <= 0:
                            break
                        # Fix #606: surec yasiyor, port henuz acilmadi (model indirme, uzun kurulum)
                        outcome, live_port = await _service_late_watch(
                            run_id, proc_key, svc, proc, launched_at[svc.id], budget, log)
                        h = outcome == "healthy"
                        crashed = outcome == "crashed"
                        if crashed or outcome in ("exited", "exited0"):
                            continue  # gec dusus de ayni kural zincirinden gecer
                        break
                    # Fix #461: yalniz bu servisin sureci durur, otekiler calisir
                    active_runs[run_id].pop("app_error", None)  # durdurmadan once: izleyen taraf isareti gorunce kosuyu bitirir (#480)
                    await asyncio.to_thread(process_runner.stop, proc_key, False)
                    svc, crashed = moved, False
                    enabled_services[idx] = moved
                    partners = set(pod.partners) if pod.owner == proc_key else set()
                    _, proc, proc_key = await _launch_service(idx, svc)
                    for later in range(idx + 1, len(spawned_procs)):  # Fix #607: pod yenilendi, ortaklar yeni adresle baslar
                        if spawned_procs[later][2] in partners:
                            log(f"[SIDECAR] {enabled_services[later].name}: yan servisler yenilendiği için yeniden başlatılıyor (Fix #607)")
                            await asyncio.to_thread(process_runner.stop, spawned_procs[later][2], False)
                            spawned_procs[later] = await _launch_service(later, enabled_services[later])
                    h, live_port = await _health_with_port_discovery(
                        svc.port, proc_key, _health_timeout(svc.framework), log)
                if h:  # Fix #680
                    prefix = f"[{svc.role.upper()} :{svc.port}] "
                    await _quiet_django_migrate(
                        run_id, proc_key, request, target_dir, recipes.safe_service_dir(target_dir, svc.working_dir) or target_dir,
                        svc.run_command, retry_state.setdefault(svc.id, {}),
                        service_retry.own_lines(active_runs[run_id]["logs"][launched_at[svc.id]:], prefix, with_sidecars=False),
                        stack_info.entrypoint, log)
                svc_health.append((svc, h))
                page_health.append((svc, h, proc_key))
                if h:
                    svc.port = live_port
                    any_healthy = True
                    log(f"[SUCCESS] {svc.name} ({svc.role.upper()}) is live at http://localhost:{svc.port}")
                else:
                    all_healthy = False
                    log(f"[ERROR] {svc.name} ({svc.role.upper()}) failed to respond on port :{svc.port}.")
            ph.end("health")
            active_runs[run_id]["services"] = [s.model_dump() for s in enabled_services]
            if active_runs[run_id].get("status") == StatusEnum.STOPPED:  # Fix #606: beklerken durduruldu; sonuc yazilmaz
                return

            if _backend_down_behind_frontend([(s.role, h) for s, h in svc_health]):
                # Fix #323: arka uc cikti ya da hic dinlemedi; yalniz on yuz dev sunucusunun (ya da HMR portunun) yaniti basari degil
                any_healthy = False
                log("[ERROR] Backend service exited or never listened; a frontend dev server answering alone is not "
                    "a success. / Arka uç çıktı ya da hiç dinlemedi; yalnız ön yüzün yanıtı başarı sayılmaz.")
            if any_healthy and await _broken_page(page_health, log):  # Fix #779
                any_healthy = False
                if active_runs[run_id].get("status") == StatusEnum.STOPPED:
                    return
            active_runs[run_id]["is_healthy"] = any_healthy
            live = {s.role: s for s, ok in reversed(svc_health) if ok}
            if any_healthy and "backend" in live and "frontend" in live:  # Fix #603
                ui = live["frontend"]
                await service_links.connect(
                    recipes.safe_service_dir(target_dir, ui.working_dir) or target_dir, target_dir, ui.port,
                    wanted_ports.get(live["backend"].id, live["backend"].port), live["backend"].port,
                    {s.port for s in enabled_services},
                    lambda: active_runs.get(run_id, {}).get("status") in (None, StatusEnum.STOPPED, StatusEnum.FAILED), log)
            if all_healthy:
                primary_port = enabled_services[0].port
                log(f"[SUCCESS] All {len(enabled_services)} service tiers are live!")
                ProjectMetaManager.record_run_result(
                    repo_dir=target_dir,
                    status="SUCCESS",
                    recipe={
                        "framework": stack_info.framework,
                        "install_command": enabled_services[0].install_command,
                        "run_command": enabled_services[0].run_command,
                        "port": primary_port,
                        "entrypoint": stack_info.entrypoint,
                        "is_standard": stack_info.is_standard,
                        "services": [s.model_dump() for s in enabled_services],
                        "env_vars": injected_env
                    },
                    repo_url=request.repo_url
                )
                log("[INFO] Multi-service execution blueprint saved to 'My Repos' profile.")
            elif not any_healthy:
                active_runs[run_id]["status"] = StatusEnum.FAILED
            return

        # Single-service adjustments if 1 service was passed in request.services
        svc_work_dir = target_dir
        single_svc_fw = ""
        if len(enabled_services) == 1:
            only_svc = enabled_services[0]
            single_svc_fw = str(only_svc.framework or "")
            stack_info.install_command = only_svc.install_command
            stack_info.run_command = only_svc.run_command
            request.port = only_svc.port
            active_runs[run_id]["port"] = only_svc.port
            active_runs[run_id]["services"] = [only_svc.model_dump()]
            cand_dir = recipes.safe_service_dir(target_dir, only_svc.working_dir)
            if cand_dir and cand_dir.exists():
                svc_work_dir = cand_dir
        elif stack_info.framework == "dotnet" and stack_info.entrypoint:
            # Fix #56: entrypoint algilayici/AI planlayici ciktisi; calisma klasoru olmadan once repo icinde olmali
            ep_file = path_guard.resolve_inside(target_dir, stack_info.entrypoint, strict_names=False)
            if ep_file is None:
                _refuse_outside_repo(run_id, stack_info.entrypoint, target_dir, request, log)
                return
            if ep_file.exists() and ep_file.is_file():
                svc_work_dir = ep_file.parent

        if stack_info.framework == "desktop":
            if await _run_desktop_pipeline(run_id, request, target_dir, svc_work_dir, stack_info, log):
                return

        # ==========================================
        # 3. ADIM: SANAL ORTAM & BAĞIMLILIKLAR (.venv)
        # ==========================================
        if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
            return

        if (stack_info.install_command and "django" in str(single_svc_fw or stack_info.framework).lower()
                and not str(single_svc_fw or stack_info.framework).endswith("_docker")
                and await asyncio.to_thread(geodjango_direct.skip_host_attempt, svc_work_dir)
                and await _in_phase(ph, "retry", _try_container_retry(run_id, request, target_dir, svc_work_dir, stack_info, log,
                                                                      _windows_container.GEO_SIGNATURE))):
            return  # Fix #911: GeoDjango + ana makinede GDAL yok; ana makine kurulumu denenmedi

        if stack_info.install_command:
            log("--> Step 3: Preparing virtual environment and installing dependencies...")
            active_runs[run_id]["status"] = StatusEnum.INSTALLING
            
            first_tok = stack_info.install_command.strip().split()[0].lower()
            if first_tok in ("pip", "python"):
                ph.start("install")
                await asyncio.to_thread(env_manager.create_venv, svc_work_dir, log, run_id)
                ph.end("install")
                if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
                    return

            ph.start(_install_phase(stack_info.install_command))
            provision_tool_config_from_template(target_dir, log)  # Fix #266: wrangler yapilandirmasi sablondan (kurulumdan once)
            await _ensure_nuxt_content_sqlite(run_id, svc_work_dir, stack_info.install_command, log)
            if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
                return
            log(f"$ {stack_info.install_command}")
            
            success = await asyncio.to_thread(env_manager.install_dependencies, svc_work_dir, stack_info.install_command, log, run_id)
            ph.end(_install_phase(stack_info.install_command))
            if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
                return
            if not success:
                log("[ERROR] Dependency installation failed!")
                # Fix #84: disk before OOM (Fix #53); a single [HINT]
                from backend.services.oom_classify import pick_install_hint
                _env_hint = pick_install_hint(active_runs[run_id]["logs"][-40:])
                if _env_hint:
                    log(f"[HINT] {_env_hint}")
                if await _in_phase(ph, "retry", _retry_after_install_failure(
                        run_id, request, target_dir, svc_work_dir, stack_info, log)):
                    return
                active_runs[run_id]["status"] = StatusEnum.FAILED
                ProjectMetaManager.record_run_result(
                    repo_dir=target_dir,
                    status="FAILED",
                    repo_url=request.repo_url
                )
                return
        else:
            log("--> Step 3: Skipping dependency installation (No requirements specified).")

        # ==========================================
        # 4. ADIM: UYGULAMAYI BAŞLAT VE PORTU DİNLE
        # ==========================================
        if active_runs.get(run_id, {}).get("status") == StatusEnum.STOPPED:
            return
        log(f"--> Step 4: Launching application (Port: {request.port})...")
        active_runs[run_id]["status"] = StatusEnum.RUNNING

        if not stack_info.run_command:
            reason = OUT_OF_SCOPE_REASONS.get(stack_info.framework)
            if reason:
                detail = stack_info.detected_files[0] if stack_info.detected_files else ""
                msg = f"{reason} ({detail})" if detail else reason
                log(f"[ERROR] {msg}")
                log("[ERROR] No executable launch command found.")
            else:
                msg = "No executable launch command found."
                log(f"[ERROR] {msg}")
            active_runs[run_id]["error"] = msg
            active_runs[run_id]["status"] = StatusEnum.FAILED
            ProjectMetaManager.record_run_result(
                repo_dir=target_dir,
                status="FAILED",
                repo_url=request.repo_url
            )
            return

        if stack_info.framework == "backstage":
            await asyncio.to_thread(_warn_backstage_ports, [request.port, *_extra_ports(enabled_services)], log)
        await asyncio.to_thread(process_runner.free_port, request.port, log)
        injected_env = _sync_env_vars_to_files([target_dir, svc_work_dir], request.env_vars or {}, log_cb=log,
                                               repo_root=target_dir)
        cmd, svc_extra_env = _prepare_python_cmd_and_env(
            stack_info.run_command, svc_work_dir, target_dir, stack_info.entrypoint, injected_env
        )
        cmd = _prepare_dotnet_cmd_and_env(cmd, stack_info.install_command, request.port, svc_extra_env)
        log(f"$ {' '.join(cmd)}")
        if cmd and cmd[0] == "docker" and not await asyncio.to_thread(env_manager.ensure_docker_daemon, log):
            err_lines = [line for line in active_runs[run_id]["logs"] if "[ERROR]" in line]
            last_err = err_lines[-1].replace("[ERROR]", "", 1).strip() if err_lines else ""
            active_runs[run_id]["error"] = last_err or "Ortamsal: Docker motoru çalışmıyor."
            active_runs[run_id]["status"] = StatusEnum.FAILED
            ProjectMetaManager.record_run_result(
                repo_dir=target_dir,
                status="FAILED",
                repo_url=request.repo_url
            )
            return
        cmd, svc_extra_env = _with_retry_env(active_runs[run_id], cmd, svc_extra_env, svc_work_dir, target_dir, request.port)
        from backend.services import env_schema_own, own_address  # Fix #863: uygulamanin kendi dogrulama semasinin istedigi yerel degerler
        if own_env := await asyncio.to_thread(env_schema_own.values, target_dir, {**svc_extra_env, **(request.env_vars or {})}):
            cmd, svc_extra_env = named_env_retry.apply(cmd, svc_extra_env, own_env)
            log(f"[ENV] Uygulamanın kendi ortam şeması bu değerleri istiyor; yerelde üretildi/türetildi (Fix #863): {', '.join(own_env)}")
        if domains := own_address.moved_domains([svc_work_dir, target_dir], request.port, request.env_vars or {}):
            cmd, svc_extra_env = named_env_retry.apply(cmd, {**svc_extra_env, **domains}, domains)
            log(f"[ENV] Uygulamanın kendi adresi bu koşunun adresine çevrildi (Fix #890, #900): {', '.join(domains)}")
        pre_sidecar_cmd = cmd
        ph.start("sidecar")
        cmd = await _start_sidecars_if_needed(cmd, run_id, svc_work_dir, target_dir, log, explicit_env=svc_extra_env)
        ph.end("sidecar")
        ph.start("prepare")
        await _django_makemigrations_step(stack_info.run_command, pre_sidecar_cmd, cmd, svc_work_dir, target_dir,
                                          stack_info.entrypoint, svc_extra_env, request.approved_risky, log)
        await _schema_step(run_id, stack_info.run_command, svc_work_dir, target_dir, stack_info.entrypoint, svc_extra_env,
                           request.approved_risky, log, server_cmd=cmd)
        await _ef_step(run_id, stack_info.run_command, target_dir, svc_extra_env, request.approved_risky, log)
        ph.end("prepare")
        ph.start("launch")
        proc = process_runner.start(
            run_id,
            cmd,
            svc_work_dir,
            log_cb=log,
            extra_env=svc_extra_env
        )
        ph.end("launch")

        # Uygulama gerçekten ayağa kalktı mı? Hedef porta HTTP isteği atarak test ediyoruz
        log("--> Performing port health check...")
        hc_timeout = _health_timeout(stack_info.framework)
        hc_timeout = _single_service_health_timeout(hc_timeout, single_svc_fw)
        ph.start("health")
        healthy, live_port = await _health_with_port_discovery(request.port, run_id, hc_timeout, log)
        ph.end("health")
        def _adopt_port(port: int) -> None:
            request.port = port
            active_runs[run_id]["port"] = active_runs[run_id]["open_port"] = port

        if healthy and live_port != request.port:
            _adopt_port(live_port)

        async def _finish_healthy() -> None:
            await _quiet_django_migrate(run_id, run_id, request, target_dir, svc_work_dir, stack_info.run_command,
                                        active_runs[run_id], active_runs[run_id]["logs"], stack_info.entrypoint, log)  # Fix #680
            if active_runs[run_id].get("status") == StatusEnum.STOPPED:
                return
            await _attach_frontend(run_id, request, target_dir, svc_work_dir, log)  # Fix #555
            scheme = await asyncio.to_thread(root_verdict.local_scheme, request.port)  # Fix #895
            _record_success(scheme)

        def _record_success(scheme: str) -> None:
            active_runs[run_id]["open_scheme"] = scheme
            active_runs[run_id]["is_healthy"] = True
            log(f"[SUCCESS] Application is live at {scheme}://localhost:{request.port}")
            if stack_info.framework != "generic_http":
                ProjectMetaManager.record_run_result(
                    repo_dir=target_dir,
                    status="SUCCESS",
                    recipe={
                        "framework": stack_info.framework,
                        "install_command": stack_info.install_command,
                        "run_command": stack_info.run_command,
                        "port": request.port,
                        "entrypoint": stack_info.entrypoint,
                        "is_standard": stack_info.is_standard,
                        "services": [s.model_dump() for s in enabled_services] if enabled_services else getattr(stack_info, "services", []),
                        "env_vars": injected_env
                    },
                    repo_url=request.repo_url
                )
                log("[INFO] Execution instructions automatically saved to 'My Repos' profile.")

        if healthy:
            await _finish_healthy()
        elif proc.poll() is not None and proc.returncode != 0:
            log(f"[ERROR] Application process exited unexpectedly (Exit code: {proc.returncode}).")
            # Precedence disk (Fix #84) -> OOM (Fix #53) -> usage (Fix #34): exactly one hint is logged.
            from backend.services.oom_classify import pick_exit_hint
            _hint = pick_exit_hint(active_runs[run_id]["logs"][-40:], proc.returncode)
            if _hint:
                log(f"[HINT] {_hint}")
            if len(enabled_services) <= 1 and await _in_phase(ph, "retry", _retry_after_exit(
                    run_id, request, target_dir, svc_work_dir, stack_info, log)):
                return  # yeniden denemenin sonucu o cagrida yazildi
            active_runs[run_id]["status"] = StatusEnum.FAILED
            ProjectMetaManager.record_run_result(
                repo_dir=target_dir,
                status="FAILED",
                repo_url=request.repo_url
            )
        elif (active_runs[run_id].get("app_error") == "http_500" and proc.poll() is None and len(enabled_services) <= 1
              and await _in_phase(ph, "retry", _try_django_migrate_retry(run_id, request, target_dir, svc_work_dir, stack_info, log))):
            return  # Fix #290: Django SQLite semasi yok -> migrate + tek yeniden deneme sonucu o cagrida yazildi
        elif not active_runs[run_id].get("app_error"):
            # Fix #278: surec hayatta ama sunucu kurulmadi (Django: `django-main-thread` log hatasiyla oldu, otomatik
            # yeniden yukleyici surucuyu yasatir) -> #254 imzasi ayni; surec durdurulup tek yeniden deneme yapilir
            if proc.poll() is None and await _in_phase(ph, "retry", _retry_while_alive(
                    run_id, request, target_dir, svc_work_dir, stack_info, log)):
                return
            log(f"{late_health.SPAWNED_MARKER}: http://localhost:{request.port}")

            async def _late_watch() -> None:
                # Fix #138: port acilinca basari, surec olunce/izleyici cokunce basarisizlik arka planda kaydedilir
                async def _late_migrate() -> bool:  # Fix #800: yalniz yerel Django + Runner'in PostgreSQL yan servisi
                    if len(enabled_services) > 1 or str(stack_info.run_command or "").startswith("docker run "):
                        return False
                    if await _live_sidecar_env(run_id) is None:
                        return False
                    return await _try_django_migrate_retry(run_id, request, target_dir, svc_work_dir, stack_info, log)

                outcome = await late_health.watch(
                    active_runs[run_id], run_id, proc, request.port, process_runner.check_health, log,
                    on_healthy=lambda: None, on_failed=log, on_port=_adopt_port, on_server_error=_late_migrate,
                    discover=lambda: asyncio.to_thread(process_runner.discover_listening_ports, run_id),
                    serves_page=getattr(process_runner, "serves_page", None), spent_s=_running_seconds(run_id),
                    **late_health.answer_hooks(process_runner, run_id))
                if outcome == "healthy":
                    await _finish_healthy()
                if outcome not in ("exited", "exited0", "crashed"):
                    return
                # Fix #408: uzun derleme zinciri ilk beklemeden sonra da dusebilir; yeniden denemeler burada da gecerli
                failed = outcome == "exited" or (  # Fix #592: hata verip 0 koduyla kapanan sunucu (hypercorn)
                    outcome == "exited0" and late_health.ended_with_exception(active_runs[run_id].get("logs")))
                rules = _retry_after_crash if outcome == "crashed" else _retry_after_exit if failed else None  # Fix #766
                if rules and len(enabled_services) <= 1 and await rules(
                        run_id, request, target_dir, svc_work_dir, stack_info, log):
                    return
                active_runs[run_id]["status"] = StatusEnum.FAILED
                ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)

            late_health.start(_late_watch())

    except UnsafeShimArgsError as e:
        # Fix #57: Fix #46 reddi (kurulum ya da baslatma) Turkce hata olarak durum kaydina ulasir
        _refuse_unsafe_command(run_id, str(e), active_runs[run_id].get("target_dir"), request, log)
    except PortBusyError as e:
        await asyncio.to_thread(process_runner.stop, run_id)  # cok servisli kosuda once acilan servisler kalmasin
        log(f"[ERROR] {e}")
        active_runs[run_id]["error"] = str(e)
        active_runs[run_id]["status"] = StatusEnum.FAILED
        ProjectMetaManager.record_run_result(repo_dir=target_dir, status="FAILED", repo_url=request.repo_url)
    except Exception as e:
        log(f"[ERROR] Critical Error: {str(e)}")
        active_runs[run_id]["status"] = StatusEnum.FAILED
        if 'target_dir' in locals() and target_dir and target_dir.exists():
            ProjectMetaManager.record_run_result(
                repo_dir=target_dir,
                status="FAILED",
                repo_url=request.repo_url
            )
    finally:
        ph.close_all()  # Fix #918: erken donus ya da istisnada acik kalan asamalar kapanir

@router.post("/stop/{run_id}")
def stop_run(run_id: str):
    if run_id in active_runs:
        active_runs[run_id]["status"] = StatusEnum.STOPPED
        t_dir = active_runs[run_id].get("target_dir")
        if t_dir and getattr(t_dir, "exists", lambda: False)():
            ProjectMetaManager.record_run_result(t_dir, status="STOPPED")
    env_stopped = env_manager.stop(run_id)
    proc_stopped = process_runner.stop(run_id)
    used = getattr(process_runner, "cache_volumes", {})
    if used.pop(run_id, None):  # Fix #762: suren oteki kosularin birimleri kalir
        from backend.services import build_volumes
        ended = (StatusEnum.STOPPED, StatusEnum.FAILED)
        build_volumes.discard({name for key, names in used.items() for name in names
                               if active_runs.get(key, {}).get("status") not in ended})
    return {"stopped": env_stopped or proc_stopped}

@router.get("/status/{run_id}")
def get_status(run_id: str):
    if run_id not in active_runs:
        raise HTTPException(status_code=404, detail="Run not found")
    return active_runs[run_id]
