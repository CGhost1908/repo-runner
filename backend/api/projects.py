"""Ayarlar, sistem ozeti ve kayitli projeler uclari."""
import os
import shutil
import stat
import sys
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException
from backend.models import StatusEnum
from backend.services.project_meta import ProjectMetaManager
from backend.api.routes import active_runs, detector, process_runner, recipe_store, settings
from backend.services import recipes
from backend.services.recipes import RecipeStoreError

router = APIRouter(prefix="/api")

# Settings store
user_settings_state = {
    "ollama_url": "http://localhost:11434",
    "openai_key": "",
    "gemini_key": "",
    "default_ai_engine": "ollama",
    "default_port": 8000,
    "alt_ports": [8000, 8001, 8002, 3000],
    "preferred_env": "venv",
    "workspace_dir": str(settings.workspace_dir)
}

@router.get("/settings")
def get_user_settings():
    return user_settings_state

@router.post("/settings")
def update_user_settings(new_settings: dict):
    user_settings_state.update(new_settings)
    return {"status": "saved", "settings": user_settings_state}

@router.get("/system/stats")
def get_system_stats():
    total_runs = len(active_runs)
    running_count = sum(1 for r in active_runs.values() if r.get("status") == StatusEnum.RUNNING)
    healthy_count = sum(1 for r in active_runs.values() if r.get("is_healthy"))

    workspace_projects = []
    if settings.workspace_dir.exists():
        workspace_projects = [f.name for f in settings.workspace_dir.iterdir() if f.is_dir()]

    return {
        "total_runs": total_runs,
        "running_now": running_count,
        "healthy_now": healthy_count,
        "saved_projects_count": len(workspace_projects),
        "python_version": sys.version.split()[0],
        "workspace_dir": str(settings.workspace_dir),
        "ai_engine": user_settings_state["default_ai_engine"]
    }

@router.get("/projects")
def list_projects(sort_by: str = "recent", status: Optional[str] = None):
    projects = []
    if settings.workspace_dir.exists():
        for d in settings.workspace_dir.iterdir():
            if not d.is_dir() or d.name.startswith("det_"):
                continue

            meta = ProjectMetaManager.get_meta(d)
            recipe = meta.get("saved_recipe") or {}
            framework = meta.get("framework") or recipe.get("framework")
            if not framework or framework in ("generic_http", "unknown"):
                try:
                    stack = detector.analyze(d, port=8000)
                    if stack.framework != "unknown":
                        framework = stack.framework
                        meta["framework"] = framework
                        if recipe.get("framework") in ("generic_http", "unknown"):
                            meta["saved_recipe"] = None
                        ProjectMetaManager.save_meta(d, meta)
                    elif not framework:
                        framework = "generic_python"
                except Exception:
                    framework = framework or "generic_python"

            proj_item = {
                "id": d.name,
                "name": meta.get("repo_name") or d.name,
                "owner": meta.get("repo_owner") or "Local",
                "repo_url": meta.get("repo_url") or "",
                "path": d.as_posix(),
                "framework": framework,
                "is_standard": meta.get("is_standard", True),
                "has_dockerfile": (d / "Dockerfile").exists(),
                "created_at": meta.get("created_at", d.stat().st_mtime),
                "last_run_at": meta.get("last_run_at", 0),
                "last_run_status": meta.get("last_run_status", "NEVER_RUN"),
                "saved_recipe": meta.get("saved_recipe")
            }

            if status and status != "all":
                if proj_item["last_run_status"].upper() != status.upper():
                    continue

            projects.append(proj_item)

    # Sorting
    if sort_by == "name_asc":
        projects.sort(key=lambda x: (x["name"] or "").lower())
    elif sort_by == "name_desc":
        projects.sort(key=lambda x: (x["name"] or "").lower(), reverse=True)
    elif sort_by == "status":
        order = {"SUCCESS": 1, "RUNNING": 2, "NEVER_RUN": 3, "STOPPED": 4, "FAILED": 5}
        projects.sort(key=lambda x: order.get(x["last_run_status"], 99))
    elif sort_by == "created":
        projects.sort(key=lambda x: x["created_at"] or 0, reverse=True)
    else:  # recent
        projects.sort(key=lambda x: (x["last_run_at"] or 0, x["created_at"] or 0), reverse=True)

    return projects

def _project_dir(project_name: str) -> Path:
    root = settings.workspace_dir.resolve()
    target = (settings.workspace_dir / project_name).resolve()
    # ".." ya da mutlak yol workspace disina cikmasin: yalniz dogrudan alt klasor kabul edilir.
    if target.parent != root:
        raise HTTPException(status_code=400, detail="Invalid project name")
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail="Project not found")
    return target


@router.post("/recipes/publish/{project_name}")
def publish_recipe(project_name: str):
    """Basarili calismanin tarifini merkezi depoya paylasir (yalniz kullanici isteyince; env degerleri gitmez)."""
    target = _project_dir(project_name)
    meta = ProjectMetaManager.get_meta(target)
    recipe = meta.get("saved_recipe")
    if meta.get("last_run_status") != "SUCCESS" or not recipe:
        raise HTTPException(status_code=409, detail="Paylaşmak için önce başarılı bir çalıştırma gerekli")
    name, owner, _ = ProjectMetaManager.parse_repo_info(meta.get("repo_url") or "", local_dir=target)
    if not meta.get("repo_url") or not owner or owner == "Local":
        raise HTTPException(status_code=409, detail="Yalnız GitHub reposu olan projelerin tarifi paylaşılabilir")
    if not recipe_store.enabled:
        raise HTTPException(status_code=503, detail="Merkezi tarif deposu yapılandırılmamış")
    row = recipes.shareable_recipe(recipe, f"{owner}/{name}", recipes.repo_commit(target))
    try:
        return recipe_store.publish(row)
    except RecipeStoreError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


def _rmtree_readonly_safe(target: Path) -> None:
    """Windows-uyumlu saf Python klasör temizleme; cmd/alt süreç çağırmaz."""
    def _handle_readonly(func, path, exc_info):
        try:
            parent = os.path.dirname(path)
            if parent:
                os.chmod(parent, stat.S_IWRITE)
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except Exception:
            pass

    try:
        shutil.rmtree(target, onerror=_handle_readonly)
    except Exception:
        pass

    if target.exists():
        for root, dirs, files in os.walk(target, topdown=False):
            for name in files:
                try:
                    os.chmod(os.path.join(root, name), stat.S_IWRITE)
                except Exception:
                    pass
            for name in dirs:
                try:
                    os.chmod(os.path.join(root, name), stat.S_IWRITE)
                except Exception:
                    pass
        try:
            os.chmod(target, stat.S_IWRITE)
        except Exception:
            pass
        try:
            shutil.rmtree(target, onerror=_handle_readonly)
        except Exception:
            pass


@router.delete("/projects/{project_name}")
def delete_project(project_name: str):
    target = _project_dir(project_name)

    # 1. Stop the active runs of this project only
    for run_id in list(process_runner._processes):
        t_dir = active_runs.get(run_id, {}).get("target_dir")
        try:
            if t_dir and Path(t_dir).resolve() == target:
                process_runner.stop(run_id)
        except Exception:
            pass

    # 2. Windows-safe deletion: Pure Python read-only flag clearing (no cmd/subprocess fallback)
    _rmtree_readonly_safe(target)

    if target.exists():
        raise HTTPException(
            status_code=500,
            detail=f"Could not completely delete '{project_name}'. A process or background application may be locking a file."
        )

    return {"status": "deleted", "project": project_name}
