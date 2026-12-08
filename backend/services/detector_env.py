"""StackDetector parcasi: Ortam degiskeni taramasi (.env.example, config ve kaynak dosyalar)."""
import re
from pathlib import Path
from typing import List

from backend.services.stack_info import (  # noqa: F401
    PY_PROJECT_FILES, PY_SERVICE_DIRS, StackInfo, find_python_service_dir, find_requirements, read_text_any,
)


def _parse_env_value(raw: str) -> str:
    """Parse a raw .env value, preserving '#' inside quotes and stripping trailing inline comments."""
    s = (raw or "").lstrip()
    if s and s[0] in ('"', "'"):
        quote = s[0]
        end = s.find(quote, 1)
        if end != -1:
            return s[1:end]
        return s[1:]
    return s.split("#", 1)[0].strip()


class EnvScanMixin:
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
                            k, v = m.group(1), _parse_env_value(m.group(2))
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
                                k, v = m.group(1), _parse_env_value(m.group(2))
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

        def _rel_parts_lower(path: Path) -> set[str]:
            try:
                parts = path.relative_to(repo_dir).parts
            except ValueError:
                parts = path.parts
            return {p.lower() for p in parts}
        py_count = 0
        try:
            for py_file in repo_dir.rglob("*.py"):
                if _rel_parts_lower(py_file) & SKIP_DIRS:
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
                    if _rel_parts_lower(fe_file) & SKIP_DIRS:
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
