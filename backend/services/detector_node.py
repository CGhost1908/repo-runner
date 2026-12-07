"""StackDetector parcasi: package.json inceleme ve frontend alt servisi bulma."""
import json
import re
from pathlib import Path
from typing import Optional

from backend.services.stack_info import (  # noqa: F401
    PY_PROJECT_FILES, PY_SERVICE_DIRS, StackInfo, find_python_service_dir, find_requirements, read_text_any,
)


class NodeInspectMixin:
    BACKSTAGE_DEFAULT_PORTS = (3000, 7007)

    @staticmethod
    def _yaml_port(text: str, path: tuple, leaf: str = "port") -> Optional[int]:
        """Girintiye dayali satir satir YAML okuma: path altindaki `leaf` (veya URL ise baseUrl portu)."""
        stack = []  # (indent, key)
        for raw in text.splitlines():
            line = raw.split(" #")[0].rstrip()
            m = re.match(r"^(\s*)([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
            if not m or line.lstrip().startswith("#"):
                continue
            indent, key, val = len(m.group(1)), m.group(2), m.group(3).strip().strip("'\"")
            while stack and stack[-1][0] >= indent:
                stack.pop()
            stack.append((indent, key))
            if tuple(k for _, k in stack) == path and val:
                pm = re.search(r":(\d{2,5})(?:/|$)", val) if leaf == "url" else re.fullmatch(r"(\d{2,5})", val)
                if pm:
                    return int(pm.group(1))
        return None

    def _detect_backstage(self, repo_dir: Path) -> Optional[StackInfo]:
        """Backstage: backstage.json ya da @backstage/cli bagimliligi. Sabit portlar app-config.yaml'dan okunur."""
        from backend.services.node_pm import detect_package_manager
        pkgs = [repo_dir / "package.json", *sorted(repo_dir.glob("packages/*/package.json"))]
        found = (repo_dir / "backstage.json").exists()
        root_scripts = {}
        for i, pkg in enumerate(pkgs):
            if not pkg.exists():
                continue
            try:
                data = json.loads(read_text_any(pkg))
            except (ValueError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            if i == 0 and isinstance(data.get("scripts"), dict):
                root_scripts = data["scripts"]
            for k in ("dependencies", "devDependencies"):
                if isinstance(data.get(k), dict) and "@backstage/cli" in data[k]:
                    found = True
        if not found:
            return None
        cfg = repo_dir / "app-config.yaml"
        text = read_text_any(cfg) if cfg.exists() else ""
        fe_default, be_default = self.BACKSTAGE_DEFAULT_PORTS
        fe = self._yaml_port(text, ("app", "baseUrl"), "url") or fe_default
        be = (self._yaml_port(text, ("backend", "listen", "port"))
              or self._yaml_port(text, ("backend", "baseUrl"), "url") or be_default)
        pm = detect_package_manager(repo_dir)
        run = f"{pm} start" if "start" in root_scripts else f"{pm} dev"
        svc = {"id": "backstage", "role": "frontend", "name": "Backstage (app + backend)", "framework": "backstage",
               "working_dir": ".", "install_command": f"{pm} install", "run_command": run, "port": fe,
               "extra_ports": {"backend": be},
               "note": f"Backstage sabit {fe}/{be} portlarini kullanir (frontend {fe}, backend {be}); --port verilmez."}
        return StackInfo(framework="backstage", is_standard=True, install_command=svc["install_command"],
                         run_command=run, has_dockerfile=(repo_dir / "Dockerfile").exists(),
                         detected_files=["package.json"] + (["app-config.yaml"] if cfg.exists() else []),
                         services=[svc], env_vars=[])

    def _inspect_package_json(self, pkg_path: Path, default_port: int) -> dict:
        from backend.services.node_pm import adapt_commands, detect_package_manager
        info = self._inspect_package_json_npm(pkg_path, default_port)
        return adapt_commands(info, detect_package_manager(pkg_path.parent))

    def _inspect_package_json_npm(self, pkg_path: Path, default_port: int) -> dict:
        """
        Inspects a package.json file to determine whether it is a Frontend or Backend Node service,
        its framework (vite, nextjs, react, vue, express, node), and optimal install/run commands.
        """
        try:
            data = json.loads(pkg_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            data = {}

        scripts = data.get("scripts") or {}
        deps = {}
        if isinstance(data.get("dependencies"), dict):
            deps.update(data["dependencies"])
        if isinstance(data.get("devDependencies"), dict):
            deps.update(data["devDependencies"])

        dep_keys = {k.lower() for k in deps.keys()}
        dev_script = str(scripts.get("dev") or "")
        start_script = str(scripts.get("start") or "")

        is_vite = "vite" in dep_keys or "vite" in dev_script
        is_next = "next" in dep_keys or "next" in dev_script
        is_cra = "react-scripts" in dep_keys
        is_vue = "@vue/cli-service" in dep_keys or "vue" in dep_keys
        is_astro = "astro" in dep_keys
        is_express = any(k in dep_keys for k in ("express", "fastify", "@nestjs/core", "koa"))
        is_angular = "@angular/cli" in dep_keys or "@angular/core" in dep_keys

        if is_angular:
            # ng serve ignores $PORT and binds localhost unless told otherwise
            return {
                "role": "frontend",
                "name": "Frontend Client (Angular)",
                "framework": "angular",
                "install_command": "npm install",
                "run_command": f"npm start -- --host 0.0.0.0 --port {default_port}",
                "port": default_port
            }

        if is_vite:
            return {
                "role": "frontend",
                "name": "Frontend Client (Vite)",
                "framework": "vite",
                "install_command": "npm install",
                "run_command": f"npm run dev -- --host 0.0.0.0 --port {default_port}",
                "port": default_port
            }
        if is_next:
            return {
                "role": "frontend",
                "name": "Frontend Web (Next.js)",
                "framework": "nextjs",
                "install_command": "npm install",
                "run_command": f"npm run dev -- -p {default_port}",
                "port": default_port
            }
        if is_cra:
            return {
                "role": "frontend",
                "name": "Frontend Client (React)",
                "framework": "react",
                "install_command": "npm install",
                "run_command": f"PORT={default_port} npm start",
                "port": default_port
            }
        if is_astro:
            return {
                "role": "frontend",
                "name": "Frontend Client (Astro)",
                "framework": "astro",
                "install_command": "npm install",
                "run_command": f"npm run dev -- --host 0.0.0.0 --port {default_port}",
                "port": default_port
            }
        if is_vue:
            return {
                "role": "frontend",
                "name": "Frontend Client (Vue)",
                "framework": "vue",
                "install_command": "npm install",
                "run_command": f"npm run dev -- --port {default_port}" if "dev" in scripts else f"npm run serve -- --port {default_port}",
                "port": default_port
            }
        if is_express and "react" not in dep_keys:
            run_cmd = f"PORT={default_port} npm start" if "start" in scripts or "dev" not in scripts else f"PORT={default_port} npm run dev"
            return {
                "role": "backend",
                "name": "Backend API (Node.js)",
                "framework": "node",
                "install_command": "npm install",
                "run_command": run_cmd,
                "port": default_port
            }

        # Fallback Node package.json
        run_cmd = f"PORT={default_port} npm start"
        if "dev" in scripts and "start" not in scripts:
            run_cmd = f"npm run dev -- --port {default_port}"
        return {
            "role": "frontend" if ("react" in dep_keys or "vite" in dev_script) else "backend",
            "name": "Node.js Service",
            "framework": "node",
            "install_command": "npm install",
            "run_command": run_cmd,
            "port": default_port
        }

    def _detect_frontend_subservice(self, repo_dir: Path, fe_port: int) -> Optional[dict]:
        """Checks common frontend subdirectories or root package.json for a frontend tier."""
        for sub in ["frontend", "client", "web", "ui", "ClientApp"]:
            pkg = repo_dir / sub / "package.json"
            if pkg.exists():
                info = self._inspect_package_json(pkg, fe_port)
                info["id"] = "frontend"
                info["role"] = "frontend"
                info["working_dir"] = sub
                return info

        root_pkg = repo_dir / "package.json"
        if root_pkg.exists():
            info = self._inspect_package_json(root_pkg, fe_port)
            info["id"] = "frontend"
            info["role"] = "frontend"
            info["working_dir"] = "."
            return info

        return None
