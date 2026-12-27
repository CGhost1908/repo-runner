"""Fix #851: depo `vector` uzantisini kuruyorsa duz `postgres` yan servisi, onu iceren resmi pgvector imajiyla acilir.

Kanit (openstax/openstax-cms e056811): tahmin edilen `postgres:16-alpine` ile `migrate` -> `extension "vector" is not available`,
kok 500. Uzantiyi deponun kendi gecisi kuruyor (`ai_assist/migrations/0001_initial.py: VectorExtension()`), CI de
`pgvector/pgvector:pg16` kullaniyor. pgvector imaji ayni ana surumun resmi postgres imajidir, yalniz uzanti eklenmistir.
Kural yalniz resmi `postgres` imajina ve izlenen kaynak dosyadaki kurulum satirina bakar; belge (.md) kanit sayilmaz.
"""
import re
import subprocess
from pathlib import Path

DEFAULT_MAJOR = 16
MAJORS = range(13, 19)  # pgvector/pgvector:pgNN olarak yayimlanan ana surumler
_IMAGE = re.compile(r"(?:docker\.io/)?(?:library/)?postgres(?::(\d+)?[\w.-]*)?")
_NEEDS = (r"VectorExtension\(|create extension (if not exists )?[\"'`]?vector\b|enable_extension\(? ?[\"']vector[\"']"
          r"|HasPostgresExtension\([\"']vector[\"']|extensions *= *\[[^]]*\bvector\b")
_SOURCES = ("*.py", "*.sql", "*.rb", "*.ts", "*.js", "*.mjs", "*.go", "*.php", "*.java", "*.kt", "*.rs", "*.cs", "*.ex", "*.exs", "*.prisma")


def _needs_vector(repo_dir: Path) -> bool:
    try:
        done = subprocess.run(["git", "grep", "-qiE", _NEEDS, "--", *_SOURCES], cwd=repo_dir, capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def _with_vector(image: str) -> str:
    match = _IMAGE.fullmatch(image)
    if not match:
        return image
    major = int(match.group(1) or DEFAULT_MAJOR)
    return f"pgvector/pgvector:pg{major}" if major in MAJORS else image


def follow(repo_dir: Path, services: list[dict]) -> list[dict]:
    """Ayni servisler; gerekiyorsa resmi postgres imaji pgvector karsiligiyla degismis yeni liste."""
    changed = [s if s.get("build") or not s.get("image") else {**s, "image": _with_vector(s["image"])} for s in services]
    return changed if changed != services and _needs_vector(repo_dir) else services
