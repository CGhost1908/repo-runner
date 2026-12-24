"""Fix #581: deponun Dockerfile'i derlenirken bir program sistem kitapligini bulamadi -> gecici kopyada apt adimi, tek deneme.

Kanit (ikp4success/shopasource 4c206d0, python:3.13-slim): `playwright/driver/node: error while loading shared libraries:
libatomic.so.1: cannot open shared object file`. Imajin yeni surumunde kitaplik artik gelmiyor; depo degismedi.
Depodaki dosyaya YAZILMAZ: degisik kopya Repo Runner klasorune konur, `docker build -f <kopya> .` ayni baglami kullanir.
Yalniz asagidaki tabloda acik adi olan Debian paketleri kurulur; dusen satirin asamasindaki FROM'un hemen ardina eklenir.
"""
import re
from pathlib import Path
from typing import Optional

RETRY_KEY = "dockerfile_lib_retry"
LIB_TO_DEBIAN = {
    "libatomic.so.1": "libatomic1",
    "libgomp.so.1": "libgomp1",
    "libstdc++.so.6": "libstdc++6",
    "libssl.so.3": "libssl3",
    "libz.so.1": "zlib1g",
    "libpq.so.5": "libpq5",
    "libexpat.so.1": "libexpat1",
    "libffi.so.8": "libffi8",
    "libglib-2.0.so.0": "libglib2.0-0",
    "libGL.so.1": "libgl1",
    "libnss3.so": "libnss3",
    "libsqlite3.so.0": "libsqlite3-0",
}
_MISSING = re.compile(r"error while loading shared libraries: (lib[\w.+-]+?\.so[\w.]*): cannot open shared object file")
_FAILED_LINE = re.compile(r"^\s*(\d+) \| >>> ")
_BUILD = re.compile(r"^docker build -t (rr_[a-z0-9]+) \.$")
_FROM = re.compile(r"^\s*FROM\s", re.IGNORECASE)


def _last_build(lines) -> list[str]:
    items = [str(x) for x in (lines or ())]
    return items[max((i for i, x in enumerate(items) if x.startswith("$ docker build ")), default=0):]


def patched(text: str, failed_line: int, packages: list[str]) -> Optional[str]:
    """Dusen satirin asamasina apt adimi eklenmis Dockerfile; FROM bulunamazsa None. apt yoksa/hatada derleme surer."""
    rows = text.splitlines()
    start = next((i for i in range(min(failed_line, len(rows)) - 1, -1, -1) if _FROM.match(rows[i])), None)
    if start is None or rows[start].rstrip().endswith("\\"):
        return None
    step = f"RUN (apt-get update && apt-get install -y --no-install-recommends {' '.join(packages)}) || true"
    return "\n".join([*rows[:start + 1], step, *rows[start + 1:]]) + "\n"


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path, base: Optional[Path] = None) -> Optional[tuple[dict, list[str]]]:
    """(yeni servis, eklenen paketler) ya da None. Donerse kopya yazilmis ve `run[RETRY_KEY]` dolmustur."""
    build = _BUILD.match(str(svc.get("install_command") or ""))
    if build is None or run.get(RETRY_KEY):
        return None
    items = _last_build(lines)
    packages = sorted({LIB_TO_DEBIAN[m.group(1)] for x in items if (m := _MISSING.search(x)) and m.group(1) in LIB_TO_DEBIAN})
    failed = next((int(m.group(1)) for x in items if (m := _FAILED_LINE.match(x))), None)
    if not packages or failed is None:
        return None
    target = (base or Path.home() / ".repo-runner" / "dockerfiles") / build.group(1) / "Dockerfile"
    try:
        text = patched((repo_dir / "Dockerfile").read_text(encoding="utf-8"), failed, packages)
        if text is None:
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    except (OSError, UnicodeDecodeError):
        return None
    run[RETRY_KEY] = packages
    return {**svc, "install_command": f'docker build -t {build.group(1)} -f "{target.as_posix()}" .'}, packages
