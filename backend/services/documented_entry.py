"""Deponun kendi belgesindeki giris: uygulamayi saran baslatici betik (#557) ve arayuzun adres yolu (#558).

Kanit (therealpan/scout): README `python strumenti/avvia.py` ve `http://localhost:8710/scout` diyor; biz
`uvicorn app.web:app` calistirdik. Betik ayni `app` nesnesine arayuz sayfasini ekleyip sunuyor; kok adres 404 verdi.
"""
import re
from dataclasses import replace
from pathlib import Path
from typing import Optional

import httpx

from backend.services.stack_info import StackInfo, read_text_any

_ASGI_COMMAND = re.compile(r"^(?:python\s+-m\s+)?uvicorn\s+([\w.]+):(\w+)(?=\s|$)")
_LOCAL_PAGE = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0)(?::\d{2,5})?(/[\w\-./]*)")
# Arayuz degil: API kokleri, belgeler, saglik uclari ve dosyalar
_NOT_A_PAGE = re.compile(r"^/(?:api|v\d+|docs|redoc|swagger(?:-ui)?|openapi|graphql|graphiql|health\w*|status|metrics|ping|ready\w*|live\w*"
                         r"|mcp|sse|ws|webhook\w*|callback|auth/callback|oauth\w*|rpc|\.well-known)(?:/|$)|\.(?!html?$)\w{2,5}$", re.I)
MAX_PAGES = 6


def wrapped_asgi(repo_dir: Path, port: int, info: StackInfo) -> StackInfo:
    """Fix #557: belgede yazan betik, secilen ASGI nesnesini ice aktarip kendisi sunuyorsa giris o betiktir."""
    match = _ASGI_COMMAND.match(info.run_command or "")
    if not match or len(info.services or []) > 1:
        return info
    from backend.services.detector_langs import _apply_fixed_port
    from backend.services.python_entry import declared_scripts
    module, name = match.groups()
    imports = re.compile(rf"^from\s+{re.escape(module)}\s+import\s+(?:\([^)]*|[^\n#]*)\b{name}\b", re.M)
    serves = re.compile(rf"\buvicorn\.run\(\s*(?:app\s*=\s*)?{name}\b")
    for kind, rel in declared_scripts(repo_dir):
        text = read_text_any(repo_dir / rel) if kind == "python" else ""
        if not imports.search(text) or not serves.search(text):
            continue
        run = f"python {rel}"
        note = f"Fix #557: belgede yazan {rel} aynı {module}:{name} uygulamasını sararak sunuyor; giriş olarak o seçildi"
        ported = _apply_fixed_port(repo_dir, replace(
            info, run_command=run, entrypoint=rel, detected_files=[*(info.detected_files or []), note]), port)
        own_port = ported.port or port
        return replace(ported, services=[{**s, "run_command": ported.run_command, "port": own_port}
                                         for s in info.services or []])
    return info


def page_paths(repo_dir: Path) -> list[str]:
    """README'deki yerel adreslerin arayuz yollari (`/scout`); kok adres de yaziyorsa ya da cok fazlaysa bos."""
    readme = next((repo_dir / n for n in ("README.md", "readme.md", "Readme.md", "README.rst", "README")
                   if (repo_dir / n).is_file()), None)
    if readme is None:
        return []
    paths = {p.rstrip("./") or "/" for p in _LOCAL_PAGE.findall(read_text_any(readme))}
    pages = sorted(p for p in paths if not _NOT_A_PAGE.search(p))
    return pages if "/" not in pages and len(pages) <= MAX_PAGES else []


async def _serves_page(client: httpx.AsyncClient, port: int, path: str) -> bool:
    for host in ("127.0.0.1", "localhost"):
        try:
            answer = await client.get(f"http://{host}:{port}{path}", headers={"Accept": "text/html"})
        except httpx.HTTPError:
            continue
        return answer.status_code < 400 and "html" in answer.headers.get("content-type", "")
    return False


async def open_path(repo_dir: Path, port: int) -> Optional[str]:
    """Fix #558: kok 404 veriyorsa belgedeki yol; yalniz o yol gercekten HTML sayfa donduruyorsa.

    Fix #775: README baska hizmetlerin adresini de yazabilir (RustyRAG: `/static/chat.html`, `/ui`); bu uygulamanin sundugu
    TEK sayfa secilir, birden coksa hicbiri."""
    pages = page_paths(repo_dir)
    if not pages:
        return None
    from backend.services.companion_frontend import root_is_missing
    if not await root_is_missing(port):
        return None
    async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
        served = [p for p in pages if await _serves_page(client, port, p)]
    return served[0] if len(served) == 1 else None
