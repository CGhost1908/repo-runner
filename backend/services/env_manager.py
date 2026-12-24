import json
import os
import re
import shlex
import sys
import time
import threading
import tomllib
import fnmatch
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional

from backend.services import path_guard
from backend.services import native_tools
from backend.services.env_template_names import ENV_TEMPLATE_FILES
from backend.services.node_pm import resolve_node_cmd
from backend.services.process_runner import UnsafeShimArgsError, _shim_char_label, unsafe_shim_args
from backend.services.stack_info import REPO_SKIP_DIRS, iter_repo_files

# Repos touched more recently than this already match today's package versions
TEMPORAL_MIN_AGE_DAYS = 120
PRE_REQUIREMENTS = "pre-requirements.txt"

# Fix #189: pnpm deposundan (store) proje klasorune dosya kopyalanamadi/alinamadi
PNPM_STORE_IMPORT_RE = re.compile(r"ERR_PNPM_ENOENT[^\n]*copyfile|failed to import \"[^\n]*pnpm[\\/]+store", re.I)

DOCKER_MISSING_MSG = ("[ERROR] Ortamsal: Docker bulunamadı (docker komutu PATH'te yok); "
                      "Docker Desktop kurulu ve çalışır olmalı.")


# Fix #152: setuptools'un flat-layout kesfinde kendiliginden disladigi adlar (setuptools.discovery)
_FLAT_EXCLUDE_DIRS = (
    "ci", "bin", "debian", "doc", "docs", "documentation", "manpages", "news", "newsfragments",
    "changelog", "changelogs", "example", "examples", "scripts", "tools", "util", "utils", "python",
    "test", "tests", "venv", "env", "requirements", "tasks", "fabfile", "site_scons", "build", "dist",
    "benchmark", "benchmarks", "exercise", "exercises", "htmlcov", "[._]*",
)
_FLAT_EXCLUDE_MODULES = (
    "setup", "conftest", "test", "tests", "example", "examples", "build", "toxfile", "noxfile",
    "pavement", "dodo", "tasks", "fabfile", "[Ss][Cc]onstruct", "conanfile", "manage", "benchmark",
    "benchmarks", "exercise", "exercises", "htmlcov", "[._]*",
)
# Arac klasorleri setuptools'ta aday sayilsa da yanlis pozitif uretmesin (kuralin guvenli yonu: aday azalir)
_FLAT_TOOL_DIRS = frozenset({"node_modules", "site-packages", "__pycache__", "vendor", "obj", "target"})
_FIX152_REQ_NAME = "repo-runner-fix152-requirements.txt"


def _read_pyproject(repo_dir: Path) -> Optional[dict]:
    """pyproject.toml'u oku; dosya yok/okunamaz/bozuksa None (bugunku davranis korunur)."""
    try:
        return tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError):
        return None


def _plain_pip_install_extras(tokens: list[str]) -> Optional[list[str]]:
    """`pip install .` (+ duz ek paket adlari) ise ek paketleri dondur; baska her bicim icin None."""
    if not tokens:
        return None
    head = tokens[0].lower()
    if head in ("pip", "pip3"):
        pip_args = tokens[1:]
    elif head in ("python", "python3", "py") and len(tokens) >= 3 and tokens[1] == "-m" and tokens[2].lower() in ("pip", "pip3"):
        pip_args = tokens[3:]
    else:
        return None
    if not pip_args or pip_args[0].lower() != "install":
        return None
    rest = pip_args[1:]
    if rest.count(".") != 1 or any(t.startswith("-") for t in rest):
        return None
    extras = [t for t in rest if t != "."]
    if any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-\[\],<>=!~;]*", t) for t in extras):
        return None
    return extras


_PIP_VALUE_OPTS = frozenset({"-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url",
                             "--extra-index-url", "-f", "--find-links", "-t", "--target", "--prefix", "--root",
                             "--python", "--platform", "--implementation", "--abi", "--only-binary", "--no-binary"})
_PLAIN_PIP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9._,-]+\])?(?:[=~<>!]=?\S*)?")
_NOT_PACKAGE_SUFFIX = (".txt", ".toml", ".cfg", ".whl", ".zip", ".gz", ".in", ".json", ".yml", ".yaml")


def _norm_pkg(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def extra_pip_packages(tokens: list[str]) -> list[str]:
    """Fix #595: `pip install -r requirements.txt uvicorn` komutunda `-r` dosyasinin yaninda yazan duz paket adlari.

    Siki surum sabitleri derlenemeyince (Pillow/torch) esnek yeniden denemede yalniz requirements dosyasinin adlari kuruluyordu;
    komutun kendi ekledigi paket (algilayicinin fastapi icin yazdigi `uvicorn`) dusuyor, sunucu `No module named uvicorn` ile
    aciliyordu (streamlit-fastapi-model-serving 63cc551.log:403; AI-RVC f341548.log:7 -> :209 ayni dusme). Dosya, yol, URL, secenek
    ve secenek degerleri paket sayilmaz; ek paket yoksa [] (davranis ayni). Surum kisiti atilir (yeniden deneme zaten esnektir)."""
    idx = next((i for i, t in enumerate(tokens) if t.lower() == "install"), None)
    if idx is None:
        return []
    out: list[str] = []
    skip = False
    for tok in tokens[idx + 1:]:
        if skip:
            skip = False
        elif tok in _PIP_VALUE_OPTS:
            skip = True
        elif tok.startswith("-") or not _PLAIN_PIP_NAME.fullmatch(tok):
            continue
        else:
            name = re.split(r"[=~<>!]", tok)[0].strip()
            if name and not name.lower().endswith(_NOT_PACKAGE_SUFFIX) and not is_os_bound_requirement(name):
                out.append(name)
    return out


def _flat_layout_top_level(repo_dir: Path) -> tuple[list[str], list[str]]:
    """setuptools flat-layout'un kokte bulacagi (paketler, moduller); __init__.py aranmaz (PEP 420)."""
    pkgs: list[str] = []
    mods: list[str] = []
    try:
        entries = sorted(repo_dir.iterdir(), key=lambda e: e.name)
    except OSError:
        return pkgs, mods
    for e in entries:
        name = e.name
        try:
            is_dir, is_file = e.is_dir(), e.is_file()
        except OSError:
            continue
        if is_dir:
            if name.lower() in REPO_SKIP_DIRS or name.lower() in _FLAT_TOOL_DIRS:
                continue
            if "." in name or not name.isidentifier():
                continue
            if any(fnmatch.fnmatchcase(name, pat) for pat in _FLAT_EXCLUDE_DIRS):
                continue
            pkgs.append(name)
        elif is_file and name.endswith(".py"):
            mod = name[:-3]
            if mod.isidentifier() and not any(fnmatch.fnmatchcase(mod, pat) for pat in _FLAT_EXCLUDE_MODULES):
                mods.append(mod)
    return pkgs, mods


def _declares_non_package(data: dict) -> bool:
    """[tool.uv] package=false ya da [tool.poetry] package-mode=false: tek basina paket degil."""
    tool = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    uv_cfg = tool.get("uv") if isinstance(tool.get("uv"), dict) else {}
    poetry_cfg = tool.get("poetry") if isinstance(tool.get("poetry"), dict) else {}
    return uv_cfg.get("package") is False or poetry_cfg.get("package-mode") is False


def _poetry_has_installable_package(repo_dir: Path, data: dict, poetry: dict) -> bool:
    """Fix #340: Poetry'nin kuracagi paket var mi? `packages`/`include` bildirimi ya da proje adindan tureyen modul
    (kok ya da src/ altinda dizin ya da .py). Adi okunamazsa True (belirsizlikte bugunku `pip install .` korunur)."""
    if poetry.get("packages") or poetry.get("include"):
        return True
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    name = project.get("name") if isinstance(project.get("name"), str) else poetry.get("name")
    if not isinstance(name, str) or not name.strip():
        return True
    module = re.sub(r"[-.\s]+", "_", name.strip().lower())
    return any((base / module).is_dir() or (base / f"{module}.py").is_file()
               for base in (repo_dir, repo_dir / "src"))


def _is_non_package_project(repo_dir: Path, data: dict) -> tuple[bool, str]:
    """(paket degil mi, kisa neden). Belirsizlikte False: bugunku `pip install .` korunur."""
    if _declares_non_package(data):
        return True, "package=false / package-mode=false"
    tool0 = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    poetry0 = tool0.get("poetry")
    if isinstance(poetry0, dict) and not _poetry_has_installable_package(repo_dir, data, poetry0):
        return True, "[tool.poetry] var ama kurulabilir paket dizini yok (poetry install --no-root)"
    build = data.get("build-system")
    backend = build.get("build-backend") if isinstance(build, dict) else None
    if isinstance(backend, str) and backend.strip() and not backend.strip().startswith("setuptools"):
        return False, ""
    if (repo_dir / "setup.py").exists() or (repo_dir / "setup.cfg").exists():
        return False, ""
    tool = data.get("tool") if isinstance(data.get("tool"), dict) else {}
    st = tool.get("setuptools") if isinstance(tool.get("setuptools"), dict) else {}
    if any(k in st for k in ("packages", "py-modules", "py_modules", "package-dir", "package_dir")):
        return False, ""
    if (repo_dir / "src").is_dir():
        return False, ""
    pkgs, mods = _flat_layout_top_level(repo_dir)
    if len(pkgs) > 1:
        return True, f"flat-layout'ta {len(pkgs)} üst düzey paket adayı"
    if not pkgs and len(mods) > 1:
        return True, f"flat-layout'ta {len(mods)} üst düzey modül adayı"
    return False, ""


_POETRY_VERSION = re.compile(r"\d+(?:\.\d+)*")
_POETRY_PASSTHROUGH = re.compile(r"(?:>=|<=|==|!=|~=|>|<)\s*[A-Za-z0-9][A-Za-z0-9.*+!_-]*")
_POETRY_SAFE_KEYS = {"version", "extras", "markers", "optional", "allow-prereleases"}


def _poetry_constraint(spec: str) -> Optional[str]:
    """Poetry surum kisitini PEP 440 kisitina cevir ("" = kisitsiz); guvenle cevrilemezse None."""
    parts = []
    for raw in spec.split(","):
        part = raw.strip()
        if part in ("", "*"):
            continue
        if part[0] in "^~" and not part.startswith("~="):
            caret = part[0] == "^"
            m = _POETRY_VERSION.fullmatch(part[1:].strip())
            if not m:
                return None
            nums = [int(x) for x in m.group(0).split(".")]
            if caret:
                idx = next((i for i, n in enumerate(nums) if n), len(nums) - 1)
                upper = nums[:idx] + [nums[idx] + 1]
            else:
                upper = [nums[0] + 1] if len(nums) == 1 else [nums[0], nums[1] + 1]
            upper += [0] * (len(nums) - len(upper))
            parts += [">=" + m.group(0), "<" + ".".join(str(n) for n in upper)]
        elif _POETRY_PASSTHROUGH.fullmatch(part):
            parts.append(part.replace(" ", ""))
        elif _POETRY_VERSION.fullmatch(part) or re.fullmatch(r"\d+(?:\.\d+)*\.\*", part):
            parts.append("==" + part)
        else:
            return None
    return ",".join(parts)


def _poetry_dependencies(poetry: dict) -> tuple[Optional[list[str]], str]:
    """Fix #340: [tool.poetry.dependencies] (+ group.main) -> pip gereksinim satirlari (`poetry install --no-root`
    esdegeri: yalniz bagimliliklar). `python` anahtari ve optional girdiler atlanir; git/yol/url/coklu kisit ya da
    taninmayan anahtar varsa (None, neden): bugunku komut korunur."""
    sections = [poetry.get("dependencies")]
    groups = poetry.get("group")
    if isinstance(groups, dict) and isinstance(groups.get("main"), dict):
        sections.append(groups["main"].get("dependencies"))
    lines: list[str] = []
    for section in sections:
        if not isinstance(section, dict):
            continue
        for name, value in section.items():
            if not isinstance(name, str) or name.lower() == "python":
                continue
            if not _PIPFILE_NAME.fullmatch(name):
                return None, f"Poetry girdisi güvenle çevrilemedi ({name})"
            extras: list[str] = []
            markers, spec = "", "*"
            if isinstance(value, str):
                spec = value
            elif isinstance(value, dict):
                if any(k not in _POETRY_SAFE_KEYS for k in value):
                    return None, f"Poetry girdisi güvenle çevrilemedi ({name})"
                if value.get("optional") is True:
                    continue
                spec = value.get("version", "*")
                extras = value.get("extras") or []
                markers = value.get("markers") or ""
                if (not isinstance(spec, str) or not isinstance(extras, list) or not isinstance(markers, str)
                        or any(not isinstance(x, str) or not _PIPFILE_NAME.fullmatch(x) for x in extras)
                        or any(c in markers for c in "\r\n#")):
                    return None, f"Poetry girdisi güvenle çevrilemedi ({name})"
            else:
                return None, f"Poetry girdisi güvenle çevrilemedi ({name})"
            constraint = _poetry_constraint(spec) if "||" not in spec else None
            if constraint is None:
                return None, f"Poetry sürüm kısıtı çevrilemedi ({name})"
            line = name + (f"[{','.join(extras)}]" if extras else "") + constraint
            lines.append(f"{line} ; {markers.strip()}" if markers.strip() else line)
    if not lines:
        return None, "[tool.poetry.dependencies] boş ya da yok"
    return lines, ""


def _project_dependencies(data: dict) -> tuple[Optional[list[str]], str]:
    """[project].dependencies (statik, guvenli) ya da (None, neden)."""
    project = data.get("project")
    if not isinstance(project, dict):
        tool = data.get("tool") if isinstance(data.get("tool"), dict) else {}
        if isinstance(tool.get("poetry"), dict):
            return _poetry_dependencies(tool["poetry"])  # Fix #340
        return None, "[project] tablosu yok"
    dynamic = project.get("dynamic")
    if isinstance(dynamic, list) and "dependencies" in dynamic:
        return None, "dependencies `dynamic` içinde"
    deps = project.get("dependencies")
    if not isinstance(deps, list) or not deps:
        return None, "[project].dependencies boş ya da yok"
    clean: list[str] = []
    for d in deps:
        if not isinstance(d, str) or not d.strip() or d.lstrip().startswith("-") or "\n" in d or "\r" in d:
            return None, "bağımlılık satırı güvenle çevrilemedi"
        clean.append(d.strip())
    return clean, ""


_PIPFILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_PIPFILE_SPEC = re.compile(r"[<>=!~][A-Za-z0-9.*+!<>=~, -]*")
_PIPFILE_UNSAFE_KEYS = ("git", "path", "file", "editable", "ref", "index", "subdirectory", "hg", "svn", "bzr", "url")


def _pipfile_line(name, value, lock: bool) -> Optional[str]:
    """Pipfile / Pipfile.lock bir girdisini pip gereksinim satirina cevir; guvenle cevrilemezse None."""
    if not isinstance(name, str) or not _PIPFILE_NAME.fullmatch(name):
        return None
    spec, extras, markers = "", [], ""
    if isinstance(value, str):
        spec = "" if value.strip() in ("", "*") else value.strip()
    elif isinstance(value, dict):
        if any(k in value for k in _PIPFILE_UNSAFE_KEYS if k != "index") or value.get("index", "pypi") != "pypi":
            return None  # git/yol/ozel indeks: guvenle cevrilemez (varsayilan `pypi` indeksi serbest)
        version = value.get("version", "*")
        if not isinstance(version, str):
            return None
        spec = "" if version.strip() in ("", "*") else version.strip()
        extras = value.get("extras") or []
        if not isinstance(extras, list) or any(not isinstance(x, str) or not _PIPFILE_NAME.fullmatch(x) for x in extras):
            return None
        markers = value.get("markers") or ""
        if not isinstance(markers, str) or any(c in markers for c in "\r\n#"):
            return None
    else:
        return None
    if spec and not _PIPFILE_SPEC.fullmatch(spec):
        return None
    if spec and spec[0] not in "<>=!~":
        return None
    line = name + (f"[{','.join(extras)}]" if extras else "") + spec
    return f"{line} ; {markers.strip()}" if markers.strip() else line


def _pipfile_dependencies(repo_dir: Path) -> tuple[Optional[list[str]], str, str]:
    """Fix #245: Pipfile.lock `default` bolumu (yoksa Pipfile `[packages]`) -> pip gereksinim satirlari (statik).
    dev-packages alinmaz. Cikti (satirlar, neden, kaynak); git/yol/ozel indeks girdisi varsa ya da hicbir girdi
    yoksa satirlar None."""
    lock, pipfile = repo_dir / "Pipfile.lock", repo_dir / "Pipfile"
    section, use_lock = None, False
    try:
        if lock.is_file():
            default = json.loads(lock.read_text(encoding="utf-8")).get("default")
            if isinstance(default, dict) and default:
                section, use_lock = default, True
        if section is None and pipfile.is_file():
            packages = tomllib.loads(pipfile.read_text(encoding="utf-8")).get("packages")
            if isinstance(packages, dict) and packages:
                section = packages
    except (OSError, UnicodeDecodeError, ValueError, AttributeError):
        return None, "Pipfile/Pipfile.lock okunamadı", ""
    if not section:
        return None, "Pipfile'da [packages] yok", ""
    lines = []
    for name, value in section.items():
        line = _pipfile_line(name, value, use_lock)
        if line is None:
            return None, f"Pipfile girdisi güvenle çevrilemedi ({name})", ""
        lines.append(line)
    return lines, "", "Pipfile.lock" if use_lock else "Pipfile"


_ENV_ENTRY_SCRIPTS = ("dev", "start", "serve", "preview", "start:dev", "start:prod", "prestart", "predev", "build")
_ENV_FILE_SAFE = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_./-]*$")
_ENV_TEMPLATES = ENV_TEMPLATE_FILES  # Fix #361: + template.env / example.env / sample.env / env.*
_PM_SCRIPT_REF = re.compile(r"(?<![\w@/-])(?:npm|pnpm|yarn|bun)\s+(?:run(?:-script)?\s+)?([\w:.-]+)")


def _required_env_files(pkg_dir: Path) -> list[str]:
    """Fix #163: calistirma betiklerinin (zincir ve `npm run x` yonlendirmeleri dahil) zorunlu okudugu dosya yollari.
    `--env-file=<yol>` (node/tsx/bun), `dotenv -e <yol>`, `env-cmd -f <yol>`; `--env-file-if-exists` sayilmaz."""
    try:
        data = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return []
    found: list[str] = []
    seen: set[str] = set()

    def visit(name: str, depth: int) -> None:
        body = scripts.get(name)
        if name in seen or depth > 4 or not isinstance(body, str):
            return
        seen.add(name)
        for seg in re.split(r"&&|\|\||;|\|", body):
            try:
                toks = shlex.split(seg, posix=True)
            except ValueError:
                toks = seg.split()
            tool = ""
            for i, t in enumerate(toks):
                base = Path(t).name.lower()
                if base in ("dotenv", "dotenv-cli", "env-cmd"):
                    tool = base
                if t == "--":
                    tool = ""
                m = re.match(r"^--env-file(?:=(.*))?$", t)
                if m:
                    val = m.group(1) if m.group(1) is not None else (toks[i + 1] if i + 1 < len(toks) else "")
                    found.append(val)
                elif tool in ("dotenv", "dotenv-cli") and t == "-e" and i + 1 < len(toks):
                    found.append(toks[i + 1])
                elif tool == "env-cmd" and t in ("-f", "--file") and i + 1 < len(toks):
                    found.append(toks[i + 1])
            for ref in _PM_SCRIPT_REF.findall(seg):
                visit(ref, depth + 1)

    for entry in _ENV_ENTRY_SCRIPTS:
        visit(entry, 0)
    return list(dict.fromkeys(found))


def provision_required_env_files(pkg_dir: Path, log_cb=None, repo_root: Optional[Path] = None) -> list[Path]:
    """Fix #163: zorunlu okunan ama olmayan env dosyasini baslatmadan once olusturur (yanindaki .env.example/.sample/
    .template kopyasi, yoksa bos). Var olan dosyanin ustune yazilmaz; yol guvenli karakterlerden olusmali ve repo icinde kalmali."""
    root = repo_root or pkg_dir
    created: list[Path] = []
    for raw in _required_env_files(pkg_dir):
        if not _ENV_FILE_SAFE.match(raw) or raw.endswith("/") or ".." in raw.split("/"):
            if log_cb:
                log_cb(f"[ENV] Skipped unsafe env file path {raw!r}; not created.")
            continue
        target = pkg_dir / raw
        if not path_guard.is_inside(root, target) or not path_guard.is_inside(root, target.parent):
            if log_cb:
                log_cb(f"[ENV] Env file {raw!r} is outside the repository; not created.")
            continue
        if os.path.lexists(target) or not target.parent.is_dir():
            continue
        tpl_used = None
        content = ""
        for tpl in _ENV_TEMPLATES:
            tp = target.parent / tpl
            if tp.is_file() and path_guard.is_inside(root, tp):
                try:
                    content = tp.read_text(encoding="utf-8", errors="ignore")
                    tpl_used = tpl
                except OSError:
                    content = ""
                break
        if tpl_used is None:  # Fix #495: sablon `[{name, defaultValue, required}]` JSON listesi olabilir
            from backend.services import env_json_template
            content, json_name = env_json_template.content(target.parent)
            tpl_used = json_name or None
        try:
            with open(target, "x", encoding="utf-8") as fh:  # 'x': var olan dosyanin ustune asla yazmaz
                fh.write(content)
        except OSError:
            continue
        created.append(target)
        if log_cb:
            src = f"copied from {tpl_used}" if tpl_used else "empty file (no .env.example/.sample/.template)"
            log_cb(f"[ENV] Created required env file '{raw}' in '{pkg_dir.name}': {src}")
    return created


def _first_template(directory: Path, root: Path) -> tuple[str, str]:
    for tpl in _ENV_TEMPLATES:
        tp = directory / tpl
        if tp.is_file() and path_guard.is_inside(root, tp):
            try:
                return tp.read_text(encoding="utf-8", errors="ignore"), tpl
            except OSError:
                return "", ""
    return "", ""


def provision_workspace_env_files(repo_root: Path, log_cb=None) -> list[Path]:
    """Fix #249: workspace alt paketinin betigi zorunlu okudugu env dosyasini (`--env-file=.env`, dotenv -e ...)
    istiyor ve dosya yoksa, alt paketteki (yoksa kokteki) .env.example/.sample/.template kopyasiyla olusturur.
    Fix #163'ten farki: sablon yoksa dosya OLUSTURULMAZ (alt pakette bos dosya uydurulmaz); kok paketin
    kendisine dokunulmaz (o #163'un isi); var olan dosyanin ustune yazilmaz; deger uydurulmaz, yalniz sablon kopyalanir."""
    from backend.services.detector_node import _workspace_package_jsons  # gec ice aktarim: dongusel bagimlilik yok

    created: list[Path] = []
    if not (repo_root / "package.json").is_file():
        return created
    root_tpl = None
    for pkg in _workspace_package_jsons(repo_root):
        pkg_dir = pkg.parent
        if pkg_dir == repo_root or not path_guard.is_inside(repo_root, pkg_dir):
            continue
        for raw in _required_env_files(pkg_dir):
            if not _ENV_FILE_SAFE.match(raw) or raw.endswith("/") or ".." in raw.split("/"):
                continue
            target = pkg_dir / raw
            if (not path_guard.is_inside(repo_root, target) or not path_guard.is_inside(repo_root, target.parent)
                    or os.path.lexists(target) or not target.parent.is_dir()):
                continue
            content, tpl_used = _first_template(target.parent, repo_root)
            src_dir = pkg_dir.name
            if not tpl_used and raw == ".env":
                if root_tpl is None:
                    root_tpl = _first_template(repo_root, repo_root)
                content, tpl_used = root_tpl
                src_dir = "repo root"
            if not tpl_used:
                continue
            try:
                with open(target, "x", encoding="utf-8") as fh:
                    fh.write(content)
            except OSError:
                continue
            created.append(target)
            if log_cb:
                log_cb(f"[ENV] Created workspace env file '{raw}' in '{pkg_dir.name}': copied from {tpl_used} ({src_dir})")
    return created


_TOOL_CONFIGS = ("wrangler.jsonc", "wrangler.json", "wrangler.toml")
_TOOL_TEMPLATE_SUFFIXES = (".example", ".sample", ".template")


def provision_tool_config_from_template(repo_root: Path, log_cb=None) -> list[Path]:
    """Fix #266: kok package.json `wrangler`i anıyor (ör. postinstall `wrangler types`), hicbir wrangler yapilandirmasi
    yok ama bir `wrangler.jsonc|json|toml` + `.example/.sample/.template` sablonu var (gercek dosya .gitignore'lu):
    sablon AYNEN kopyalanir (#249 kalibi). Var olan dosyanin ustune yazilmaz; sablon yoksa/birden cok sablon varsa
    hicbir sey olusturulmaz; deger uydurulmaz, hesap bilgisi eklenmez."""
    pkg = repo_root / "package.json"
    if not pkg.is_file() or any(os.path.lexists(repo_root / n) for n in _TOOL_CONFIGS):
        return []
    try:
        if "wrangler" not in pkg.read_text(encoding="utf-8", errors="ignore"):
            return []
    except OSError:
        return []
    cands = [(n, n + sfx) for n in _TOOL_CONFIGS for sfx in _TOOL_TEMPLATE_SUFFIXES
             if (repo_root / (n + sfx)).is_file() and path_guard.is_inside(repo_root, repo_root / (n + sfx))]
    if len(cands) != 1:
        return []
    target_name, tpl_name = cands[0]
    try:
        content = (repo_root / tpl_name).read_text(encoding="utf-8", errors="ignore")
        with open(repo_root / target_name, "x", encoding="utf-8") as fh:
            fh.write(content)
    except OSError:
        return []
    if log_cb:
        log_cb(f"[ENV] Fix #266: '{target_name}' yok; sablondan kopyalandi: {tpl_name} (deger eklenmedi)")
    return [repo_root / target_name]



# Fix #299: `pip freeze` from a Linux distro host pins distro-bound packages (python-apt, dbus-python, ...) that have no
# PyPI release for the pinned version or need system headers to build; in the unpinned fallback they hung or failed.
_OS_BOUND_REQUIREMENTS = frozenset({
    "python-apt", "apt-pkg", "distro-info", "unattended-upgrades", "dbus-python", "pygobject", "pycairo",
    "python-debian", "ubuntu-advantage-tools", "ubuntu-pro-client", "command-not-found", "systemd-python",
    "language-selector", "ufw", "xkit",
})


def is_os_bound_requirement(name: str) -> bool:
    """True for distro-only packages the unpinned fallback must not try to build (Fix #299)."""
    return re.sub(r"[-_.]+", "-", name.strip().split("[")[0]).lower() in _OS_BOUND_REQUIREMENTS

def hf_space_python(repo_dir: Path) -> Optional[str]:
    """Kokteki README*.md on bilgisinde `sdk:` ile birlikte duran `python_version: "3.10"` -> "3.10" (Fix #471)."""
    for f in sorted(repo_dir.glob("README*.md")):
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")[:4000].lstrip("\ufeff")
        except OSError:
            continue
        front = re.match(r"---\s*\n(.*?)\n---", text, re.S)
        if not front or not re.search(r"^sdk:\s*\S", front.group(1), re.M):
            continue
        m = re.search(r"^python_version:\s*[\"']?3\.(\d+)", front.group(1), re.M)
        if m:
            return f"3.{m.group(1)}"
    return None


class EnvManager:
    def __init__(self):
        self._active_procs: dict[str, subprocess.Popen] = {}

    def stop(self, key: str) -> bool:
        proc = self._active_procs.pop(key, None)
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            return True
        return False

    def get_python_bin(self, repo_dir: Path) -> Path:
        venv_dir = repo_dir / ".venv"
        if os.name == "nt":
            return venv_dir / "Scripts" / "python.exe"
        return venv_dir / "bin" / "python"

    @staticmethod
    def repo_commit_date(repo_dir: Path) -> Optional[str]:
        """Last commit date (YYYY-MM-DD) of the repo containing repo_dir, or None."""
        try:
            out = subprocess.run(
                ["git", "-C", str(repo_dir), "log", "-1", "--format=%cs"],
                capture_output=True, text=True, timeout=10, check=False
            ).stdout.strip()
            return out if re.fullmatch(r"\d{4}-\d{2}-\d{2}", out) else None
        except Exception:
            return None

    def pick_python_version(self, repo_dir: Path) -> Optional[str]:
        """Interpreter the repo was written for: .python-version / runtime.txt, else era of last commit."""
        for name in (".python-version", "runtime.txt"):
            f = repo_dir / name
            if f.exists():
                m = re.search(r"3\.(\d+)", f.read_text(encoding="utf-8", errors="ignore"))
                if m and int(m.group(1)) >= 8:
                    return f"3.{m.group(1)}"
        declared = self._deployed_python_version(repo_dir)
        if declared:
            return declared
        date = self.repo_commit_date(repo_dir)
        era: Optional[str] = None
        if date:
            year = int(date[:4])
            # Newest CPython that had broad wheel coverage in that year
            era = {2019: "3.8", 2020: "3.8", 2021: "3.9", 2022: "3.10", 2023: "3.11", 2024: "3.12", 2025: "3.13"}.get(
                year, "3.8" if year < 2019 else None
            )
        # Fix #337: the era pick (or, when there is none, the running interpreter) can fall outside the
        # project's declared range (e.g. 3.14 vs "<3.14"); then take the newest stable release that fits.
        spec = self.declared_python_range(repo_dir)
        if spec:
            current = era or f"{sys.version_info[0]}.{sys.version_info[1]}"
            if not self.python_in_range(current, spec):
                for minor in range(13, 7, -1):
                    if self.python_in_range(f"3.{minor}", spec):
                        return f"3.{minor}"
                # Fix #535: aralik 3.13'un ustunden basliyorsa (`>=3.15`, builtin frozendict) asagida uyan surum
                # yoktur; araligin kabul ettigi en dusuk ust surum alinir, uv onu indirir.
                for minor in range(14, 17):
                    if self.python_in_range(f"3.{minor}", spec):
                        return f"3.{minor}"
        return era

    def _deployed_python_version(self, repo_dir: Path) -> Optional[str]:
        """Fix #471: deponun kendi dagitiminda kullandigi surum: Hugging Face Space on bilgisi (`sdk:` + `python_version:`),
        sonra Dockerfile'in son `FROM python:3.X` asamasi. mason369/AI-RVC ikisinde de 3.10 yaziyor; 3.14 secilince
        diffq/fairseq derlenemedi. 3.8 altindaki ya da `requires-python` disindaki surum alinmaz."""
        from backend.services import dockerfile_facts
        spec = self.declared_python_range(repo_dir)
        for version in (hf_space_python(repo_dir), dockerfile_facts.python_version(repo_dir)):
            if version and int(version.split(".")[1]) >= 8 and self.python_in_range(version, spec):
                return version
        return None

    @staticmethod
    def declared_python_range(repo_dir: Path) -> list[tuple[str, tuple[int, int]]]:
        """Version bounds from [project].requires-python or [tool.poetry.dependencies].python as (op, (3, minor))."""
        try:
            data = tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            return []
        raw = (data.get("project") or {}).get("requires-python")
        if not isinstance(raw, str):
            raw = ((data.get("tool") or {}).get("poetry") or {}).get("dependencies", {}).get("python")
        if not isinstance(raw, str):
            return []
        bounds: list[tuple[str, tuple[int, int]]] = []
        for part in raw.split(","):
            m = re.fullmatch(r"\s*(>=|<=|==|~=|\^|~|>|<)?\s*v?3(?:\.(\d+|\*))?(?:\.(\d+|\*))?\s*", part)
            if not m:
                continue
            op, minor = m.group(1) or "==", m.group(2)
            if minor is None or minor == "*":
                continue
            lo = (3, int(minor))
            if op in ("^", "~=", "~") or (op == "==" and m.group(3) == "*"):
                bounds += [(">=", lo), ("<", (3, lo[1] + 1) if op != "^" else (4, 0))]
                if op == "~=" and m.group(3) is None:
                    bounds[-1] = ("<", (4, 0))
            else:
                bounds.append((op, lo))
        return bounds

    @staticmethod
    def python_in_range(version: str, bounds: list[tuple[str, tuple[int, int]]]) -> bool:
        m = re.fullmatch(r"(\d+)\.(\d+)", version)
        if not m:
            return True
        v = (int(m.group(1)), int(m.group(2)))
        for op, lim in bounds:
            if op == ">=" and v < lim:
                return False
            if op == ">" and v <= lim:
                return False
            if op == "<" and v >= lim:
                return False
            if op == "<=" and v > lim:
                return False
            if op == "==" and v != lim:
                return False
        return True

    @staticmethod
    def has_unpinned_requirements(req_file: Path) -> bool:
        if not req_file.exists():
            return False
        for line in req_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            clean = line.split("#")[0].strip()
            if clean and not clean.startswith("-") and "==" not in clean and "@" not in clean:
                return True
        return False

    @staticmethod
    def ensure_docker_daemon(log_cb: Optional[Callable[[str], None]] = None, wait_seconds: int = 180) -> bool:
        """Containerized runs need the engine, not just the CLI: start Docker Desktop if it is down."""
        def _up() -> bool:
            return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0
        try:  # Fix #63: docker CLI / Docker Desktop yoksa (FileNotFoundError ⊂ OSError) çökme yerine False
            if _up():
                return True
            desktop = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Docker" / "Docker" / "Docker Desktop.exe"
            if os.name != "nt" or not desktop.exists():
                if log_cb:
                    log_cb("[ERROR] Docker engine is not running. Start Docker and retry.")
                return False
            if log_cb:
                log_cb("[DOCKER] Engine not running; starting Docker Desktop...")
            # `start` araya girer ve hemen cikar: Docker Desktop bizim alt surecimiz kalirsa sunucu kapanirken
            # (taskkill /T) Docker da kapaniyordu ve kullanicinin butun kapsayicilari duruyordu (2026-12-24).
            subprocess.Popen(["cmd.exe", "/d", "/c", "start", "", str(desktop)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            deadline = time.time() + wait_seconds
            while time.time() < deadline:
                time.sleep(3)
                if _up():
                    if log_cb:
                        log_cb("[DOCKER] Engine is up.")
                    return True
        except OSError:
            if log_cb:
                log_cb(DOCKER_MISSING_MSG)
            return False
        if log_cb:
            log_cb(f"[ERROR] Docker engine did not start within {wait_seconds}s.")
        return False

    def create_venv(self, repo_dir: Path, log_cb: Optional[Callable[[str], None]] = None, run_id: str = "") -> Path:
        venv_dir = repo_dir / ".venv"
        python_bin = self.get_python_bin(repo_dir)

        if python_bin.exists():
            if log_cb:
                log_cb(f"[OK] Reusing existing virtual environment at {venv_dir}")
            return python_bin

        if log_cb:
            log_cb(f"Creating isolated virtual environment at {venv_dir}...")

        cmd = [sys.executable, "-m", "venv", str(venv_dir)]
        py_ver = self.pick_python_version(repo_dir) if shutil.which("uv") else None
        if py_ver:
            # uv fetches the era-appropriate interpreter so old pins still find wheels
            cmd = ["uv", "venv", "--seed", "--python", py_ver, str(venv_dir)]
            if log_cb:
                log_cb(f"[ENV] Repo era interpreter selected: Python {py_ver} (via uv)")
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if run_id:
            self._active_procs[run_id] = proc

        start_t = time.time()
        last_reported = 0
        while proc.poll() is None:
            time.sleep(0.5)
            elapsed = int(time.time() - start_t)
            if elapsed > 0 and elapsed % 3 == 0 and elapsed != last_reported:
                last_reported = elapsed
                if log_cb:
                    log_cb(f"[WAIT] Provisioning isolated Python environment (.venv)... ({elapsed}s)")

        if run_id:
            self._active_procs.pop(run_id, None)

        if proc.returncode != 0:
            raise RuntimeError("Virtual environment creation was interrupted or failed.")

        if log_cb:
            log_cb("Virtual environment created successfully.")

        return python_bin

    def _run_pip_cmd(
        self,
        venv_cmd: list[str],
        repo_dir: Path,
        log_cb: Optional[Callable[[str], None]] = None,
        run_id: str = ""
    ) -> int:
        env = os.environ.copy()
        env.setdefault("PYTHONUTF8", "1")  # Fix #591: kurulum/derleme betikleri ve setup.py dosyalari UTF-8 okunur
        env["PYTHONUNBUFFERED"] = "1"
        env["DOTNET_CLI_TELEMETRY_OPTOUT"] = "1"
        env["DOTNET_NOLOGO"] = "1"
        env["DOTNET_ROLL_FORWARD"] = "LatestMajor"
        env["MSBUILDDISABLENODEREUSE"] = "1"
        env["PWD"] = str(repo_dir)
        env.setdefault("COREPACK_ENABLE_DOWNLOAD_PROMPT", "0")
        env.pop("INIT_CWD", None)
        from backend.services.node_pm import with_corepack_shims
        env = with_corepack_shims(env)  # Fix #123: postinstall icindeki ic pnpm/yarn cagrilari
        env["DOTNET_CLI_DO_NOT_USE_MSBUILD_SERVER"] = "1"
        env = native_tools.build_env(env)  # Fix #468: kaynaktan derlenen Rust tekerlekleri
        # Fix #57: kurulum yolu da .cmd shim'ine gider (npm.cmd install ...); Fix #46 filtresi burada da gecerli.
        bad = unsafe_shim_args(venv_cmd)
        if bad:
            raise UnsafeShimArgsError(
                f"Güvenlik: .cmd kabuğuna giden argümanda izin verilmeyen karakter "
                f"({' '.join(_shim_char_label(c) for c in bad)}). Komut çalıştırılmadı."
            )
        process = subprocess.Popen(
            venv_cmd,
            cwd=str(repo_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env
        )
        if run_id:
            self._active_procs[run_id] = process

        is_dotnet = bool(venv_cmd and venv_cmd[0].lower().startswith("dotnet"))
        state = {"last_log": time.time(), "start": time.time(), "done": False, "last_pkg": ""}

        def _heartbeat():
            while not state["done"] and process.poll() is None:
                time.sleep(1.0)
                idle = time.time() - state["last_log"]
                if idle >= 4.0 and not state["done"] and process.poll() is None:
                    elapsed = int(time.time() - state["start"])
                    pkg_hint = f" [{state['last_pkg']}]" if state["last_pkg"] else ""
                    if log_cb:
                        if is_dotnet:
                            log_cb(f"[WAIT] Restoring NuGet packages & compiling .NET project{pkg_hint}... ({elapsed}s elapsed)")
                        else:
                            log_cb(f"[WAIT] Downloading / installing packages{pkg_hint}... ({elapsed}s elapsed)")
                    state["last_log"] = time.time()

        hb_thread = threading.Thread(target=_heartbeat, daemon=True)
        hb_thread.start()

        if process.stdout:
            for line in process.stdout:
                state["last_log"] = time.time()
                clean_line = line.rstrip()
                if clean_line.startswith("Collecting ") or clean_line.startswith("Downloading "):
                    parts = clean_line.split()
                    if len(parts) >= 2:
                        state["last_pkg"] = parts[1]
                if log_cb and clean_line:
                    log_cb(clean_line)

        state["done"] = True
        process.wait()
        if run_id:
            self._active_procs.pop(run_id, None)
        return process.returncode

    @staticmethod
    def _build_python_venv_cmd(python_bin: Path, tokens: list[str]) -> list[str]:
        """Build venv argv for Python ecosystem installers without double '-m' or '-m pip3'/'-m python'."""
        if not tokens:
            return []
        head = tokens[0].lower()
        pip_args: Optional[list[str]] = None
        if head in ("pip", "pip3"):
            pip_args = tokens[1:]
        elif head in ("python", "python3", "py"):
            if len(tokens) >= 3 and tokens[1] == "-m" and tokens[2].lower() in ("pip", "pip3"):
                pip_args = tokens[3:]
            else:
                return [str(python_bin)] + tokens[1:]
        elif head == "uv":
            return list(tokens)
        else:
            return [str(python_bin), "-m"] + tokens

        if pip_args and pip_args[0].lower() == "install":
            has_progress = any(t == "--progress-bar" or t.startswith("--progress-bar=") for t in pip_args[1:])
            if not has_progress:
                return [str(python_bin), "-m", "pip", "install", "--progress-bar", "off"] + pip_args[1:]
        return [str(python_bin), "-m", "pip"] + pip_args

    @staticmethod
    def _pnpm_supports_strict_dep_builds(repo_dir: Path) -> bool:
        """Fix #161: `strict-dep-builds` ayari pnpm >= 10.3'te var; surum okunamazsa False (komut degismez)."""
        try:
            out = subprocess.run(resolve_node_cmd(["pnpm", "--version"]), cwd=str(repo_dir), capture_output=True,
                                 text=True, timeout=60, stdin=subprocess.DEVNULL).stdout
            m = re.match(r"\s*(\d+)\.(\d+)", out or "")
        except (OSError, subprocess.SubprocessError):
            return False
        return bool(m) and (int(m.group(1)), int(m.group(2))) >= (10, 3)

    def _node_install_retry_tokens(self, tokens: list[str], repo_dir: Path, output: str,
                                   log_cb: Optional[Callable[[str], None]]) -> Optional[list[str]]:
        """Fix #161 (pnpm ERR_PNPM_IGNORED_BUILDS) ve Fix #162 (npm ERESOLVE): basarisiz kurulum icin
        bir kerelik yeniden deneme komutu, yoksa None. Repo dosyalarina yazilmaz, `--force` kullanilmaz."""
        head = tokens[0].lower().removesuffix(".cmd")
        if head == "pnpm" and "ERR_PNPM_IGNORED_BUILDS" in output:
            flag = "--config.strict-dep-builds=false"
            if flag in tokens or not self._pnpm_supports_strict_dep_builds(repo_dir):
                return None
            m = re.search(r"Ignored build scripts:\s*(.+)", output)
            names = m.group(1).strip() if m else "?"
            if log_cb:
                log_cb(f"[WARN] pnpm bazi paketlerin derleme betiklerini engelledi: {names}. Betikler ONAYLANMADI; "
                       f"kurulum yalnizca bu sefer {flag} ile yeniden deneniyor (repo dosyalarina yazilmaz). "
                       "Uygulama sonradan bu paketlerin derlemesi yuzunden dusurse sorunun kaynagi budur.")
            return list(tokens) + [flag]
        from backend.services.node_public_mirror import public_mirror_retry
        mirrored = public_mirror_retry(tokens, output)  # Fix #406
        if mirrored:
            if log_cb:
                log_cb(f"[WARN] {mirrored[1]} kimlik istiyor (401); bu adres herkese acik npm paketlerinin aynasidir. "
                       "Kurulum bir kez asil npm deposundan ve KILITSIZ deneniyor: surumler ve paket ozetleri deponun "
                       "kilit dosyasindakinden farkli olabilir (repo dosyalarina yazilmaz).")
            return mirrored[0]
        if head == "pnpm" and PNPM_STORE_IMPORT_RE.search(output):
            # Fix #189: ortak pnpm deposundan dosya alinamadi (paralel kurulum yarisi / eksik dosya); depo
            # eksik dosyayi bir sonraki kurulumda yeniden indirir. Komut ayni, bayrak eklenmez, tek deneme.
            if log_cb:
                log_cb("[RETRY] pnpm deposundan dosya alinamadi (ENOENT/failed to import): ayni kurulum komutu bir kez "
                       "yeniden deneniyor (bayrak eklenmez, repo dosyalarina yazilmaz).")
            return list(tokens)
        if head == "yarn" and (len(tokens) == 1 or tokens[1].lower() in ("install", "i")):
            # Fix #313: yarn v1 bir ALT bagimliligin `engines.node` araligini yerel Node'a karsi denetler; repo kendi
            # Node'unu bildirmediginde (ApiVault: nypm@0.2.0 `^14..^19`, yerel 24) kurulum bu yuzden dusuyordu.
            # Tek, sinirli yeniden deneme: `--ignore-engines` yalniz bu kurulumda; repo dosyalarina yazilmaz.
            if re.search(r'The engine "node" is incompatible with this module', output):
                if "--ignore-engines" in tokens:
                    return None
                if log_cb:
                    log_cb("[RETRY] yarn bir bagimliligin engines.node araligini reddetti: `--ignore-engines` ile bir kez "
                           "yeniden deneniyor (repo dosyalarina yazilmaz). Uygulama sonradan o paketin Node surumu "
                           "yuzunden dusurse sorunun kaynagi budur.")
                return list(tokens) + ["--ignore-engines"]
        if head == "npm" and len(tokens) >= 2 and tokens[1].lower() in ("install", "i"):
            if re.search(r"ERESOLVE|Could not resolve dependency|conflicting peer dependency", output):
                if "--legacy-peer-deps" in tokens or "--force" in tokens or self._npmrc_has_legacy_peer_deps(repo_dir):
                    return None
                if log_cb:
                    log_cb("[RETRY] npm bagimlilik cozumleme (ERESOLVE) hatasi: `--legacy-peer-deps` ile bir kez "
                           "yeniden deneniyor (`--force` kullanilmaz).")
                return list(tokens) + ["--legacy-peer-deps"]
        return None

    def _bun_dirty_cache_retry(self, tokens: list[str], repo_dir: Path, output: str,
                               log_cb: Optional[Callable[[str], None]], run_id: str) -> Optional[int]:
        """bun'in genel onbellegindeki paket onceden yamalanmissa patch-package tutmaz (Saluana/or3-chat). Yalniz
        o paketler silinir ve gecici, bos bir onbellekten bir kez kurulur; kullanicinin onbellegine dokunulmaz."""
        if tokens[0].lower() != "bun" or any(t.startswith("--cache-dir") for t in tokens):
            return None
        from backend.services.node_pm import failed_patch_dirs
        broken = failed_patch_dirs(output, repo_dir)
        if not broken:
            return None
        if log_cb:
            log_cb(f"[RETRY] patch-package {len(broken)} paketi yamalayamadi (onbellekteki kopya degismis olabilir): "
                   "yalniz bu paketler gecici, bos bir bun onbelleginden bir kez yeniden kuruluyor.")
        for d in broken:
            shutil.rmtree(d, ignore_errors=True)
        with tempfile.TemporaryDirectory(prefix="rr-bun-", ignore_cleanup_errors=True) as cache:
            return self._run_pip_cmd(resolve_node_cmd([*tokens, f"--cache-dir={cache}"]), repo_dir, log_cb, run_id=run_id)

    @staticmethod
    def _pnpm_relink_tokens(retry: list[str], first_output: str, retry_output: str) -> Optional[list[str]]:
        """Fix #322: ilk pnpm kurulumu paketleri indirip ERR_PNPM_IGNORED_BUILDS ile bagsiz dustuyse ve bayrakli
        yeniden deneme `Already up to date` deyip bittiyse `.bin` baglari eksik kalabilir (nestjs-zod, pnpm 12.30.1:
        `vite: command not found`, trial-log c022281 satir 133-139). Tek `--force` ile yeniden baglanir; yoksa None."""
        if not retry or retry[0].lower().removesuffix(".cmd") != "pnpm" or "--force" in retry:
            return None
        if "ERR_PNPM_IGNORED_BUILDS" not in first_output or not re.search(r"Packages:\s*\+\d+", first_output):
            return None
        if "Already up to date" not in retry_output:
            return None
        return list(retry) + ["--force"]

    @staticmethod
    def _workspace_install_target(repo_dir: Path, tokens: list[str]) -> Optional[tuple[Path, list[str]]]:
        """Fix #164: yalniz sade `<pm> install` komutu ve kokten kopuk `workspace:` bagimliliklari icin (kok, yeni argv)."""
        if len(tokens) != 2 or tokens[1] not in ("install", "i"):
            return None
        from backend.services.detector_node import workspace_protocol_install_root
        found = workspace_protocol_install_root(repo_dir)
        return (found[0], [found[1], "install"]) if found else None

    @staticmethod
    def _npmrc_has_legacy_peer_deps(repo_dir: Path) -> bool:
        try:
            txt = (repo_dir / ".npmrc").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        return bool(re.search(r"^\s*legacy[-_]peer[-_]deps\b", txt, re.M | re.I))

    def install_dependencies(
        self,
        repo_dir: Path,
        install_command: str,
        log_cb: Optional[Callable[[str], None]] = None,
        run_id: str = ""
    ) -> bool:
        raw_install = install_command.strip()
        if '"' in raw_install:
            try:
                tokens = [t.strip('"') for t in shlex.split(raw_install, posix=False)]
            except ValueError:
                tokens = raw_install.split()
        else:
            tokens = raw_install.split()
        if not tokens:
            return True

        # Handle Node.js package managers (npm, yarn, pnpm, bun)
        if tokens[0].lower() in ("npm", "npm.cmd", "yarn", "yarn.cmd", "pnpm", "pnpm.cmd", "bun"):
            ws = self._workspace_install_target(repo_dir, tokens)
            if ws:  # Fix #164: `workspace:` bagimliliklari alt pakette cozulemez; kurulum workspace kokunde
                if log_cb:
                    log_cb(f"[WORKSPACE] `workspace:` protokolü kökten kurulum gerektiriyor: {ws[1][0]} install, kök '{ws[0].name}'.")
                repo_dir, tokens = ws[0], ws[1]
            from backend.services.node_pm import bun_copy_backend_tokens
            tokens = bun_copy_backend_tokens(tokens, repo_dir)  # Fix #332
            node_cmd = resolve_node_cmd(tokens)
            if log_cb:
                log_cb(f"Running Node installation in {repo_dir.name}: {' '.join(node_cmd)}")
            seen: list[str] = []

            def _tee(line: str):
                seen.append(line)
                if log_cb:
                    log_cb(line)

            returncode = self._run_pip_cmd(node_cmd, repo_dir, _tee, run_id=run_id)
            if returncode > 0:
                retry = self._node_install_retry_tokens(tokens, repo_dir, "\n".join(seen), log_cb)
                if retry:  # Fix #161/#162: tek, sinirli yeniden deneme; baska durumda komut degismez
                    seen_retry: list[str] = []

                    def _tee_retry(line: str):
                        seen_retry.append(line)
                        if log_cb:
                            log_cb(line)

                    returncode = self._run_pip_cmd(resolve_node_cmd(retry), repo_dir, _tee_retry, run_id=run_id)
                    force = self._pnpm_relink_tokens(retry, "\n".join(seen), "\n".join(seen_retry)) if returncode == 0 else None
                    if force:  # Fix #322
                        if log_cb:
                            log_cb("[RETRY] pnpm ilk kurulum baglari tamamlamadan dustu, yeniden deneme 'Already up to date' dedi: "
                                   "`--force` ile bir kez yeniden baglaniyor (repo dosyalarina yazilmaz).")
                        returncode = self._run_pip_cmd(resolve_node_cmd(force), repo_dir, log_cb, run_id=run_id)
                else:
                    clean = self._bun_dirty_cache_retry(tokens, repo_dir, "\n".join(seen), log_cb, run_id)
                    returncode = returncode if clean is None else clean
            if returncode == 0:  # Fix #580
                from backend.services import node_type_stubs
                if (stubs := node_type_stubs.prune(repo_dir)) and log_cb:
                    log_cb(f"[RULE] Tür dosyası taşımayan yer tutucu paketler kaldırıldı (TypeScript TS2688): {', '.join(stubs)}.")
            return returncode == 0

        # Handle .NET SDK commands (dotnet restore / dotnet build)
        if tokens[0].lower() in ("dotnet", "dotnet.exe"):
            self._ensure_dotnet_global_json_rollforward(repo_dir, log_cb)
            dotnet_cmd = list(tokens)
            if len(dotnet_cmd) >= 2 and dotnet_cmd[1].lower() in ("build", "restore"):
                if "--nologo" not in dotnet_cmd:
                    dotnet_cmd.append("--nologo")
                if "--disable-parallel" not in dotnet_cmd:
                    dotnet_cmd.append("--disable-parallel")
            if log_cb:
                log_cb(f"Running .NET build/restore in {repo_dir.name}: {' '.join(dotnet_cmd)}")
            returncode = self._run_pip_cmd(dotnet_cmd, repo_dir, log_cb, run_id=run_id)
            if returncode == 0:
                return True

            # Self-healing retry: if parallel NuGet/MSBuild file lock occurred on shared projects, retry single-process
            if len(dotnet_cmd) >= 2 and dotnet_cmd[1].lower() == "build":
                if log_cb:
                    log_cb("[RETRY] Transient NuGet/MSBuild lock detected. Retrying single-process build (-m:1)...")
                time.sleep(1.5)
                retry_cmd = list(dotnet_cmd)
                if "-m:1" not in retry_cmd:
                    retry_cmd.append("-m:1")
                rc_retry = self._run_pip_cmd(retry_cmd, repo_dir, log_cb, run_id=run_id)
                return rc_retry == 0
            return False

        if tokens[0].lower() == "docker" and not self.ensure_docker_daemon(log_cb):
            return False

        # Handle other non-Python native CLI tools (cargo, go, mvn, gradle, composer)
        if tokens[0].lower() not in ("pip", "pip3", "python", "python3", "py", "poetry", "pipenv", "uv"):
            if log_cb:
                log_cb(f"Running native dependency command in {repo_dir.name}: {' '.join(tokens)}")
            returncode = self._run_pip_cmd(tokens, repo_dir, log_cb, run_id=run_id)
            return returncode == 0

        python_bin = self.get_python_bin(repo_dir)
        if not python_bin.exists():
            self.create_venv(repo_dir, log_cb, run_id=run_id)

        self._normalize_requirements_encoding(repo_dir, install_command, log_cb)

        venv_cmd = self._build_python_venv_cmd(python_bin, tokens)

        self._install_pre_requirements(repo_dir, python_bin, install_command, log_cb, run_id)

        np_result = self._try_non_package_install(repo_dir, python_bin, tokens, log_cb, run_id)
        if np_result is not None:
            return np_result

        if self._try_temporal_install(repo_dir, python_bin, install_command, log_cb, run_id):
            self._install_undeclared_imports(repo_dir, python_bin, log_cb, run_id)
            self.ensure_ollama_service(repo_dir, log_cb)
            return True

        if log_cb:
            log_cb(f"Running installation: {' '.join(venv_cmd)}")

        pip_output: list[str] = []

        def _tee_pip(line: str) -> None:
            pip_output.append(line)
            if log_cb:
                log_cb(line)

        returncode = self._run_pip_cmd(venv_cmd, repo_dir, _tee_pip, run_id=run_id)
        if returncode == 0:
            self._install_undeclared_imports(repo_dir, python_bin, log_cb, run_id)
            self.ensure_ollama_service(repo_dir, log_cb)
            return True

        # Check if stopped by user
        if returncode < 0 or (run_id and run_id not in self._active_procs and returncode == 15):
            return False

        # Fallback: If requirements.txt failed due to strict old version pins (e.g. Pillow==9.5.0 on Python 3.13)
        req_match = re.search(r"-r\s+(\S+)", install_command)
        req_file = repo_dir / (req_match.group(1) if req_match else "requirements.txt")
        if req_match and req_file.exists():
            kept = self._retry_keeping_pins(repo_dir, python_bin, req_match.group(1), extra_pip_packages(tokens),
                                            "\n".join(pip_output), log_cb, run_id)  # Fix #623
            if kept is not None:
                return kept
            if log_cb:
                log_cb("[WARN] Strict version pin conflict or C-build error detected (e.g. Python 3.13+ wheel mismatch).")
                log_cb("[RETRY] Retrying installation with flexible package versions (--prefer-binary)...")

            raw_lines = req_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            unpinned_pkgs = []
            for line in raw_lines:
                clean = line.split("#")[0].strip()
                if not clean or clean.startswith("-"):
                    continue
                # Strip ==, <=, ~=, >= version constraints to fetch compatible pre-built wheel
                pkg_name = re.split(r"[=~<>!]", clean)[0].strip()
                if pkg_name and not is_os_bound_requirement(pkg_name):
                    unpinned_pkgs.append(pkg_name)
            if unpinned_pkgs:  # Fix #595: komutun `-r` dosyasinin yaninda yazdigi paketler de kurulur (uvicorn)
                have = {_norm_pkg(p) for p in unpinned_pkgs}
                for extra in extra_pip_packages(tokens):
                    if _norm_pkg(extra) not in have:
                        have.add(_norm_pkg(extra))
                        unpinned_pkgs.append(extra)

            if unpinned_pkgs:
                fallback_cmd = [str(python_bin), "-m", "pip", "install", "--progress-bar", "off", "--prefer-binary"] + unpinned_pkgs
                if log_cb:
                    log_cb(f"$ pip install --prefer-binary {' '.join(unpinned_pkgs)}")
                rc2 = self._run_pip_cmd(fallback_cmd, repo_dir, log_cb, run_id=run_id)
                if rc2 == 0:
                    return True

                # Stage 3: Install packages individually so one broken optional package doesn't block the app
                if log_cb:
                    log_cb("[RETRY] Installing packages individually to bypass broken optional dependencies...")
                installed_any = False
                for pkg in unpinned_pkgs:
                    single_cmd = [str(python_bin), "-m", "pip", "install", "--progress-bar", "off", "--prefer-binary", pkg]
                    rc_single = self._run_pip_cmd(single_cmd, repo_dir, log_cb, run_id=run_id)
                    if rc_single == 0:
                        installed_any = True
                    else:
                        if log_cb:
                            log_cb(f"[WARN] Skipped incompatible package: {pkg}")
                return installed_any

        return False

    def _retry_keeping_pins(self, repo_dir: Path, python_bin: Path, req_name: str, extras: list[str], output: str,
                            log_cb: Optional[Callable[[str], None]], run_id: str) -> Optional[bool]:
        """Fix #623: yalniz derlenemeyen paketin sabiti gevser (pinned_retry). None -> eski esnek kurulum."""
        from backend.services import pinned_retry

        def run(cmd: list[str], seen: Callable[[str], None]) -> int:
            def tee(line: str) -> None:
                seen(line)
                if log_cb:
                    log_cb(line)
            return self._run_pip_cmd(cmd, repo_dir, tee, run_id=run_id)

        kept = pinned_retry.install(python_bin, repo_dir, req_name, extras, output, run,
                                    log_cb or (lambda _line: None), is_os_bound_requirement)
        if kept:
            self._install_undeclared_imports(repo_dir, python_bin, log_cb, run_id)
            self.ensure_ollama_service(repo_dir, log_cb)
        return kept

    def _install_pre_requirements(self, repo_dir: Path, python_bin: Path, install_command: str,
                                  log_cb: Optional[Callable[[str], None]], run_id: str) -> None:
        """Fix #471: Hugging Face Spaces `pre-requirements.txt` dosyasini requirements.txt'ten ONCE kurar (AI-RVC: eski
        fairseq ustverisi icin `pip==24.0`). Yalniz `-r` ile kurulumda; basarisizlik asil kurulumu durdurmaz."""
        if not re.search(r"-r\s+\S*requirements", install_command) or not (repo_dir / PRE_REQUIREMENTS).is_file():
            return
        cmd = [str(python_bin), "-m", "pip", "install", "--progress-bar", "off", "-r", PRE_REQUIREMENTS]
        if self._run_pip_cmd(cmd, repo_dir, log_cb, run_id=run_id) != 0 and log_cb:
            log_cb(f"[WARN] {PRE_REQUIREMENTS} kurulamadı; asıl kurulum yine de deneniyor.")

    def _try_non_package_install(
        self,
        repo_dir: Path,
        python_bin: Path,
        tokens: list[str],
        log_cb: Optional[Callable[[str], None]],
        run_id: str
    ) -> Optional[bool]:
        """Fix #152: paket olmayan uygulamada `pip install .` derlenemez (flat-layout); projeyi derlemeden
        yalniz bagimliliklari kurar. None = kural uygulanmaz (bugunku komut calisir), True/False = sonuc."""
        extras = _plain_pip_install_extras(tokens)
        if extras is None:
            return None
        data = _read_pyproject(repo_dir)
        if data is None:
            return None
        non_pkg, why = _is_non_package_project(repo_dir, data)
        if not non_pkg:
            return None

        req_path = repo_dir / ".venv" / _FIX152_REQ_NAME
        used = ""
        try:
            req_path.unlink()
        except OSError:
            pass
        if (repo_dir / "uv.lock").is_file() and shutil.which("uv"):
            export_cmd = ["uv", "export", "--frozen", "--no-emit-project", "--no-hashes", "-o", str(req_path)]
            rc_e = self._run_pip_cmd(export_cmd, repo_dir, log_cb, run_id=run_id)
            if rc_e < 0 or (run_id and run_id not in self._active_procs and rc_e == 15):
                return False
            try:
                body = req_path.read_text(encoding="utf-8") if rc_e == 0 else ""
            except OSError:
                body = ""
            if any(ln.strip() and not ln.lstrip().startswith("#") for ln in body.splitlines()):
                used = "uv export (uv.lock)"
            elif log_cb:
                log_cb("[ENV] Fix #152: uv export boş/başarısız; [project].dependencies denenecek.")
        if not used:
            deps, reason = _project_dependencies(data)
            if not deps:
                deps, pipfile_reason, source = _pipfile_dependencies(repo_dir)  # Fix #245
                if deps:
                    used = source
                elif (repo_dir / "Pipfile").is_file():
                    reason = f"{reason}; {pipfile_reason}"
            if not deps:
                if log_cb:
                    log_cb(f"[ENV] Fix #152: paket olmayan proje ({why}) ama bağımlılıklar çevrilemedi ({reason}); "
                           "`pip install .` komutu aynen çalışıyor.")
                return None
            req_path.parent.mkdir(parents=True, exist_ok=True)
            req_path.write_text("\n".join(deps) + "\n", encoding="utf-8")
            used = used or "[project].dependencies"
        if log_cb:
            log_cb(f"[ENV] Fix #152: paket olmayan proje ({why}); proje derlenmiyor, bağımlılıklar kuruluyor ({used}).")
        cmd = [str(python_bin), "-m", "pip", "install", "--progress-bar", "off", "-r", str(req_path)] + extras
        if log_cb:
            log_cb(f"Running installation: {' '.join(cmd)}")
        rc = self._run_pip_cmd(cmd, repo_dir, log_cb, run_id=run_id)
        if rc == 0:
            self._install_undeclared_imports(repo_dir, python_bin, log_cb, run_id)
            self.ensure_ollama_service(repo_dir, log_cb)
            return True
        return False

    @staticmethod
    def _normalize_requirements_encoding(repo_dir: Path, install_command: str, log_cb) -> None:
        """uv and our parsers expect UTF-8; rewrite a UTF-16 requirements file in the workspace clone."""
        from backend.services.detector import read_text_any
        m = re.search(r"-r\s+(\S+)", install_command)
        f = repo_dir / m.group(1) if m else None
        # Fix #56: '-r' yolu tarif/API/AI girdisi; repo disindaki dosya yeniden yazilmaz
        if f and not path_guard.is_inside(repo_dir, f):
            if log_cb:
                log_cb(f"[ERROR] {path_guard.refusal_message(m.group(1))}; dosya dönüştürülmedi.")
            return
        if f and f.exists() and f.read_bytes()[:2] in (b"\xff\xfe", b"\xfe\xff"):
            f.write_text(read_text_any(f), encoding="utf-8")
            if log_cb:
                log_cb(f"[ENV] Converted UTF-16 {f.name} to UTF-8")

    def _try_temporal_install(
        self,
        repo_dir: Path,
        python_bin: Path,
        install_command: str,
        log_cb: Optional[Callable[[str], None]],
        run_id: str
    ) -> bool:
        """Unpinned requirements resolve to versions published before the repo's last commit,
        so code written against an older API (e.g. starlette<1.0) keeps working."""
        req_match = re.search(r"-r\s+(\S+)", install_command)
        if not req_match or not shutil.which("uv"):
            return False
        req_file = repo_dir / req_match.group(1)
        if not self.has_unpinned_requirements(req_file):
            return False
        date = self.repo_commit_date(repo_dir)
        if not date or (time.time() - time.mktime(time.strptime(date, "%Y-%m-%d"))) < TEMPORAL_MIN_AGE_DAYS * 86400:
            return False
        cutoff = f"{date}T23:59:59Z"
        if log_cb:
            log_cb(f"[ENV] Unpinned requirements: resolving versions as of last commit ({date})")
        cmd = ["uv", "pip", "install", "--python", str(python_bin), "-r", req_match.group(1), "--exclude-newer", cutoff]
        if self._run_pip_cmd(cmd, repo_dir, log_cb, run_id=run_id) == 0:
            return True
        if log_cb:
            log_cb("[RETRY] Time-pinned resolution failed; falling back to latest versions.")
        return False

    def _install_undeclared_imports(
        self,
        repo_dir: Path,
        python_bin: Path,
        log_cb: Optional[Callable[[str], None]] = None,
        run_id: str = ""
    ) -> None:
        """
        Scans project .py files for common third-party imports that authors frequently forget
        to list in requirements.txt (e.g., 'jwt' -> PyJWT + cryptography, 'dotenv' -> python-dotenv)
        and installs any missing ones into .venv automatically.
        """
        COMMON_IMPORT_TO_PIP = {
            "jwt": ["PyJWT", "cryptography"],
            "dotenv": ["python-dotenv"],
            "yaml": ["PyYAML"],
            "bs4": ["beautifulsoup4"],
            "PIL": ["Pillow"],
            "cv2": ["opencv-python-headless"],
            "supabase": ["supabase"],
            "litellm": ["litellm"],
            "ollama": ["ollama"],
            "openai": ["openai"],
            "groq": ["groq"],
            "anthropic": ["anthropic"],
            "chromadb": ["chromadb"],
            "tiktoken": ["tiktoken"],
            "langchain": ["langchain"],
            "langchain_ollama": ["langchain-ollama"],
            "langchain_community": ["langchain-community"],
            "langchain_openai": ["langchain-openai"],
            "sentence_transformers": ["sentence-transformers"],
            "faiss": ["faiss-cpu"],
            "fitz": ["PyMuPDF"],
            "pydantic_settings": ["pydantic-settings"]
        }
        from backend.services import ui_framework_deps
        ui_packages = ui_framework_deps.required_packages(repo_dir)  # Fix #470
        COMMON_IMPORT_TO_PIP = {**COMMON_IMPORT_TO_PIP, **ui_packages}

        detected_roots: set[str] = set(ui_packages)
        import ast

        try:
            for py_file in iter_repo_files(repo_dir, (".py",), skip_dirs=REPO_SKIP_DIRS | {"env"}):
                content = py_file.read_text(encoding="utf-8", errors="ignore")
                try:
                    tree = ast.parse(content)
                except SyntaxError:
                    continue
                # Only inspect top-level module imports (ignores optional imports inside try/except or functions)
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            root_mod = alias.name.split(".")[0]
                            if root_mod in COMMON_IMPORT_TO_PIP:
                                detected_roots.add(root_mod)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        root_mod = node.module.split(".")[0]
                        if root_mod in COMMON_IMPORT_TO_PIP:
                            detected_roots.add(root_mod)
        except Exception:
            return

        if not detected_roots:
            return

        missing_pip_pkgs: list[str] = []
        for mod_name in sorted(detected_roots):
            chk = subprocess.run(
                [str(python_bin), "-c", f"import {mod_name}"],
                capture_output=True,
                text=True,
                check=False
            )
            if chk.returncode != 0:
                for pkg in COMMON_IMPORT_TO_PIP[mod_name]:
                    if pkg not in missing_pip_pkgs:
                        missing_pip_pkgs.append(pkg)

        if missing_pip_pkgs:
            if log_cb:
                log_cb(f"[AUTO-HEAL] Detected undeclared imports in source code. Installing: {', '.join(missing_pip_pkgs)}...")
            heal_cmd = [str(python_bin), "-m", "pip", "install", "--progress-bar", "off"] + missing_pip_pkgs
            self._run_pip_cmd(heal_cmd, repo_dir, log_cb, run_id=run_id)

    def _ensure_dotnet_global_json_rollforward(
        self,
        repo_dir: Path,
        log_cb: Optional[Callable[[str], None]] = None
    ) -> None:
        """
        Ensures any global.json in the project hierarchy allows rolling forward to installed
        newer .NET SDKs (e.g. .NET 9 / .NET 10 SDK building a net8.0 project).
        """
        import json

        candidates = [repo_dir / "global.json", repo_dir.parent / "global.json", repo_dir.parent.parent / "global.json"]
        for gj_path in candidates:
            if not gj_path.exists() or not gj_path.is_file():
                continue
            try:
                chk = subprocess.run(
                    ["dotnet", "--version"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=5.0
                )
                if chk.returncode == 0:
                    break

                data = json.loads(gj_path.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(data, dict) and isinstance(data.get("sdk"), dict):
                    data["sdk"]["rollForward"] = "latestMajor"
                    data["sdk"]["allowPrerelease"] = True
                    gj_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                    if log_cb:
                        log_cb(f"[AUTO-HEAL] Updated {gj_path.name} SDK policy to rollForward=latestMajor.")
            except Exception:
                pass

    def ensure_ollama_service(
        self,
        repo_dir: Path,
        log_cb: Optional[Callable[[str], None]] = None
    ) -> None:
        """
        Checks if the project depends on Ollama (via requirements.txt, pyproject.toml, .env, or config.py).
        If Ollama is used and http://127.0.0.1:11434 is not responding, attempts to start 'ollama serve'
        in the background when the Ollama CLI is installed on the host.
        """
        import shutil
        import urllib.request
        import json

        uses_ollama = False
        check_files = [
            repo_dir / "requirements.txt",
            repo_dir / "pyproject.toml",
            repo_dir / ".env",
            repo_dir / ".env.example",
            repo_dir / "config.py",
            repo_dir / "app" / "config.py",
        ]
        for cf in check_files:
            if cf.exists() and cf.is_file():
                try:
                    txt = cf.read_text(encoding="utf-8", errors="ignore").lower()
                    if "ollama" in txt or "11434" in txt:
                        uses_ollama = True
                        break
                except Exception:
                    pass

        if not uses_ollama:
            return

        def _ping_ollama() -> Optional[list[str]]:
            try:
                req = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
                with urllib.request.urlopen(req, timeout=1.5) as resp:
                    if resp.status == 200:
                        payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
                        return [m.get("name", "") for m in (payload.get("models") or []) if m.get("name")]
            except Exception:
                return None
            return None

        models = _ping_ollama()
        if models is not None:
            if log_cb:
                model_str = ", ".join(models[:5]) if models else "no models pulled yet"
                log_cb(f"[AI-ENV] Local Ollama service active on :11434 ({model_str}).")
            return

        ollama_bin = shutil.which("ollama")
        if not ollama_bin:
            if log_cb:
                log_cb("[WARN] Project references Ollama (:11434), but 'ollama' CLI was not found on PATH.")
            return

        if log_cb:
            log_cb("[AI-ENV] Ollama dependency detected. Starting local 'ollama serve' daemon on :11434...")
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            subprocess.Popen(
                [ollama_bin, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags
            )
            time.sleep(1.5)
            models = _ping_ollama()
            if models is not None and log_cb:
                log_cb("[AI-ENV] Local Ollama server started and ready on http://localhost:11434.")
        except Exception:
            pass
