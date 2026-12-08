"""StackDetector parcasi: AI gereksinim taramasi ve yerel Ollama durumu."""
import json
import os
import re
import shutil
import urllib.request
from pathlib import Path
from typing import Optional, List

from backend.services.stack_info import (  # noqa: F401
    PY_PROJECT_FILES, PY_SERVICE_DIRS, StackInfo, find_python_service_dir, find_requirements, read_text_any,
)

# Fix #105: YAML taramasi sinirli ve dizin duzeyinde budamali (Acik is 31).
MAX_YAML_FILES = 60
MAX_YAML_BYTES = 256 * 1024
YAML_SKIP_DIRS = frozenset({
    ".venv", "venv", "env", "node_modules", "__pycache__", ".git", "dist", "build", "tests",
    "vendor", "bin", "obj", "target", ".tox", ".mypy_cache", ".idea", ".vs",
})
_YAML_EXTS = (".yaml", ".yml")
_YAML_PRIORITY_PREFIXES = ("docker-compose", "compose", "litellm", "config")


def _is_yaml_name(name: str) -> bool:
    return name.lower().endswith(_YAML_EXTS)


def _yaml_priority_candidates(repo_dir: Path) -> List[Path]:
    """Kokteki ve bir alt duzeydeki bilinen YAML adlari (compose/litellm/config, .github disi *ollama*)."""
    out: List[Path] = []

    def _files_in(d: Path, under_github: bool) -> None:
        try:
            names = sorted(e.name for e in os.scandir(d) if e.is_file())
        except OSError:
            return
        for n in names:
            if not _is_yaml_name(n):
                continue
            low = n.lower()
            if low.startswith(_YAML_PRIORITY_PREFIXES) or ("ollama" in low and not under_github):
                out.append(d / n)

    _files_in(repo_dir, False)
    try:
        subdirs = sorted(e.name for e in os.scandir(repo_dir) if e.is_dir())
    except OSError:
        subdirs = []
    for sd in subdirs:
        if sd.lower() in YAML_SKIP_DIRS:
            continue
        _files_in(repo_dir / sd, sd.lower() == ".github")
    return out


def _iter_yaml_files(repo_dir: Path):
    """Oncelikli adaylar, ardindan YAML_SKIP_DIRS'i dizin duzeyinde budayan os.walk."""
    seen: set[str] = set()
    for p in _yaml_priority_candidates(repo_dir):
        key = os.path.normcase(str(p))
        if key not in seen:
            seen.add(key)
            yield p
    for dirpath, dirnames, filenames in os.walk(repo_dir):
        dirnames[:] = sorted(d for d in dirnames if d.lower() not in YAML_SKIP_DIRS)
        for n in sorted(filenames):
            if not _is_yaml_name(n):
                continue
            p = Path(dirpath) / n
            key = os.path.normcase(str(p))
            if key in seen:
                continue
            seen.add(key)
            yield p


class AiScanMixin:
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
            base_low = low.split(":", 1)[0]
            if low in INVALID_MODEL_TOKENS or base_low in INVALID_MODEL_TOKENS:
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

        def _rel_parts_lower(path: Path) -> set[str]:
            try:
                parts = path.relative_to(repo_dir).parts
            except ValueError:
                parts = path.parts
            return {p.lower() for p in parts}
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
                if _rel_parts_lower(py_file) & SKIP_DIRS:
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
        # Fix #105: en cok MAX_YAML_FILES dosya, dosya basina en cok MAX_YAML_BYTES okunur.
        yaml_reads = 0
        try:
            for yml_file in _iter_yaml_files(repo_dir):
                if yaml_reads >= MAX_YAML_FILES:
                    break
                yaml_reads += 1
                try:
                    with open(yml_file, encoding="utf-8", errors="ignore") as fh:
                        txt = fh.read(MAX_YAML_BYTES)
                except (OSError, PermissionError):
                    continue
                rel_path = yml_file.relative_to(repo_dir).as_posix()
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
