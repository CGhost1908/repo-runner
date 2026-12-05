from dataclasses import dataclass, field
import json
import os
import re
import shutil
import urllib.request
from pathlib import Path
from typing import Optional, List

@dataclass
class StackInfo:
    framework: str
    is_standard: bool
    install_command: Optional[str]
    run_command: Optional[str]
    has_dockerfile: bool
    entrypoint: Optional[str] = None
    detected_files: List[str] = field(default_factory=list)
    services: List[dict] = field(default_factory=list)
    env_vars: List[dict] = field(default_factory=list)
    ai_requirements: Optional[dict] = None

PY_SERVICE_DIRS = (".", "backend", "server", "api", "app", "src", "service")
PY_PROJECT_FILES = ("pyproject.toml", "setup.py", "Pipfile")


def read_text_any(path: Path) -> str:
    """Text with BOM sniffing: Windows `pip freeze > requirements.txt` in PowerShell writes UTF-16."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="ignore")
    return raw.decode("utf-8-sig", errors="ignore")


def find_requirements(d: Path) -> Optional[str]:
    """requirements file name in d: exact, a typo of it (reqiurements.txt), or requirements/<base|prod>.txt."""
    import difflib
    if (d / "requirements.txt").exists():
        return "requirements.txt"
    txts = [f.name for f in d.glob("*.txt")] if d.is_dir() else []
    close = difflib.get_close_matches("requirements.txt", txts, n=1, cutoff=0.8)
    if close:
        return close[0]
    for name in ("base.txt", "prod.txt", "production.txt", "common.txt"):
        if (d / "requirements" / name).exists():
            return f"requirements/{name}"
    return None


def find_python_service_dir(repo_dir: Path) -> Optional[str]:
    for sub in PY_SERVICE_DIRS:
        d = repo_dir / sub
        if d.is_dir() and (find_requirements(d) or any((d / f).exists() for f in PY_PROJECT_FILES)):
            return sub
    return None


class StackDetector:
    def _find_entrypoint(self, repo_dir: Path, candidates: List[str]) -> Optional[str]:
        # 1. Check root directory first
        for name in candidates:
            if (repo_dir / name).exists():
                return name
        # 2. Check common subdirectories (src/, app/, backend/, server/, api/)
        for sub in ["src", "app", "backend", "server", "api"]:
            sub_dir = repo_dir / sub
            if sub_dir.exists() and sub_dir.is_dir():
                for name in candidates:
                    if (sub_dir / name).exists():
                        return f"{sub}/{name}"
        return None

    def _find_importing_file(self, repo_dir: Path, needles: tuple, preferred: List[str]) -> Optional[str]:
        """Python file that imports a UI framework (streamlit/gradio): preferred names first, then any root/src *.py."""
        found = self._find_entrypoint(repo_dir, preferred)
        if found:
            return found
        for sub in ("", "src", "app"):
            d = repo_dir / sub if sub else repo_dir
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.py")):
                try:
                    head = f.read_text(encoding="utf-8", errors="ignore")[:20000]
                except OSError:
                    continue
                if any(n in head for n in needles):
                    return f.relative_to(repo_dir).as_posix()
        return None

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

    def scan_env_variables(self, repo_dir: Path) -> List[dict]:
        """
        Scans .env.example, .env, Python config/source files, and Frontend JS/TS files
        for API keys, credentials, and environment variables.
        """
        IGNORED_KEYS = {
            "PATH", "PYTHONPATH", "HOME", "USERPROFILE", "PORT", "HOST",
            "NODE_ENV", "VITE_DEV_SERVER_URL", "FLASK_HOST", "FLASK_PORT",
            "FLASK_DEBUG", "DEBUG", "CI", "PYTEST_CURRENT_TEST", "VIRTUAL_ENV"
        }
        PLACEHOLDER_VALUES = {
            "", "none", "null", "your_api_key", "your_api_key_here", "your_key_here",
            "your-key-here", "changeme", "replace_me", "xxx", "todo"
        }

        def _is_placeholder(val: str) -> bool:
            v = (val or "").strip().strip('"').strip("'").lower()
            if v in PLACEHOLDER_VALUES:
                return True
            if v.startswith("your_") or v.startswith("<") or v.endswith("_here"):
                return True
            return False

        def _is_secret_key(k: str) -> bool:
            ku = k.upper()
            return any(tok in ku for tok in ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "AUTH"))

        # 1. Read existing .env values across root and common subdirs
        existing_env: dict[str, str] = {}
        env_line_re = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]{1,})\s*=\s*(.*)$")

        for sub in [".", "backend", "frontend", "client", "server", "api"]:
            env_file = repo_dir / sub / ".env" if sub != "." else repo_dir / ".env"
            if env_file.exists() and env_file.is_file():
                try:
                    for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                        clean = line.strip()
                        if not clean or clean.startswith("#"):
                            continue
                        m = env_line_re.match(clean)
                        if m:
                            k, v = m.group(1), m.group(2).split("#")[0].strip().strip('"').strip("'")
                            if k not in IGNORED_KEYS and not _is_placeholder(v):
                                existing_env[k] = v
                except Exception:
                    pass

        discovered: dict[str, dict] = {}

        def _register_var(key: str, default_val: str, source_label: str):
            if not key or key in IGNORED_KEYS or len(key) < 3:
                return
            clean_def = (default_val or "").strip().strip('"').strip("'")
            if _is_placeholder(clean_def):
                clean_def = ""
            current_val = existing_env.get(key, "")
            is_empty = not bool(current_val or clean_def)

            if key not in discovered:
                discovered[key] = {
                    "key": key,
                    "value": current_val,
                    "default_value": clean_def,
                    "is_secret": _is_secret_key(key),
                    "is_empty": is_empty,
                    "source": source_label
                }
            else:
                if clean_def and not discovered[key]["default_value"]:
                    discovered[key]["default_value"] = clean_def
                    discovered[key]["is_empty"] = not bool(discovered[key]["value"] or clean_def)

        # 2. Scan .env.example / .env.sample / .env.template / .env
        for sub in [".", "backend", "frontend", "client", "server", "api"]:
            base = repo_dir / sub if sub != "." else repo_dir
            for fname in [".env.example", ".env.sample", ".env.template", ".env"]:
                fpath = base / fname
                if fpath.exists() and fpath.is_file():
                    rel_label = f"{sub}/{fname}" if sub != "." else fname
                    try:
                        for line in fpath.read_text(encoding="utf-8", errors="ignore").splitlines():
                            clean = line.strip()
                            if not clean or clean.startswith("#"):
                                continue
                            m = env_line_re.match(clean)
                            if m:
                                k, v = m.group(1), m.group(2).split("#")[0].strip()
                                _register_var(k, v, rel_label)
                    except Exception:
                        pass

        # 3. Scan Python files for os.getenv / os.environ.get and Pydantic BaseSettings fields
        py_getenv_re = re.compile(
            r"""os\.(?:getenv|environ\.get)\(\s*['"]([A-Z][A-Z0-9_]{2,})['"](?:\s*,\s*['"]([^'"]*)['"])?\s*\)"""
        )
        py_environ_bracket_re = re.compile(r"""os\.environ\[\s*['"]([A-Z][A-Z0-9_]{2,})['"]\s*\]""")
        pydantic_field_re = re.compile(
            r"""^\s*([A-Z][A-Z0-9_]{2,})\s*:\s*(?:Optional\[)?str(?:\])?\s*=\s*['"]([^'"]*)['"]""",
            re.MULTILINE
        )
        INTERESTING_KEYWORDS = (
            "KEY", "TOKEN", "SECRET", "PASSWORD", "URL", "URI", "API",
            "SUPABASE", "FIREBASE", "OPENAI", "GEMINI", "GROQ", "ANTHROPIC",
            "STEAM", "DATABASE", "MODEL", "PROVIDER", "OLLAMA", "HUGGINGFACE"
        )

        SKIP_DIRS = {".venv", "venv", "env", "node_modules", "__pycache__", ".git", "dist", "build", "tests", "docs"}
        py_count = 0
        try:
            for py_file in repo_dir.rglob("*.py"):
                if {p.lower() for p in py_file.parts} & SKIP_DIRS:
                    continue
                py_count += 1
                if py_count > 65:
                    break
                rel_path = py_file.relative_to(repo_dir).as_posix()
                content = py_file.read_text(encoding="utf-8", errors="ignore")

                for m in py_getenv_re.finditer(content):
                    k, def_v = m.group(1), m.group(2) or ""
                    if any(w in k for w in INTERESTING_KEYWORDS):
                        _register_var(k, def_v, rel_path)

                for m in py_environ_bracket_re.finditer(content):
                    k = m.group(1)
                    if any(w in k for w in INTERESTING_KEYWORDS):
                        _register_var(k, "", rel_path)

                if "BaseSettings" in content or "config" in py_file.name.lower():
                    for m in pydantic_field_re.finditer(content):
                        k, def_v = m.group(1), m.group(2) or ""
                        if any(w in k for w in INTERESTING_KEYWORDS):
                            _register_var(k, def_v, rel_path)
        except Exception:
            pass

        # 4. Scan Frontend JS/TS files for import.meta.env.VITE_* and process.env.REACT_APP_* / NEXT_PUBLIC_*
        fe_env_re = re.compile(
            r"""(?:import\.meta\.env\.|process\.env\.)((?:VITE_|REACT_APP_|NEXT_PUBLIC_)[A-Z0-9_]+)"""
        )
        fe_count = 0
        try:
            for ext in ("*.js", "*.jsx", "*.ts", "*.tsx"):
                for fe_file in repo_dir.rglob(ext):
                    if {p.lower() for p in fe_file.parts} & SKIP_DIRS:
                        continue
                    fe_count += 1
                    if fe_count > 80:
                        break
                    rel_path = fe_file.relative_to(repo_dir).as_posix()
                    content = fe_file.read_text(encoding="utf-8", errors="ignore")
                    for m in fe_env_re.finditer(content):
                        _register_var(m.group(1), "", rel_path)
        except Exception:
            pass

        results = list(discovered.values())
        # Sort: empty secrets first, then other empty vars, then secrets, then alphabetical
        results.sort(key=lambda item: (not item["is_empty"], not item["is_secret"], item["key"]))
        return results

    def _get_local_ollama_state(self) -> tuple[bool, bool, set[str]]:
        """
        Returns (ollama_installed, ollama_running, installed_model_names).
        Queries http://127.0.0.1:11434/api/tags (with fast timeout) and also inspects
        ~/.ollama/models/manifests on disk so installed models are found even if daemon is sleeping.
        """
        ollama_bin = shutil.which("ollama")
        if not ollama_bin and os.name == "nt":
            candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
            if candidate.exists():
                ollama_bin = str(candidate)

        ollama_installed = bool(ollama_bin)
        ollama_running = False
        installed_models: set[str] = set()

        # 1. Fast check against local Ollama HTTP API
        try:
            req = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=0.25) as resp:
                if resp.status == 200:
                    ollama_running = True
                    ollama_installed = True
                    data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    for m in data.get("models", []) or []:
                        name = str(m.get("name") or m.get("model") or "").strip().lower()
                        if name:
                            installed_models.add(name)
                            if ":" in name:
                                base, tag = name.split(":", 1)
                                if tag == "latest":
                                    installed_models.add(base)
                            else:
                                installed_models.add(f"{name}:latest")
        except Exception:
            pass

        # 2. Fallback / supplement: inspect ~/.ollama/models/manifests on disk
        try:
            manifests_root = Path.home() / ".ollama" / "models" / "manifests"
            if manifests_root.exists():
                ollama_installed = True
                for mf in manifests_root.rglob("*"):
                    if not mf.is_file():
                        continue
                    rel_parts = mf.relative_to(manifests_root).parts
                    # Standard layout: registry.ollama.ai/library/<model>/<tag>
                    # or hf.co/<org>/<repo>/<tag>
                    if len(rel_parts) >= 4 and rel_parts[0] == "registry.ollama.ai":
                        namespace = rel_parts[1]
                        model_name = rel_parts[2]
                        tag = rel_parts[3]
                        full = f"{model_name}:{tag}".lower() if namespace == "library" else f"{namespace}/{model_name}:{tag}".lower()
                        installed_models.add(full)
                        if tag == "latest":
                            installed_models.add(model_name.lower() if namespace == "library" else f"{namespace}/{model_name}".lower())
                    elif len(rel_parts) >= 3:
                        tag = rel_parts[-1]
                        repo_path = "/".join(rel_parts[:-1])
                        full = f"{repo_path}:{tag}".lower()
                        installed_models.add(full)
                        if tag == "latest":
                            installed_models.add(repo_path.lower())
        except Exception:
            pass

        return ollama_installed, ollama_running, installed_models

    def scan_ai_requirements(self, repo_dir: Path) -> dict:
        """
        Scans repository manifests, .env files, config files, LiteLLM configs, and README.md
        to detect AI libraries, local Ollama usage, and required Ollama models + CLI pull commands.
        """
        KNOWN_AI_LIBRARIES = {
            "ollama", "langchain", "langchain-ollama", "langchain-community", "langchain-core",
            "langchain-openai", "llama-index", "chromadb", "faiss-cpu", "faiss-gpu",
            "sentence-transformers", "transformers", "torch", "litellm", "openai",
            "groq", "anthropic", "google-generativeai", "google-genai", "tiktoken",
            "vllm", "huggingface-hub", "semantic-kernel", "autogen", "crewai", "pymupdf"
        }
        CLOUD_MODEL_PREFIXES = (
            "gpt-", "o1-", "o3-", "text-embedding-", "claude-", "gemini-",
            "openai/", "anthropic/", "groq/", "vertex_ai/", "bedrock/", "azure/"
        )
        INVALID_MODEL_TOKENS = {
            "", "none", "null", "true", "false", "ollama", "litellm", "openai",
            "anthropic", "gemini", "groq", "default", "model", "your_model",
            "your-model", "string", "str", "localhost", "http", "https"
        }

        ai_libraries_found: set[str] = set()
        uses_ollama = False

        # 1. Inspect Python / Node / .NET dependency files for AI packages
        for sub in [".", "backend", "server", "api", "app", "frontend", "client"]:
            base = repo_dir / sub if sub != "." else repo_dir
            if not base.exists() or not base.is_dir():
                continue

            req_f = base / "requirements.txt"
            if req_f.exists():
                try:
                    for raw_line in req_f.read_text(encoding="utf-8", errors="ignore").splitlines():
                        line = raw_line.split("#")[0].strip().lower()
                        if not line or line.startswith("-"):
                            continue
                        pkg = re.split(r"[=<>!~\[\];\s]", line)[0].strip().replace("_", "-")
                        if pkg in KNOWN_AI_LIBRARIES:
                            ai_libraries_found.add(pkg)
                        if "ollama" in pkg:
                            uses_ollama = True
                except Exception:
                    pass

            pyproj_f = base / "pyproject.toml"
            if pyproj_f.exists():
                try:
                    txt = pyproj_f.read_text(encoding="utf-8", errors="ignore").lower()
                    for lib in KNOWN_AI_LIBRARIES:
                        if re.search(rf"\b{re.escape(lib)}\b", txt):
                            ai_libraries_found.add(lib)
                    if "ollama" in txt:
                        uses_ollama = True
                except Exception:
                    pass

            pkg_f = base / "package.json"
            if pkg_f.exists():
                try:
                    data = json.loads(pkg_f.read_text(encoding="utf-8", errors="ignore"))
                    deps = {}
                    if isinstance(data.get("dependencies"), dict):
                        deps.update(data["dependencies"])
                    if isinstance(data.get("devDependencies"), dict):
                        deps.update(data["devDependencies"])
                    for k in deps.keys():
                        kl = k.lower()
                        if kl in ("ollama", "@langchain/ollama", "langchain", "openai", "ai", "@ai-sdk/openai", "chromadb"):
                            ai_libraries_found.add(kl)
                        if "ollama" in kl:
                            uses_ollama = True
                except Exception:
                    pass

        discovered_models: dict[str, dict] = {}

        def _is_valid_ollama_model(raw_name: str) -> Optional[str]:
            if not raw_name:
                return None
            name = raw_name.strip().strip('"').strip("'").strip("`").strip()
            for prefix in ("ollama_chat/", "ollama/"):
                if name.lower().startswith(prefix):
                    name = name[len(prefix):].strip()
            if not name or len(name) < 2 or len(name) > 95:
                return None
            low = name.lower()
            if low in INVALID_MODEL_TOKENS:
                return None
            if any(low.startswith(p) for p in CLOUD_MODEL_PREFIXES):
                return None
            if "://" in low or " " in name or "$" in name or "{" in name or "}" in name:
                return None
            # Reject file paths or URLs or generic words
            if low.endswith((".py", ".js", ".ts", ".json", ".yaml", ".yml", ".md", ".txt", ".env", ".gguf")):
                # Note: hf.co/...:Q4_K_M is valid in Ollama, but a local .gguf file path is not a standard registry pull
                if not low.startswith("hf.co/"):
                    return None
            if "/" in name and not low.startswith("hf.co/"):
                # Standard Ollama models use `model:tag` (no slash), whereas Groq/OpenRouter/HF use `org/model`
                return None
            if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_.\-:\/]+$", name):
                return None
            return name

        def _infer_role(model_name: str, key_hint: str = "") -> str:
            low = model_name.lower()
            kh = (key_hint or "").upper()
            if "EMBED" in kh or any(tok in low for tok in ("embed", "minilm", "bge-", "mxbai-embed", "nomic-embed", "e5-")):
                return "embedding"
            return "llm"

        def _add_model(raw_name: str, source: str, key_hint: str = "", is_primary: bool = True):
            nonlocal uses_ollama
            clean = _is_valid_ollama_model(raw_name)
            if not clean:
                return
            uses_ollama = True
            norm_key = clean.lower()
            # Consolidate e.g. "llama3.2" and "llama3.2:latest"
            base_key = norm_key[:-7] if norm_key.endswith(":latest") else norm_key
            existing_key = None
            for k in discovered_models.keys():
                k_base = k[:-7] if k.endswith(":latest") else k
                if k_base == base_key:
                    existing_key = k
                    break

            role = _infer_role(clean, key_hint)
            if existing_key:
                entry = discovered_models[existing_key]
                if is_primary and not entry["is_primary"]:
                    entry["is_primary"] = True
                    entry["source"] = source
                # Prefer explicit tag (e.g. qwen3.5:latest) if found in config
                if ":" in clean and ":" not in entry["name"]:
                    entry["name"] = clean
                    entry["pull_command"] = f"ollama pull {clean}"
                if role == "embedding":
                    entry["role"] = "embedding"
            else:
                discovered_models[norm_key] = {
                    "name": clean,
                    "role": role,
                    "source": source,
                    "is_primary": is_primary,
                    "pull_command": f"ollama pull {clean}",
                }

        # 2. Scan .env, .env.example, .env.sample, .env.template
        env_line_re = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]{1,})\s*=\s*(.*)$")
        MODEL_ENV_KEYS = {
            "OLLAMA_MODEL", "OLLAMA_LLM_MODEL", "OLLAMA_EMBEDDING_MODEL",
            "OLLAMA_CHAT_MODEL", "EMBEDDING_MODEL", "LLM_MODEL", "LOCAL_MODEL", "DEFAULT_MODEL"
        }
        for sub in [".", "backend", "frontend", "server", "api"]:
            base = repo_dir / sub if sub != "." else repo_dir
            for fname in [".env", ".env.example", ".env.sample", ".env.template"]:
                fpath = base / fname
                if not fpath.exists() or not fpath.is_file():
                    continue
                rel_label = f"{sub}/{fname}" if sub != "." else fname
                try:
                    content = fpath.read_text(encoding="utf-8", errors="ignore")
                    file_mentions_ollama = "ollama" in content.lower() or "11434" in content
                    if file_mentions_ollama:
                        uses_ollama = True
                    for line in content.splitlines():
                        clean_line = line.strip()
                        if not clean_line or clean_line.startswith("#"):
                            continue
                        m = env_line_re.match(clean_line)
                        if m:
                            k, v = m.group(1), m.group(2).split("#")[0].strip().strip('"').strip("'")
                            if "OLLAMA" in k:
                                uses_ollama = True
                            if k in MODEL_ENV_KEYS and v:
                                if "OLLAMA" in k or file_mentions_ollama or k == "EMBEDDING_MODEL":
                                    _add_model(v, rel_label, key_hint=k, is_primary=True)
                except Exception:
                    pass

        # 3. Scan README files for explicit `ollama pull <model>` or `ollama run <model>` commands
        ollama_cli_re = re.compile(r"ollama\s+(?:pull|run)\s+([a-zA-Z0-9_.\-:\/]+)", re.IGNORECASE)
        for readme_path in list(repo_dir.glob("README*")) + list((repo_dir / "backend").glob("README*")):
            if not readme_path.exists() or not readme_path.is_file():
                continue
            rel_label = readme_path.relative_to(repo_dir).as_posix()
            try:
                txt = readme_path.read_text(encoding="utf-8", errors="ignore")
                if "ollama" in txt.lower():
                    uses_ollama = True
                for m in ollama_cli_re.finditer(txt):
                    _add_model(m.group(1), rel_label, is_primary=True)
            except Exception:
                pass

        # 4. Scan Python source files for config constants, Pydantic settings, and direct Ollama SDK / LangChain calls
        SKIP_DIRS = {".venv", "venv", "env", "node_modules", "__pycache__", ".git", "dist", "build", "tests"}
        py_assign_re = re.compile(
            r"""^\s*([A-Z][A-Z0-9_]*MODEL[A-Z0-9_]*)\s*(?::\s*[^=]+)?=\s*['"]([^'"]+)['"]""",
            re.MULTILINE
        )
        py_getenv_model_re = re.compile(
            r"""os\.(?:getenv|environ\.get)\(\s*['"]([A-Z0-9_]*MODEL[A-Z0-9_]*)['"]\s*,\s*['"]([^'"]+)['"]\s*\)"""
        )
        py_ollama_call_re = re.compile(
            r"""(?:ChatOllama|OllamaEmbeddings|OllamaLLM|Ollama)\s*\([^)]*?model\s*=\s*['"]([^'"]+)['"]""",
            re.DOTALL
        )
        py_ollama_sdk_re = re.compile(
            r"""ollama\.(?:chat|generate|embeddings|embed|pull)\s*\([^)]*?model\s*=\s*['"]([^'"]+)['"]""",
            re.DOTALL
        )
        py_Count = 0
        try:
            for py_file in repo_dir.rglob("*.py"):
                if {p.lower() for p in py_file.parts} & SKIP_DIRS:
                    continue
                py_Count += 1
                if py_Count > 75:
                    break
                rel_path = py_file.relative_to(repo_dir).as_posix()
                content = py_file.read_text(encoding="utf-8", errors="ignore")
                content_lower = content.lower()
                file_has_ollama = "ollama" in content_lower or "11434" in content_lower
                if file_has_ollama:
                    uses_ollama = True

                if "import ollama" in content_lower or "from ollama" in content_lower:
                    ai_libraries_found.add("ollama")
                if "langchain_ollama" in content_lower:
                    ai_libraries_found.add("langchain-ollama")

                for m in py_ollama_call_re.finditer(content):
                    _add_model(m.group(1), rel_path, is_primary=True)

                for m in py_ollama_sdk_re.finditer(content):
                    _add_model(m.group(1), rel_path, is_primary=True)

                cloud_key_tokens = (
                    "GROQ", "OPENAI", "ANTHROPIC", "GEMINI", "CLAUDE", "AZURE",
                    "VERTEX", "BEDROCK", "COHERE", "TOGETHER", "OPENROUTER", "DEEPSEEK_API", "HUGGINGFACE"
                )
                if file_has_ollama or "config" in py_file.name.lower() or "settings" in py_file.name.lower():
                    for m in py_assign_re.finditer(content):
                        k, val = m.group(1), m.group(2)
                        if any(tok in k.upper() for tok in cloud_key_tokens):
                            continue
                        if "OLLAMA" in k or file_has_ollama:
                            _add_model(val, rel_path, key_hint=k, is_primary=True)
                    for m in py_getenv_model_re.finditer(content):
                        k, val = m.group(1), m.group(2)
                        if any(tok in k.upper() for tok in cloud_key_tokens):
                            continue
                        if "OLLAMA" in k or file_has_ollama:
                            _add_model(val, rel_path, key_hint=k, is_primary=True)
        except Exception:
            pass

        # 5. Scan YAML / LiteLLM / Docker Compose files for `ollama_chat/<model>` or `ollama/<model>` or `ollama pull`
        yaml_ollama_model_re = re.compile(r"""['"]?ollama(?:_chat)?/([a-zA-Z0-9_.\-:\/]+)['"]?""")
        try:
            for yml_ext in ("*.yaml", "*.yml"):
                for yml_file in repo_dir.rglob(yml_ext):
                    if {p.lower() for p in yml_file.parts} & SKIP_DIRS:
                        continue
                    rel_path = yml_file.relative_to(repo_dir).as_posix()
                    txt = yml_file.read_text(encoding="utf-8", errors="ignore")
                    if "ollama" in txt.lower():
                        uses_ollama = True
                    is_litellm_catalog = "litellm" in yml_file.name.lower()
                    for m in yaml_ollama_model_re.finditer(txt):
                        _add_model(m.group(1), rel_path, is_primary=not is_litellm_catalog)
                    for m in ollama_cli_re.finditer(txt):
                        _add_model(m.group(1), rel_path, is_primary=True)
        except Exception:
            pass

        is_ai_project = bool(ai_libraries_found or uses_ollama or discovered_models)
        ollama_installed, ollama_running, installed_set = self._get_local_ollama_state()

        def _is_model_installed(model_name: str) -> bool:
            low = model_name.lower()
            if low in installed_set:
                return True
            base = low[:-7] if low.endswith(":latest") else low
            if base in installed_set or f"{base}:latest" in installed_set:
                return True
            return False

        models_list: List[dict] = []
        for item in discovered_models.values():
            inst = _is_model_installed(item["name"])
            models_list.append({
                "name": item["name"],
                "role": item["role"],
                "source": item["source"],
                "installed": inst,
                "pull_command": item["pull_command"],
                "is_primary": item["is_primary"]
            })

        # Sort: primary models first, then uninstalled first, then LLM before embedding
        models_list.sort(key=lambda m: (not m["is_primary"], m["installed"], m["role"] != "llm", m["name"]))

        primary_models = [m for m in models_list if m["is_primary"]] or models_list
        missing_primary = [m for m in primary_models if not m["installed"]]

        combined_pull_cmd = (
            " && ".join(m["pull_command"] for m in primary_models)
            if primary_models
            else None
        )
        missing_pull_cmd = (
            " && ".join(m["pull_command"] for m in missing_primary)
            if missing_primary
            else None
        )

        return {
            "is_ai_project": is_ai_project,
            "uses_ollama": uses_ollama,
            "ollama_installed": ollama_installed,
            "ollama_running": ollama_running,
            "ollama_install_command": "winget install Ollama.Ollama" if os.name == "nt" else "curl -fsSL https://ollama.com/install.sh | sh",
            "ollama_serve_command": "ollama serve",
            "ai_libraries": sorted(ai_libraries_found),
            "ollama_models": models_list,
            "combined_pull_command": combined_pull_cmd,
            "missing_pull_command": missing_pull_cmd,
        }

    def analyze(self, repo_dir: Path, port: int = 8000) -> StackInfo:
        if self._is_node_library(repo_dir):
            return StackInfo(framework="library", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=(repo_dir / "Dockerfile").exists(), detected_files=["package.json"],
                             services=[], env_vars=[])
        info = self._analyze_raw(repo_dir, port)
        if self._is_python_library(repo_dir, info):
            return StackInfo(framework="library", is_standard=True, install_command=None, run_command=None,
                             has_dockerfile=False, detected_files=info.detected_files, services=[], env_vars=[])
        return self._apply_node_era(info, repo_dir)

    PY_WEB_DEPS = ("flask", "django", "fastapi", "streamlit", "gradio", "uvicorn", "aiohttp", "tornado",
                   "dash", "starlette", "sanic", "bottle", "panel", "chainlit")

    @classmethod
    def _is_python_library(cls, repo_dir: Path, info: StackInfo) -> bool:
        """Installable package the detector found no entry point for, with no web framework dependency."""
        if info.framework != "generic_python" or info.run_command or (repo_dir / "Dockerfile").exists():
            return False
        if not any((repo_dir / f).exists() for f in ("pyproject.toml", "setup.py", "setup.cfg")):
            return False
        deps = " ".join(read_text_any(repo_dir / f).lower() for f in ("pyproject.toml", "setup.py", "setup.cfg",
                        "requirements.txt") if (repo_dir / f).exists())
        return not any(re.search(rf"[\"'\s]{d}\b", deps) for d in cls.PY_WEB_DEPS)

    @staticmethod
    def _is_node_library(repo_dir: Path) -> bool:
        """Publishable package with nothing to serve: no start/dev/serve script, but main/exports/files."""
        pkg = repo_dir / "package.json"
        if not pkg.exists() or (repo_dir / "Dockerfile").exists():
            return False
        try:
            data = json.loads(read_text_any(pkg))
        except ValueError:
            return False
        scripts = data.get("scripts") or {}
        runnable = any(k in scripts for k in ("start", "dev", "serve", "preview", "develop"))
        publishable = any(k in data for k in ("main", "module", "exports", "files")) and not data.get("private")
        if not publishable and isinstance(data.get("workspaces"), list):
            # library monorepo: workspace root and every workspace package lack a runnable script
            pkgs = [p for pat in data["workspaces"] for p in repo_dir.glob(f"{pat}/package.json")]
            publishable = bool(pkgs) and not any(
                re.search(r'"(start|dev|serve|preview|develop)"\s*:', read_text_any(p)) for p in pkgs)
        return publishable and not runnable

    def _apply_node_era(self, info: StackInfo, repo_dir: Path) -> StackInfo:
        """Old JS projects (node-sass, ts-node loaders, webpack 4) break on a much newer Node: containerize them."""
        from backend.services.env_manager import EnvManager
        from backend.services.node_pm import (CONTAINERIZE_BEHIND_MAJORS, containerize_node_service,
                                              native_node_major, required_node_major)
        native = native_node_major()
        date = EnvManager.repo_commit_date(repo_dir)
        changed = []
        for svc in info.services or []:
            if not (svc.get("install_command") or "").split()[:1] in (["npm"], ["yarn"], ["pnpm"]):
                continue
            pkg_dir = (repo_dir / (svc.get("working_dir") or ".")).resolve()
            need = required_node_major(pkg_dir, date)
            if need and (native is None or native - need >= CONTAINERIZE_BEHIND_MAJORS):
                svc.update(containerize_node_service(svc, repo_dir, need))
                changed.append(svc)
        if len(info.services or []) == 1 and changed:
            info.install_command, info.run_command = changed[0]["install_command"], changed[0]["run_command"]
            info.framework = changed[0]["framework"]
        return info

    def _analyze_raw(self, repo_dir: Path, port: int = 8000) -> StackInfo:
        has_dockerfile = (repo_dir / "Dockerfile").exists() or (repo_dir / "docker-compose.yml").exists()
        detected_env_vars = self.scan_env_variables(repo_dir)
        detected_ai_reqs = self.scan_ai_requirements(repo_dir)

        common_markers = [
            "requirements.txt", "pyproject.toml", "Pipfile", "setup.py",
            "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
            "index.html", "main.py", "app.py", "manage.py", "server.js", "index.js",
            "src/app.py", "src/main.py", "app/main.py",
            "backend/requirements.txt", "backend/main.py", "backend/app.py",
            "frontend/package.json", "client/package.json", "web/package.json",
            "Dockerfile", "docker-compose.yml", ".env", ".env.example"
        ]
        found_markers = [m for m in common_markers if (repo_dir / m).exists()]

        # 1. Check Python Backend (root or a conventional service subfolder)
        py_sub = find_python_service_dir(repo_dir)

        if py_sub:
            py_dir = (repo_dir / py_sub).resolve() if py_sub != "." else repo_dir
            py_working_dir = py_sub
            py_stack = self._analyze_python(py_dir, port, has_dockerfile, found_markers)

            services = [
                {
                    "id": "backend",
                    "role": "backend",
                    "name": f"Backend Service ({py_stack.framework.upper()})",
                    "framework": py_stack.framework,
                    "working_dir": py_working_dir,
                    "install_command": py_stack.install_command,
                    "run_command": py_stack.run_command,
                    "port": port,
                    "enabled": True
                }
            ]

            # Check if there is ALSO a Frontend service (e.g. frontend/package.json or root package.json)
            fe_default_port = 5173 if port != 5173 else 3000
            fe_service = self._detect_frontend_subservice(repo_dir, fe_default_port)
            if fe_service:
                services.append({
                    "id": "frontend",
                    "role": "frontend",
                    "name": fe_service["name"],
                    "framework": fe_service["framework"],
                    "working_dir": fe_service["working_dir"],
                    "install_command": fe_service["install_command"],
                    "run_command": fe_service["run_command"],
                    "port": fe_service["port"],
                    "enabled": True
                })

            py_stack.services = services
            py_stack.env_vars = detected_env_vars
            py_stack.ai_requirements = detected_ai_reqs
            return py_stack

        # 2. Check .NET (C# / F# / VB.NET / ASP.NET Core / Blazor)
        dotnet_stack = self._analyze_dotnet(repo_dir, port, has_dockerfile, found_markers, detected_env_vars)
        if dotnet_stack:
            dotnet_stack.ai_requirements = detected_ai_reqs
            return dotnet_stack

        # 2b. Rust / Go / Java / Ruby / PHP / Deno / bare Dockerfile (native or containerized toolchain)
        from backend.services.polyglot import analyze_polyglot
        poly_stack = analyze_polyglot(repo_dir, port, found_markers, detected_env_vars)
        if poly_stack and poly_stack.framework != "dockerfile":  # bare-Dockerfile build is the last resort below
            poly_stack.ai_requirements = detected_ai_reqs
            return poly_stack

        # 3. Check Node.js (root or frontend/client subfolders)
        package_json = repo_dir / "package.json"
        if package_json.exists():
            pkg_info = self._inspect_package_json(package_json, port)
            run_cmd = pkg_info["run_command"]
            svc = {
                "id": pkg_info["role"],
                "role": pkg_info["role"],
                "name": pkg_info["name"],
                "framework": pkg_info["framework"],
                "working_dir": ".",
                "install_command": pkg_info["install_command"],
                "run_command": run_cmd,
                "port": port,
                "enabled": True
            }
            return StackInfo(
                framework="node",
                is_standard=True,
                install_command=pkg_info["install_command"],
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                detected_files=found_markers,
                services=[svc],
                env_vars=detected_env_vars,
                ai_requirements=detected_ai_reqs
            )

        fe_sub = self._detect_frontend_subservice(repo_dir, port)
        if fe_sub:
            return StackInfo(
                framework=fe_sub["framework"],
                is_standard=True,
                install_command=fe_sub["install_command"],
                run_command=fe_sub["run_command"],
                has_dockerfile=has_dockerfile,
                detected_files=found_markers,
                services=[{**fe_sub, "enabled": True}],
                env_vars=detected_env_vars,
                ai_requirements=detected_ai_reqs
            )

        # 3. Check Static HTML / Web projects
        if (repo_dir / "index.html").exists():
            run_cmd = f"python -m http.server {port}"
            return StackInfo(
                framework="static_html",
                is_standard=True,
                install_command=None,
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint="index.html",
                detected_files=found_markers,
                services=[
                    {
                        "id": "frontend",
                        "role": "frontend",
                        "name": "Static HTML Web Server",
                        "framework": "static_html",
                        "working_dir": ".",
                        "install_command": None,
                        "run_command": run_cmd,
                        "port": port,
                        "enabled": True
                    }
                ],
                env_vars=detected_env_vars,
                ai_requirements=detected_ai_reqs
            )

        if poly_stack:  # only a Dockerfile was recognisable
            poly_stack.ai_requirements = detected_ai_reqs
            return poly_stack

        # 4. Unknown / Deep AI Mode
        return StackInfo(
            framework="unknown",
            is_standard=False,
            install_command=None,
            run_command=None,
            has_dockerfile=has_dockerfile,
            detected_files=found_markers,
            services=[],
            env_vars=detected_env_vars,
            ai_requirements=detected_ai_reqs
        )

    def _analyze_python(self, repo_dir: Path, port: int, has_dockerfile: bool, found_markers: List[str]) -> StackInfo:
        req_content = ""
        req_name = find_requirements(repo_dir)
        if req_name:
            req_content = read_text_any(repo_dir / req_name).lower()

        install_cmd = f"pip install -r {req_name}" if req_name else "pip install ."

        entry = self._find_entrypoint(repo_dir, ["main.py", "app.py", "wsgi.py", "run.py", "server.py"])
        entry_content = ""
        if entry and (repo_dir / entry).exists():
            entry_content = (repo_dir / entry).read_text(encoding="utf-8", errors="ignore").lower()

        # Detect FastAPI
        is_fastapi = "fastapi" in req_content or "fastapi" in entry_content
        if is_fastapi:
            fastapi_entry = self._find_entrypoint(repo_dir, ["main.py", "app.py", "server.py"]) or "main.py"
            module_path = fastapi_entry[:-3].replace("/", ".") if fastapi_entry.endswith(".py") else "main"
            run_cmd = f"uvicorn {module_path}:app --host 0.0.0.0 --port {port}"
            return StackInfo(
                framework="fastapi",
                is_standard=True,
                install_command=install_cmd,
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint=fastapi_entry,
                detected_files=found_markers
            )

        # Detect Flask
        is_flask = "flask" in req_content or "flask" in entry_content
        if is_flask:
            flask_entry = self._find_entrypoint(repo_dir, ["app.py", "main.py", "wsgi.py", "run.py"]) or "app.py"
            run_cmd = f"flask --app {flask_entry} run --host=0.0.0.0 --port={port}"
            return StackInfo(
                framework="flask",
                is_standard=True,
                install_command=install_cmd,
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint=flask_entry,
                detected_files=found_markers
            )

        # Detect Django
        django_entry = self._find_entrypoint(repo_dir, ["manage.py"])
        if django_entry:
            run_cmd = f"python {django_entry} runserver 0.0.0.0:{port}"
            return StackInfo(
                framework="django",
                is_standard=True,
                install_command=install_cmd,
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint=django_entry,
                detected_files=found_markers
            )

        # Detect PyWebView (Desktop Webview App)
        if "pywebview" in req_content or "import webview" in entry_content:
            target_entry = entry or "main.py"
            return StackInfo(
                framework="pywebview",
                is_standard=True,
                install_command=install_cmd,
                run_command=f"python {target_entry}",
                has_dockerfile=has_dockerfile,
                entrypoint=target_entry,
                detected_files=found_markers
            )

        # Detect Streamlit
        if "streamlit" in req_content or "import streamlit" in entry_content:
            target_entry = self._find_importing_file(
                repo_dir, ("import streamlit", "from streamlit"), ["streamlit_app.py", "app.py", "main.py", "Home.py"]
            ) or entry or "app.py"
            return StackInfo(
                framework="streamlit",
                is_standard=True,
                install_command=install_cmd,
                run_command=f"python -m streamlit run {target_entry} --server.port {port} --server.headless true",
                has_dockerfile=has_dockerfile,
                entrypoint=target_entry,
                detected_files=found_markers
            )

        # Detect Gradio
        if "gradio" in req_content or "import gradio" in entry_content:
            target_entry = self._find_importing_file(
                repo_dir, ("import gradio", "from gradio"), ["app.py", "main.py", "demo.py"]
            ) or entry or "app.py"
            return StackInfo(
                framework="gradio",
                is_standard=True,
                install_command=install_cmd,
                run_command=f"python {target_entry}",
                has_dockerfile=has_dockerfile,
                entrypoint=target_entry,
                detected_files=found_markers
            )

        # Generic Python
        if entry:
            run_cmd = f"python {entry} --port {port}" if "--port" in entry_content else f"python {entry}"
        else:
            run_cmd = None
        return StackInfo(
            framework="generic_python",
            is_standard=True if entry else False,
            install_command=install_cmd,
            run_command=run_cmd,
            has_dockerfile=has_dockerfile,
            entrypoint=entry,
            detected_files=found_markers
        )

    def _analyze_dotnet(
        self,
        repo_dir: Path,
        port: int,
        has_dockerfile: bool,
        found_markers: List[str],
        detected_env_vars: List[dict]
    ) -> Optional[StackInfo]:
        skip_dirs = {".git", "node_modules", "bin", "obj", ".venv", "venv", "dist", "build"}
        proj_files: List[Path] = []
        for ext in ("*.csproj", "*.fsproj", "*.vbproj"):
            try:
                for p in repo_dir.rglob(ext):
                    rel_parts = p.relative_to(repo_dir).parts
                    if len(rel_parts) > 5:
                        continue
                    if {part.lower() for part in rel_parts} & skip_dirs:
                        continue
                    proj_files.append(p)
            except Exception:
                pass

        if not proj_files:
            return None

        # Collect solution and project markers for UI display
        dotnet_markers = list(found_markers)
        try:
            for sln in list(repo_dir.glob("*.sln")) + list(repo_dir.glob("*.slnx")):
                if sln.name not in dotnet_markers:
                    dotnet_markers.append(sln.name)
        except Exception:
            pass
        if (repo_dir / "global.json").exists() and "global.json" not in dotnet_markers:
            dotnet_markers.append("global.json")

        non_test_projs = []
        for p in sorted(proj_files, key=lambda x: x.relative_to(repo_dir).as_posix()):
            rel_posix = p.relative_to(repo_dir).as_posix()
            rel_parts_lower = [pt.lower() for pt in p.relative_to(repo_dir).parts[:-1]]
            stem_lower = p.stem.lower()
            content = ""
            try:
                content = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                pass
            content_lower = content.lower()

            is_test = (
                any(pt in ("test", "tests", "specs", " benchmarks") for pt in rel_parts_lower)
                or stem_lower.endswith(("test", "tests", "spec", "specs", "integrationtests", "functionaltests", "unittests"))
                or "microsoft.net.test.sdk" in content_lower
                or "<istestproject>true</istestproject>" in content_lower
                or "xunit" in content_lower
                or "nunit" in content_lower
                or "mstest.testframework" in content_lower
            )
            if is_test:
                continue

            proj_dir = p.parent
            prog_cs = proj_dir / "Program.cs"
            prog_content = ""
            if prog_cs.exists():
                try:
                    prog_content = prog_cs.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    pass
            prog_lower = prog_content.lower()

            is_web_sdk = 'sdk="microsoft.net.sdk.web"' in content_lower or "sdk='microsoft.net.sdk.web'" in content_lower
            is_blazor_wasm = "microsoft.net.sdk.blazorwebassembly" in content_lower
            is_worker_sdk = "microsoft.net.sdk.worker" in content_lower
            is_web_host = (
                is_web_sdk
                or "webapplication.createbuilder" in prog_lower
                or "configurewebhostdefaults" in prog_lower
                or "webhost.createdefaultbuilder" in prog_lower
            )
            is_exe = (
                "<outputtype>exe</outputtype>" in content_lower
                or "<outputtype>winexe</outputtype>" in content_lower
                or (prog_cs.exists() and not is_web_host and not is_blazor_wasm)
            )

            has_ui = (
                (proj_dir / "Views").exists()
                or (proj_dir / "Pages").exists()
                or (proj_dir / "wwwroot").exists()
                or (proj_dir / "Components").exists()
                or "addcontrollerswithviews" in prog_lower
                or "addrazorpages" in prog_lower
                or "addserversideblazor" in prog_lower
                or "addrazorcomponents" in prog_lower
                or stem_lower in ("web", "webapp", "webui", "ui", "portal", "blazor", "client")
            )

            non_test_projs.append({
                "path": p,
                "rel_posix": rel_posix,
                "rel_dir": proj_dir.relative_to(repo_dir).as_posix() if proj_dir != repo_dir else ".",
                "name": p.stem,
                "stem_lower": stem_lower,
                "content_lower": content_lower,
                "is_web_host": is_web_host,
                "is_blazor_wasm": is_blazor_wasm,
                "is_worker_sdk": is_worker_sdk,
                "is_exe": is_exe,
                "has_ui": has_ui
            })

        if not non_test_projs:
            # Fallback if all projects looked like tests
            p = proj_files[0]
            rel_posix = p.relative_to(repo_dir).as_posix()
            rel_dir = p.parent.relative_to(repo_dir).as_posix() if p.parent != repo_dir else "."
            run_cmd = f"dotnet run --no-launch-profile --urls http://0.0.0.0:{port}"
            return StackInfo(
                framework="dotnet",
                is_standard=True,
                install_command="dotnet build",
                run_command=run_cmd,
                has_dockerfile=has_dockerfile,
                entrypoint=rel_posix,
                detected_files=dotnet_markers + [rel_posix],
                services=[{
                    "id": "backend",
                    "role": "backend",
                    "name": f".NET Service ({p.stem})",
                    "framework": "dotnet",
                    "working_dir": rel_dir,
                    "install_command": "dotnet build",
                    "run_command": run_cmd,
                    "port": port,
                    "enabled": True
                }],
                env_vars=detected_env_vars
            )

        # Exclude Blazor WebAssembly projects that are already hosted by an ASP.NET Core Web project
        web_host_contents = [item["content_lower"] for item in non_test_projs if item["is_web_host"]]
        web_candidates = []
        for item in non_test_projs:
            if item["is_web_host"]:
                web_candidates.append(item)
            elif item["is_blazor_wasm"]:
                wasm_fname = item["path"].name.lower()
                is_hosted = any(wasm_fname in wc for wc in web_host_contents)
                if not is_hosted:
                    web_candidates.append(item)

        # Sort web candidates: UI web apps (especially named 'Web') first, then APIs
        def _web_sort_key(item: dict):
            exact_web = 0 if item["stem_lower"] in ("web", "webapp", "webui") else 1
            ui_score = 0 if item["has_ui"] else 1
            depth = len(Path(item["rel_posix"]).parts)
            return (ui_score, exact_web, depth, item["rel_posix"])

        web_candidates.sort(key=_web_sort_key)

        for item in (web_candidates or non_test_projs)[:4]:
            if item["rel_posix"] not in dotnet_markers:
                dotnet_markers.append(item["rel_posix"])

        services: List[dict] = []
        if web_candidates:
            has_multiple_web = len(web_candidates) > 1
            used_ports = {7000, 7001}

            for idx, item in enumerate(web_candidates[:3]):
                if idx == 0:
                    svc_port = port
                else:
                    svc_port = port + idx
                    while svc_port in used_ports:
                        svc_port += 1
                used_ports.add(svc_port)

                if has_multiple_web and idx == 0 and item["has_ui"]:
                    role = "frontend"
                    svc_id = "frontend"
                    svc_name = f"ASP.NET Core Web UI ({item['name']})"
                else:
                    role = "backend" if idx == 0 or not item["has_ui"] else "worker"
                    svc_id = "backend" if (idx == 0 or (idx == 1 and services[0]["role"] == "frontend")) else f"dotnet_{idx + 1}"
                    svc_name = (
                        f"ASP.NET Core Web App ({item['name']})"
                        if item["has_ui"]
                        else f"ASP.NET Core API ({item['name']})"
                    )

                run_cmd = f"dotnet run --no-launch-profile --urls http://0.0.0.0:{svc_port}"
                services.append({
                    "id": svc_id,
                    "role": role,
                    "name": svc_name,
                    "framework": "dotnet",
                    "working_dir": item["rel_dir"],
                    "install_command": "dotnet build",
                    "run_command": run_cmd,
                    "port": svc_port,
                    "enabled": True
                })

            # Also check if there is a Node/SPA frontend in frontend/, client/, ClientApp/, etc.
            if not any(s["role"] == "frontend" for s in services):
                fe_default_port = 5173 if port != 5173 else 3000
                fe_service = self._detect_frontend_subservice(repo_dir, fe_default_port)
                if fe_service:
                    services.append({
                        "id": "frontend",
                        "role": "frontend",
                        "name": fe_service["name"],
                        "framework": fe_service["framework"],
                        "working_dir": fe_service["working_dir"],
                        "install_command": fe_service["install_command"],
                        "run_command": fe_service["run_command"],
                        "port": fe_service["port"],
                        "enabled": True
                    })

            primary = web_candidates[0]
            primary_svc = services[0]
            return StackInfo(
                framework="dotnet",
                is_standard=True,
                install_command=primary_svc["install_command"],
                run_command=primary_svc["run_command"],
                has_dockerfile=has_dockerfile,
                entrypoint=primary["rel_posix"],
                detected_files=dotnet_markers,
                services=services,
                env_vars=detected_env_vars
            )

        # Fallback: Console / Worker .NET project
        exe_candidates = [item for item in non_test_projs if item["is_exe"] or item["is_worker_sdk"]] or non_test_projs
        primary = exe_candidates[0]
        run_cmd = "dotnet run"
        return StackInfo(
            framework="dotnet",
            is_standard=True,
            install_command="dotnet build",
            run_command=run_cmd,
            has_dockerfile=has_dockerfile,
            entrypoint=primary["rel_posix"],
            detected_files=dotnet_markers,
            services=[{
                "id": "backend",
                "role": "backend",
                "name": f".NET Application ({primary['name']})",
                "framework": "dotnet",
                "working_dir": primary["rel_dir"],
                "install_command": "dotnet build",
                "run_command": run_cmd,
                "port": port,
                "enabled": True
            }],
            env_vars=detected_env_vars
        )
