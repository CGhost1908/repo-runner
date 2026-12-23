"""Fix #214: uretilmemis Prisma istemcisi (`prisma generate`) uygulama baslamadan once uretilir.

Neden: `prisma generate` ciktisi (`node_modules/.prisma/client` ya da schema'daki `output` dizini) depoda yoktur; kurulum
da kendiliginden uretmez (postinstall yoksa). Uygulama `Property 'user' does not exist on type 'PrismaService'` ya da
`Cannot find package '@src/generated'` ile duser (palavido-dev/gratis-gis, Nerimity/nerimity-server).

Kural yalniz kesin sinyalde calisir; belirsizlikte komut ayni kalir:
  * tam bir aday paket: `prisma/schema.prisma` (ya da `schema.prisma`) var, tek `generator` blogu ve saglayicisi
    `prisma-client(-js)`, package.json'da hem `prisma` hem `@prisma/client` bagimlilik;
  * aday ya calistirilan paketin kendisidir ya da calistirilan paket bir workspace kokuyse TEK bir uye paketidir
    (birden cok aday -> degisiklik yok);
  * yasam dongusu betiklerinde (postinstall/prepare/predev/dev/start/build...) `prisma` ya da `generate` gecmiyor,
    turbo.json `generate` icermiyor, `output` dizini zaten dolu degil.
Yalniz komut dizesi uretilir; dosya sistemine yazilmaz.
"""
import json
import re
from pathlib import Path
from typing import Optional

_GENERATOR = re.compile(r"^\s*generator\s+\w+\s*\{(.*?)^\s*\}", re.S | re.M)
_PROVIDER = re.compile(r'^\s*provider\s*=\s*"([^"]+)"', re.M)
_OUTPUT = re.compile(r'^\s*output\s*=\s*"([^"]+)"', re.M)
_LIFECYCLE = ("preinstall", "install", "postinstall", "prepare", "predev", "dev", "prestart", "start", "prebuild", "build")
_HINT = re.compile(r"prisma|generate", re.I)
_PM_OK = ("npm", "yarn", "pnpm")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _pkg_data(pkg_dir: Path) -> dict:
    try:
        data = json.loads(_read(pkg_dir / "package.json"))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _deps(data: dict) -> set[str]:
    out: set[str] = set()
    for key in ("dependencies", "devDependencies"):
        if isinstance(data.get(key), dict):
            out.update(data[key])
    return out


def _schema_file(pkg_dir: Path) -> Optional[Path]:
    found = [p for p in (pkg_dir / "prisma" / "schema.prisma", pkg_dir / "schema.prisma") if p.is_file()]
    return found[0] if len(found) == 1 else None


def _generator_output(pkg_dir: Path) -> Optional[tuple[Path, Optional[Path]]]:
    """(schema, cikti dizini ya da None=varsayilan) -- tek `prisma-client(-js)` generator'u ve gerekli bagimliliklar yoksa None."""
    schema = _schema_file(pkg_dir)
    if schema is None or not {"prisma", "@prisma/client"} <= _deps(_pkg_data(pkg_dir)):
        return None
    blocks = _GENERATOR.findall(_read(schema))
    if len(blocks) != 1:
        return None
    prov = _PROVIDER.search(blocks[0])
    if not prov or prov.group(1) not in ("prisma-client", "prisma-client-js"):
        return None
    out = _OUTPUT.search(blocks[0])
    return schema, ((schema.parent / out.group(1)) if out else None)


def _lifecycle_mentions_prisma(pkg_dir: Path) -> bool:
    scripts = _pkg_data(pkg_dir).get("scripts")
    if not isinstance(scripts, dict):
        return False
    return any(isinstance(scripts.get(k), str) and _HINT.search(scripts[k]) for k in _LIFECYCLE)


def _non_empty_dir(d: Path) -> bool:
    try:
        return d.is_dir() and any(d.iterdir())
    except OSError:
        return False


def prisma_candidate(pkg_dir: Path) -> Optional[tuple[Path, Optional[str]]]:
    """(aday paket dizini, uye ise paket adi) -- tek ve kesin aday yoksa None. pkg_dir = calistirilan package.json'un dizini."""
    from backend.services.detector_node import _pkg_name, _workspace_package_jsons, _ws_json
    if _generator_output(pkg_dir) is not None:
        return pkg_dir, None
    data = _ws_json(pkg_dir / "package.json")
    is_root = (pkg_dir / "pnpm-workspace.yaml").is_file() or bool(data.get("workspaces"))
    if not is_root:
        return None
    found = [m.parent for m in _workspace_package_jsons(pkg_dir) if m.parent != pkg_dir and _generator_output(m.parent)]
    if len(found) != 1:
        return None
    name = _pkg_name(found[0] / "package.json")
    return (found[0], name) if name else None


def generate_command(pm: str, name: Optional[str]) -> str:
    if name is None:
        return {"npm": "npx --no-install prisma generate", "pnpm": "pnpm exec prisma generate",
                "yarn": "yarn run prisma generate"}[pm]
    return {"npm": f"npm exec -w {name} -- prisma generate", "pnpm": f"pnpm --filter {name} exec prisma generate",
            "yarn": f"yarn workspace {name} run prisma generate"}[pm]


def with_prisma_generate(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #214: uretilmemis Prisma istemcisi varsa komutun basina `prisma generate` eklenir; belirsizse komut ayni kalir."""
    from backend.services.detector_node import _ENV_PREFIX_RE, _WS_PKG_NAME
    if not run_cmd or pm not in _PM_OK or re.search(r"prisma\s+generate", run_cmd):
        return run_cmd
    pkg_dir = pkg_path.parent
    cand = prisma_candidate(pkg_dir)
    if cand is None:
        return run_cmd
    cand_dir, name = cand
    if name is not None and not _WS_PKG_NAME.match(name):
        return run_cmd
    if _lifecycle_mentions_prisma(cand_dir) or (cand_dir != pkg_dir and _lifecycle_mentions_prisma(pkg_dir)):
        return run_cmd
    if "generate" in _read(pkg_dir / "turbo.json"):
        return run_cmd
    out_dir = (_generator_output(cand_dir) or (None, None))[1]
    if out_dir is not None and _non_empty_dir(out_dir):
        return run_cmd
    env = _ENV_PREFIX_RE.match(run_cmd)
    rest = run_cmd[env.end():] if env else run_cmd
    return f"{env.group(0) if env else ''}{generate_command(pm, name)} && {rest}"
