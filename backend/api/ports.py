"""Port tarama ve port bosaltma uclari."""
import asyncio
from pathlib import Path
from fastapi import APIRouter, HTTPException
from backend.models import StatusEnum
from backend.services.project_meta import ProjectMetaManager
from backend.services import port_guard
from backend.services.process_runner import PortBusyError
from backend.api.routes import active_runs, process_runner, settings

router = APIRouter(prefix="/api")

@router.get("/ports")
async def get_active_ports():
    ports = await asyncio.to_thread(process_runner.list_active_ports, 3000, 9999)
    ws_root_norm = str(settings.workspace_dir.resolve()).replace("\\", "/").lower()

    # Map active_runs by port
    port_to_run = {}
    for r_id, r_data in active_runs.items():
        if r_data.get("status") in (StatusEnum.RUNNING, StatusEnum.INSTALLING):
            t_dir = r_data.get("target_dir")
            t_path = Path(t_dir) if t_dir else None
            meta = ProjectMetaManager.get_meta(t_path) if (t_path and t_path.exists()) else {}
            run_ports = r_data.get("ports") or ([r_data["port"]] if r_data.get("port") else [])
            for p_num in run_ports:
                port_to_run[int(p_num)] = {
                    "run_id": r_id,
                    "repo_name": meta.get("repo_name") or (t_path.name if t_path else "Managed Repo"),
                    "repo_owner": meta.get("repo_owner") or "Local",
                    "repo_url": meta.get("repo_url") or "",
                    "workspace_id": t_path.name if t_path else "",
                    "workspace_path": t_path.as_posix() if t_path else "",
                    "framework": r_data.get("framework") or meta.get("framework") or "python",
                    "status": r_data.get("status")
                }

    running_repos = []
    DEV_PROCESS_PREFIXES = (
        "python", "node", "uvicorn", "gunicorn", "flask", "streamlit",
        "gradio", "deno", "bun", "go", "java", "dotnet", "ruby", "php",
        "cargo", "nginx", "caddy", "httpd", "docker", "vite", "next"
    )
    OS_BG_PROCESSES = {
        "svchost.exe", "system", "spotify.exe", "anydesk.exe",
        "ntkdaemon.exe", "camera.remoteservice.exe", "orca.exe",
        "searchindexer.exe", "spoolsv.exe", "lsass.exe"
    }

    for item in ports:
        p = item["port"]
        proc_lower = (item.get("process_name") or "").lower()
        item["is_managed"] = False
        item["repo_name"] = None
        item["repo_owner"] = None
        item["repo_url"] = None
        item["workspace_id"] = None
        item["workspace_path"] = None
        item["framework"] = None

        if p == 7000:
            item["label"] = "Repo Runner Frontend (Protected)"
            item["category"] = "system"
        elif p == 7001:
            item["label"] = "Repo Runner Backend API (Protected)"
            item["category"] = "system"
        elif p in port_to_run:
            r_info = port_to_run[p]
            item["is_managed"] = True
            item["category"] = "repo"
            item["run_id"] = r_info["run_id"]
            item["repo_name"] = r_info["repo_name"]
            item["repo_owner"] = r_info["repo_owner"]
            item["repo_url"] = r_info["repo_url"]
            item["workspace_id"] = r_info["workspace_id"]
            item["workspace_path"] = r_info["workspace_path"]
            item["framework"] = r_info["framework"]
            item["label"] = f"Running Repo: {r_info['repo_name']}"
            running_repos.append(item)
        else:
            # Check if executable_path or command_line belongs to a Repo Runner workspace
            exec_norm = (item.get("executable_path") or "").replace("\\", "/")
            cmd_norm = (item.get("command_line") or "").replace("\\", "/")
            combined_lower = f"{exec_norm} {cmd_norm}".lower()

            matched_ws = None
            if ws_root_norm in combined_lower and settings.workspace_dir.exists():
                for ws_dir in settings.workspace_dir.iterdir():
                    if ws_dir.is_dir():
                        ws_path_lower = ws_dir.resolve().as_posix().lower()
                        if ws_path_lower in combined_lower:
                            matched_ws = ws_dir
                            break

            if matched_ws is not None:
                meta = ProjectMetaManager.get_meta(matched_ws)
                recipe = meta.get("saved_recipe") or {}
                item["is_managed"] = True
                item["category"] = "repo"
                item["repo_name"] = meta.get("repo_name") or matched_ws.name
                item["repo_owner"] = meta.get("repo_owner") or "Local"
                item["repo_url"] = meta.get("repo_url") or ""
                item["workspace_id"] = matched_ws.name
                item["workspace_path"] = matched_ws.as_posix()
                item["framework"] = meta.get("framework") or recipe.get("framework") or "python"
                item["label"] = f"Running Repo: {item['repo_name']}"
                running_repos.append(item)
            elif proc_lower in OS_BG_PROCESSES:
                item["category"] = "os_background"
                item["label"] = "OS / Desktop Background Service"
                item["is_protected"] = True
            elif proc_lower.startswith(DEV_PROCESS_PREFIXES) or (8000 <= p <= 8999) or (3000 <= p <= 4999):
                item["category"] = "external"
                item["label"] = "External Dev Server"
            else:
                item["category"] = "os_background"
                item["label"] = "Local Background Process"

    dev_ports = [item for item in ports if item["category"] in ("repo", "external", "system")]

    # Find suggested free port starting from 8000
    used_set = {item["port"] for item in ports}
    suggested = 8000
    while suggested in used_set or suggested in (7000, 7001):
        suggested += 1

    return {
        "ports": dev_ports,
        "all_ports": ports,
        "running_repos": running_repos,
        "running_repos_count": len(running_repos),
        "active_ports_count": len(dev_ports),
        "suggested_free_port": suggested
    }


@router.get("/ports/check/{port}")
async def check_port_status(port: int):
    info = await asyncio.to_thread(process_runner.inspect_port, port)
    if port == 7000:
        info["label"] = "Repo Runner Frontend (Protected)"
    elif port == 7001:
        info["label"] = "Repo Runner Backend API (Protected)"
    else:
        info["label"] = "Local Process"
    return info


@router.post("/ports/free/{port}")
async def free_target_port(port: int):
    freeable, reason = port_guard.is_freeable_port(port)
    if not freeable:
        # Tum retler 400: 7000/7001 icin mevcut API sozlesmesi (tests/test_api.py) korunur
        raise HTTPException(status_code=400, detail=reason)

    # Stop any tracked active_runs on this port
    for r_id, r_data in list(active_runs.items()):
        run_ports = r_data.get("ports") or ([int(r_data["port"])] if r_data.get("port") else [])
        if port in run_ports and r_data.get("status") in (StatusEnum.RUNNING, StatusEnum.INSTALLING, StatusEnum.CLONING):
            process_runner.stop(r_id)
            r_data["status"] = StatusEnum.STOPPED
            r_data["is_healthy"] = False

    try:
        killed_pids = await asyncio.to_thread(process_runner.free_port, port)
    except PortBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "status": "freed",
        "port": port,
        "killed_pids": killed_pids
    }
