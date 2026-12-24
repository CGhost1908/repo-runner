"""Fix #357: a Django repo that does not commit its migration files (`**/migrations/*` in .gitignore) declares in its own
compose/README/Makefile that `manage.py makemigrations` is part of starting it. Runner started `runserver` straight away and
Django died on `ValueError: Dependency on app with no migrations: authentication` (activist-org/activist).

Rule: when (a) the run command is `python <manage.py> runserver ...`, (b) the repo's own files (compose, README, Makefile,
justfile, Dockerfile, shell scripts at the root) run `manage.py makemigrations`, and (c) at least one app with models has no
migration file, then `makemigrations --noinput` and `migrate --noinput` run once before the server, in the same environment
(including the moved sidecar database port). The caller only does this when a Runner-owned throw-away sidecar database was
started, so a real or remote database is never migrated. Any missing signal -> None, behaviour unchanged. Nothing is
invented: no superuser, no fixtures, no settings or credentials are touched.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.django_migrate_retry import _RUNSERVER

_DECLARES = re.compile(r"manage\.py\s+makemigrations\b")
_DOC_NAMES = ("README.md", "README.rst", "README.txt", "readme.md", "Makefile", "makefile", "justfile", "Justfile",
              "Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
_SKIP_DIRS = {".git", ".venv", "venv", "env", "node_modules", "site-packages", "__pycache__", "static", "media", "tests",
              "test", "docs", "build", "dist"}
_MAX_BYTES = 400_000


def declares_makemigrations(repo_dir: Path, svc_dir: Path) -> bool:
    """True when a root/service-level doc, build or compose file runs `manage.py makemigrations`."""
    seen = set()
    for folder in (repo_dir, svc_dir):
        names = list(_DOC_NAMES) + [p.name for p in folder.glob("*.sh")] if folder.is_dir() else []
        for name in names:
            path = folder / name
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            try:
                if path.stat().st_size <= _MAX_BYTES and _DECLARES.search(path.read_text(encoding="utf-8", errors="ignore")):
                    return True
            except OSError:
                continue
    return False


def _has_models(app: Path) -> bool:
    return (app / "models.py").is_file() or (app / "models" / "__init__.py").is_file()


def apps_missing_migrations(svc_dir: Path) -> list[str]:
    """Top-level apps (a folder with `models`) that have no `migrations/0*.py` file."""
    out = []
    if not svc_dir.is_dir():
        return out
    for app in sorted(p for p in svc_dir.iterdir() if p.is_dir() and p.name not in _SKIP_DIRS and not p.name.startswith(".")):
        if not _has_models(app):
            continue
        mig = app / "migrations"
        if not (mig.is_dir() and any(f.name[:1].isdigit() and f.suffix == ".py" for f in mig.iterdir())):
            out.append(app.name)
    return out


def plan(run_command: Optional[str], repo_dir: Path, svc_dir: Path) -> Optional[list[str]]:
    """`[makemigrations, migrate]` commands (python <manage.py> ... --noinput) or None when any signal is missing."""
    m = _RUNSERVER.match(run_command or "")
    if not m or not apps_missing_migrations(svc_dir) or not declares_makemigrations(repo_dir, svc_dir):
        return None
    manage = m.group(1)
    return [f"python {manage} makemigrations --noinput", f"python {manage} migrate --noinput"]
