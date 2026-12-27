"""Fix #627: ayari compose'un bagladigi klasorde duran Dockerfile uygulamasina o klasor salt okunur verilir.

Kanit (opendatacube/datacube-ows 4c206d0): `DATACUBE_OWS_CFG=config.ows_test_cfg.ows_cfg`, `PYTHONPATH=/src`; modul imajda yok,
compose `${OWS_CFG_DIR}:${OWS_CFG_MOUNT_DIR}` (`./integration_tests/cfg:/src/config`) ile bagliyor. `docker run` bu baglamayi
yapmadigi icin ayar adi verilse de modul bulunamaz.

Yalniz su kosullarin hepsi varsa: komut koku Dockerfile imajini baglamasiz calistiriyor; servisin bir ortam degeri hedefin
icinde, kaynakta GERCEKTEN var olan bir dosyayi (yol ya da PYTHONPATH'teki modul adi) gosteriyor; Dockerfile o hedefe hicbir
sey kopyalamiyor. Modul adiyla gosterilen ayarda compose'un PYTHONPATH'i de verilir (#443 bu adi genel olarak tasimaz).
Guvenlik: kaynak depo klonunun icinde olmak zorunda, depo koku ve `.git` verilmez, baglama hep `:ro`.
"""
import re
from pathlib import Path, PurePosixPath

from backend.services import path_guard, sidecars
from backend.services.compose_details import interpolate
from backend.services.compose_full_env import _is_app, _load, main_app_env
from backend.services.dockerfile_facts import _logical_lines

_TARGET = re.compile(r"/[\w.-]+(?:/[\w.-]+)*")
_MODULE = re.compile(r"\w+(?:\.\w+)+(?::\w+)?")
_SYSTEM = ("bin", "boot", "dev", "etc", "lib", "lib64", "proc", "run", "sbin", "sys", "usr", "var")


def _copies_over(dockerfile: str, target: PurePosixPath) -> bool:
    """Dockerfile hedefin kendisine ya da ustundeki bir klasore dosya koyuyor mu (cozulemeyen hedef -> evet)."""
    workdir = PurePosixPath("/")
    for line in _logical_lines(dockerfile):
        word, _, rest = line.strip().partition(" ")
        if word.upper() == "FROM":
            workdir = PurePosixPath("/")
        if word.upper() not in ("WORKDIR", "COPY", "ADD") or not rest.split():
            continue
        last = rest.split()[-1].strip("\"'[],")
        if "$" in last:
            return True
        dest = workdir / last
        if word.upper() == "WORKDIR":
            workdir = dest
        elif dest == target or dest in target.parents or target in dest.parents:
            return True
    return False


def _refers(value: str, source: Path, target: PurePosixPath, search: list[str]) -> bool:
    """Deger, hedefin icinden kaynakta var olan bir dosyayi mi gosteriyor."""
    if value.startswith("/"):
        path = PurePosixPath(value)
        if path == target:
            return True
        return target in path.parents and ".." not in path.parts and (source / path.relative_to(target)).is_file()
    if not source.is_dir() or not _MODULE.fullmatch(value) or str(target.parent) not in search:
        return False
    package, *rest = value.split(":")[0].split(".")
    return package == target.name and any((source.joinpath(*rest[:n])).with_suffix(".py").is_file() for n in range(1, len(rest) + 1))


def _binds(svc: dict, repo_dir: Path, compose_dir: Path, variables: dict[str, str]):
    volumes = svc.get("volumes")
    for vol in volumes if isinstance(volumes, list) else []:
        source, target = (vol.get("source"), vol.get("target")) if isinstance(vol, dict) else (
            interpolate(vol, variables).split(":") + [""])[:2]
        source, target = interpolate(source or "", variables), interpolate(target or "", variables).rstrip("/")
        if not source.startswith("./") or not _TARGET.fullmatch(target) or PurePosixPath(target).parts[1] in _SYSTEM:
            continue
        rel = (compose_dir / source).relative_to(repo_dir).as_posix() if path_guard.is_inside(repo_dir, compose_dir / source) else ".."
        path = path_guard.resolve_inside(repo_dir, rel)
        if path and path.exists() and path != repo_dir.resolve() and ".git" not in path.relative_to(repo_dir.resolve()).parts:
            yield path, PurePosixPath(target)


def args(cmd: list[str], repo_dir: Path) -> list[str]:
    """`docker run`a eklenecek `-v kaynak:hedef:ro` (gerekiyorsa `-e PYTHONPATH=...`) parcalari; kosullar yoksa []."""
    compose = next((repo_dir / f for f in sidecars.COMPOSE_FILES if (repo_dir / f).is_file()), None)
    dockerfile = repo_dir / "Dockerfile"
    if compose is None or not dockerfile.is_file() or not cmd[-1].startswith("rr_") or {"-v", "--volume", "--mount"} & set(cmd):
        return []
    apps = [s for s in _load(compose).values() if _is_app(s, compose.parent)]
    if len(apps) != 1:
        return []
    env = main_app_env(repo_dir, "/app")
    search = env.get("PYTHONPATH", "").split(":")
    try:
        text = dockerfile.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    out, by_module = [], False
    for source, target in _binds(apps[0], repo_dir, compose.parent, sidecars.compose_variables(repo_dir)):
        named = [v for v in env.values() if _refers(v, source, target, search)]
        if named and not _copies_over(text, target):
            out += ["-v", f"{source.as_posix()}:{target}:ro"]
            by_module |= any(not v.startswith("/") for v in named)
    if by_module and not any(t.startswith("PYTHONPATH=") for t in cmd):
        out += ["-e", f"PYTHONPATH={env['PYTHONPATH']}"]
    return out
