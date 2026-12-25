"""Fix #808: cok projeli Gradle deposunda Spring Boot uygulamasi alt projedeyse yalniz o proje derlenir ve calistirilir.

Imza: cezarykluczynski/stapi (fb4b9ee): kok build.gradle Boot eklentisini uygulamaz; 19 dk'lik derlemeden sonra
`Task 'run' not found in root project 'stapi' and its subprojects`. Uygulama `server` projesindedir ve eklenti surum
katalogundan gelir (`alias(libs.plugins.spring.boot)`). Maven'daki karsiligi #421'dir.
Tek aday sart: birden cok Boot projesi varsa ya da hicbiri yoksa karar verilmez, eski komut kalir.
"""
import re
import tomllib
from pathlib import Path
from typing import Optional

from backend.services.stack_info import read_text_any

BOOT = "org.springframework.boot"
_BUILD_FILES = ("build.gradle", "build.gradle.kts")
_INCLUDE = re.compile(r"^\s*include\b\s*\(?([^\n)]*(?:\n\s*['\"][^\n)]*)*)", re.M)
_QUOTED = re.compile(r"""['"]:?([\w.:-]+)['"]""")
_APPLY_FALSE = r"(?![^\n]*\bapply\s*\(?\s*false)"
_BOOT_ID = re.compile(r"""(?:\bid\s*\(?\s*|\bapply\s*\(?\s*plugin\s*[:=]\s*)['"]org\.springframework\.boot['"]""" + _APPLY_FALSE)
_ALIAS = re.compile(r"\balias\s*\(\s*libs\.plugins\.([\w.]+)\s*\)" + _APPLY_FALSE)
_SPRING_APP = re.compile(r"^\s*@SpringBootApplication\b", re.M)


def _text(folder: Path, names: tuple[str, ...]) -> str:
    for name in names:
        if (folder / name).is_file():
            try:
                return read_text_any(folder / name)
            except OSError:
                return ""
    return ""


def _boot_aliases(repo_dir: Path) -> set[str]:
    """Surum katalogunda Boot eklentisine karsilik gelen erisim adlari (`spring-boot` -> `spring.boot`)."""
    try:
        plugins = tomllib.loads(read_text_any(repo_dir / "gradle" / "libs.versions.toml")).get("plugins", {})
        ids = {name: (spec.split(":")[0] if isinstance(spec, str) else spec.get("id")) for name, spec in plugins.items()}
    except (OSError, ValueError, AttributeError):
        return set()
    return {re.sub(r"[-_]", ".", name) for name, plugin in ids.items() if plugin == BOOT}


def _applies_boot(text: str, aliases: set[str]) -> bool:
    return bool(_BOOT_ID.search(text)) or any(m.group(1) in aliases for m in _ALIAS.finditer(text))


def _is_application(folder: Path) -> bool:
    main = folder / "src" / "main"
    return any(_SPRING_APP.search(read_text_any(f)) for ext in ("java", "kt", "groovy") for f in main.rglob(f"*.{ext}"))


def boot_module(repo_dir: Path) -> Optional[str]:
    """Kokte Boot eklentisi yokken onu uygulayan TEK uygulama projesinin Gradle yolu (`:server`); belirsizse None."""
    aliases = _boot_aliases(repo_dir)
    if _applies_boot(_text(repo_dir, _BUILD_FILES), aliases):
        return None
    settings = re.sub(r"(?m)//.*$", "", _text(repo_dir, ("settings.gradle", "settings.gradle.kts")))
    names = {name for block in _INCLUDE.findall(settings) for name in _QUOTED.findall(block)}
    found = [name for name in sorted(names)
             if _applies_boot(_text(repo_dir.joinpath(*name.split(":")), _BUILD_FILES), aliases)
             and _is_application(repo_dir.joinpath(*name.split(":")))]
    return f":{found[0]}" if len(found) == 1 else None
