"""Fix #427: yapilandirma sablonu kardes deponun derleme ciktisini gosteriyorsa o depo konteyner icinde derlenir.

penguin-statistics/widget-backend: `config.example.yml` `root: /path/to/penguin-statistics/widget-frontend/dist/` der, uygulama
`/path/to/.../index.html: no such file` ile coker. Deponun kendi Dockerfile'i ayni kardes depolari klonlayip derler.
Kural yalniz iki kanit birlikteyse calisir: sablondaki `/path/to/<sahip>/<depo>/<cikti>` yolu VE Dockerfile'daki ayni
GitHub deposunun `git clone` + Node derleme adimi. Klonlama ve derleme konteynerde, sablonun gosterdigi yolda yapilir;
ayar dosyasi degismez, ana makineye bir sey yazilmaz. Surum olarak varsayilan dal kullanilir.
"""
import re
from pathlib import Path

from backend.services.dotnet_docker import NODE_FULL, node_prelude
from backend.services.stack_info import read_text_any

_PLACEHOLDER = re.compile(r"/path/to/([\w-]+)/([\w-]+)/(?:dist|build|out|public)\b")
_STAGE = re.compile(r"^FROM\s", re.M | re.I)
_CLONE = re.compile(r"\bgit\s+clone\s+(?:--?[\w=-]+(?:\s+\d+)?\s+)*https://github\.com/([\w-]+)/([\w-]+?)(?:\.git)?(?=\s|$)", re.M)
_NODE_IMAGE = re.compile(r"^FROM\s+(?:--platform=\S+\s+)?node:(\d+)", re.M | re.I)
_BUILDS = (("yarn", re.compile(r"\byarn(?:\s+install)?\s*&&\s*yarn\s+(?:run\s+)?build\b"), "yarn install && yarn build"),
           (None, re.compile(r"\bnpm\s+(?:ci|install)\s*&&\s*npm\s+run\s+build\b"), "npm install && npm run build"))
_CONFIG_DIRS = (".", "config", "configs", "conf")
_CONFIG_EXTS = {".yml", ".yaml", ".toml", ".json", ".example", ".sample", ".dist", ".template"}
_NODE_16 = "16.20.2"  # NODE_FULL'da olmayan eski ana surum
NOTE = "Fix #427: ayar şablonunun gösterdiği kardeş depo(lar) konteynerde klonlanıp derlenir: "


def _placeholders(repo_dir: Path) -> list[tuple[str, str]]:
    found: dict[tuple[str, str], None] = {}
    for folder in _CONFIG_DIRS:
        base = repo_dir / folder
        for f in sorted(base.iterdir()) if base.is_dir() else ():
            if f.is_file() and not f.is_symlink() and f.suffix.lower() in _CONFIG_EXTS and f.stat().st_size < 200_000:
                found.update(dict.fromkeys(_PLACEHOLDER.findall(read_text_any(f))))
    return list(found)


def sibling_prelude(repo_dir: Path) -> tuple[str, str]:
    """(konteyner hazirlik adimi, not); iki kanit birlikte yoksa ("", "")."""
    dockerfile = repo_dir / "Dockerfile"
    wanted = _placeholders(repo_dir) if dockerfile.is_file() else []
    if not wanted:
        return "", ""
    text = read_text_any(dockerfile)
    node = _NODE_IMAGE.search(text)
    if not node:
        return "", ""
    steps, names, tools = [], [], set()
    for stage in _STAGE.split(text):
        for owner, repo in _CLONE.findall(stage):
            build = next(((tool, cmd) for tool, pattern, cmd in _BUILDS if pattern.search(stage)), None)
            if (owner, repo) not in wanted or not build:
                continue
            tools.add(build[0])
            path = f"/path/to/{owner}/{repo}"
            names.append(f"{owner}/{repo}")
            steps.append(f"(git clone --depth 1 https://github.com/{owner}/{repo} {path} && cd {path}"
                         f" && export CYPRESS_INSTALL_BINARY=0 && {build[1]} || echo 'UYARI: {owner}/{repo} derlenemedi')")
    if not steps:
        return "", ""
    version = NODE_FULL.get(int(node.group(1)), _NODE_16 if node.group(1) == "16" else NODE_FULL[max(NODE_FULL)])
    return "; ".join([node_prelude(version, "yarn" if "yarn" in tools else None), *steps]), NOTE + ", ".join(names)
