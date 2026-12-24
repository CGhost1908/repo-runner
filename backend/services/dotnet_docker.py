"""Fix #135: gereken .NET SDK ana surumu kurulu degilse servis resmi SDK imajinda calistirilir.

OpenReservation/OpenReservation (global.json 11.0.100) ve umbraco-community/Our-Umbraco-TagHelpers (net11.0):
makinede en yeni SDK 10 oldugu icin NETSDK1045 / "Install the [11.0.100] .NET SDK" ile dustu. Ayni ana surumun
daha yeni ozellik bandi (baotoq/micro-commerce: 10.0.400) bu kurala girmez; imajin bandi da tutmayabilir.

Fix #153 (devam):
- Kural A: global.json tam surumu kurulu SDK'larin hepsinden yeniyse (ayni ana surum, eski ozellik bandi:
  baotoq/micro-commerce 10.0.400, avenvail/avenvail 10.0.404, blaizio/blaizio 10.0.302; kurulu 10.0.300) hicbir
  rollForward degeri yardim etmez; tam surum etiketli imaj (sdk:10.0.400) kullanilir. Kurulu herhangi bir SDK
  istenene esit ya da yeniyse yerel yol kalir (env_manager rollForward=latestMajor'a gevsetir).
- Kural B: SDK konteynerine DOTNET_ROLL_FORWARD=Major verilir; net10.0 uygulamasi 11 calisma zamaninda acilir
  (Our-Umbraco-TagHelpers, dotnet-pilot: sdk:11.0 imajinda Microsoft.NETCore.App 10.0.0 bulunamadi).
- Kural C: rafaelfgx/Architecture'da global.json source/ altinda, TargetFramework (net11.0) ise
  source/Directory.Build.props icinde; kokte ikisi de yoktu, Fix #135 devreye girmedi.

Fix #334: csproj bir MSBuild hedefinde npm/yarn/pnpm cagiriyorsa (SpaRoot, Exec Command="npm ...", Yarn.MSBuild SDK)
`dotnet/sdk` imajinda Node yoktur (iqasport/referee_hub: MSB6006 "yarn" exited with code 1). Konteynerde, derlemeden
once, nodejs.org'un surumu belirtilmis resmi ikili arsivi /usr/local'e acilir (apt yok; #250/#318 ile ayni
konteyner-ici `docker_pre` yolu). Surum: package.json engines.node / .nvmrc, yoksa #318'in Node 24 varsayilani.
Sinyal yoksa komutlar ve imaj birebir eskisi gibi kalir.

Fix #537: depo `TreatWarningsAsErrors=true` ise ve NuGet denetimini kendisi ele almiyorsa (NuGetAudit / NU1901-NU1904
yok) konteynere `NuGetAudit=false` verilir. Saglik veritabani zamanla yeni acik bildirir; sabitlenmis paket
"NU1903: Warning As Error ... known high severity vulnerability" ile derlemeyi durdurur (blaizio/blaizio 24ed164.log:47-48;
csproj'un yuvalanmis `dotnet pack` Exec'i yalniz ortami miras alir, bu yuzden ortam degiskeni). Sinyal yoksa env ayni.
"""
import json
import re
import shutil
import subprocess
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Optional

from backend.services import aspire_apphost
from backend.services.stack_info import StackInfo, iter_repo_files, read_text_any

SDK_IMAGE = "mcr.microsoft.com/dotnet/sdk:{major}.0"
SDK_IMAGE_EXACT = "mcr.microsoft.com/dotnet/sdk:{version}"
# Fix #153 kural B: modul sabiti (shell'e girer, kullanici girdisi degil)
DOTNET_CONTAINER_ENV = ("DOTNET_ROLL_FORWARD=Major",)
_TFM = re.compile(r"<TargetFrameworks?>([^<]+)</TargetFrameworks?>", re.IGNORECASE)
_NET_MAJOR = re.compile(r"\bnet(\d+)\.0\b")
_RUN = re.compile(r'^dotnet run --project "([^"]+)"')
# Surum metni konteyner komutuna girer: yalniz bu desenle dogrulanir
_VERSION = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,5})(?:-([0-9A-Za-z]+(?:\.[0-9A-Za-z]+)*))?")
_BUILD_PROPS = ("directory.build.props", "directory.build.targets")
_PROJECT_REF = re.compile(r'<ProjectReference\b[^>]*?\bInclude\s*=\s*"([^"]+)"', re.IGNORECASE)
# Fix #537
NUGET_AUDIT_ENV = ("NuGetAudit=false",)
_WARN_AS_ERROR = re.compile(r"<TreatWarningsAsErrors>\s*true\s*</TreatWarningsAsErrors>", re.IGNORECASE)
_AUDIT_HANDLED = re.compile(r"NuGetAudit|NU190[1-4]", re.IGNORECASE)
_MSBUILD_EXTS = (".csproj", ".props", ".targets")
_MSBUILD_MAX_FILES = 400


# Fix #334: Node gerektiren MSBuild sinyalleri (yorum satirlari ayiklandiktan sonra aranir)
_XML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_SPA_ROOT = re.compile(r"<SpaRoot\b", re.IGNORECASE)
_EXEC_NODE = re.compile(r"""<Exec\b[^>]*\bCommand\s*=\s*["']\s*(?:call\s+)?(npm|npx|yarn|pnpm)(?:\.cmd)?\b""",
                        re.IGNORECASE)
_NODE_SDK_TASK = re.compile(r"""<Sdk\b[^>]*\bName\s*=\s*["'](Yarn|Npm)\.MSBuild["']|<(Yarn|Npm)\s[^>]*\bCommand\s*=""",
                            re.IGNORECASE)
# Fix #318 ile ayni varsayilan (Node 24); tam surumler nodejs.org/dist'te var olan yayinlardir
NODE_DEFAULT_MAJOR = 24
NODE_FULL = {18: "18.20.8", 20: "20.19.5", 22: "22.21.0", 24: "24.11.0"}
_NODE_VER = re.compile(r"(\d{1,3})(?:\.(\d{1,3})\.(\d{1,3}))?")


def dotnet_node_signal(repo_dir: Path, project: Path) -> Optional[tuple[str, Optional[str]]]:
    """(csproj goreli yolu, yarn|pnpm|None): proje zincirinde npm/yarn cagiran MSBuild hedefi varsa; yoksa None."""
    root = repo_dir.resolve()
    for f in sorted(_project_closure(repo_dir, project)):
        text = _XML_COMMENT.sub("", read_text_any(f))
        tool = None
        m = _EXEC_NODE.search(text)
        if m:
            tool = m.group(1).lower()
        elif _NODE_SDK_TASK.search(text):
            tool = "yarn" if re.search(r"Yarn", text) else None
        elif not _SPA_ROOT.search(text):
            continue
        return f.relative_to(root).as_posix(), tool if tool in ("yarn", "pnpm") else None
    return None


def _node_pin_text(repo_dir: Path) -> Optional[str]:
    """package.json engines.node (node_modules disinda, en sig dizin once) ya da .nvmrc; yoksa None."""
    root = repo_dir.resolve()
    found = []
    for f in iter_repo_files(repo_dir, (".json", ".nvmrc", ".node-version"), max_files=400):
        if f.name in ("package.json", ".nvmrc", ".node-version"):
            found.append(f)
    for f in sorted(found, key=lambda x: (len(x.relative_to(root).parts), x.as_posix())):
        text = read_text_any(f)
        if f.name == "package.json":
            try:
                eng = (json.loads(text) or {}).get("engines")
                val = eng.get("node") if isinstance(eng, dict) else None
            except (ValueError, AttributeError):
                val = None
            if isinstance(val, str) and _NODE_VER.search(val):
                return val
        elif _NODE_VER.search(text):
            return text
    return None


def node_version_for(repo_dir: Path) -> str:
    """Tam Node surumu (yalniz rakam ve nokta; kabuga girer). Aralik >=20.19.0 ise o surum, yalniz ana surum ise tablo."""
    m = _NODE_VER.search(_node_pin_text(repo_dir) or "")
    if m:
        major = int(m.group(1))
        if m.group(2) is not None and 16 <= major <= 40:
            return f"{major}.{int(m.group(2))}.{int(m.group(3))}"
        if major in NODE_FULL:
            return NODE_FULL[major]
    return NODE_FULL[NODE_DEFAULT_MAJOR]


def node_prelude(version: str, tool: Optional[str]) -> str:
    """Konteyner-ici hazirlik: resmi ikili arsiv /usr/local'e; `$` ve cift tirnak yok (sh -c "..." icine girer).
    Mimari uname -m'den sed ile eslenir; hata derlemeyi durdurmaz (yalniz uyari)."""
    url = f"https://nodejs.org/dist/v{version}/node-v{version}-linux-{{}}.tar.gz"
    cmd = ("uname -m | sed 's/x86_64/x64/;s/aarch64/arm64/' | xargs -I{} curl -fsSL " + url +
           " | tar -xz -C /usr/local --strip-components=1")
    if tool:
        cmd += f" && npm install -g {tool}"
    return f"({cmd} || echo 'UYARI: Node {version} kurulamadi, derlemeye devam ediliyor')"


@lru_cache(maxsize=1)
def installed_sdk_majors() -> tuple[int, ...]:
    exe = shutil.which("dotnet")
    if not exe:
        return ()
    try:
        out = subprocess.run([exe, "--list-sdks"], capture_output=True, text=True, timeout=20,
                             stdin=subprocess.DEVNULL, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ()
    return tuple(sorted({int(m) for m in re.findall(r"^(\d+)\.\d+\.\d+", out, re.MULTILINE)}))


@lru_cache(maxsize=8)
def _list_sdks_output(exe: str) -> str:
    # exe anahtardir: testlerde sahte yol gercek onbellegi kirletmez
    try:
        return subprocess.run([exe, "--list-sdks"], capture_output=True, text=True, timeout=20,
                              stdin=subprocess.DEVNULL, check=False).stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def installed_sdk_versions() -> tuple[str, ...]:
    """`dotnet --list-sdks` tam surumleri (10.0.300, 11.0.100-preview.1...). Alinamazsa bos: kural A kapali."""
    exe = shutil.which("dotnet")
    if not exe:
        return ()
    found = (m.group(1) for m in re.finditer(r"^(\S+)\s+\[", _list_sdks_output(exe), re.MULTILINE))
    return tuple(v for v in found if _VERSION.fullmatch(v))


def _version_key(version: str) -> Optional[tuple]:
    """Siralama anahtari; onizleme (-preview.N) ayni numarali kararlidan eskidir. Gecersizse None."""
    m = _VERSION.fullmatch(version.strip())
    if not m:
        return None
    pre = m.group(4)
    ids = tuple((0, int(i), "") if i.isdigit() else (1, 0, i) for i in pre.split(".")) if pre else ()
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if pre else 1, ids)


def _strip_json_comments(text: str) -> str:
    out, i, n, in_str = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def read_global_json(path: Path) -> tuple[Optional[str], Optional[str]]:
    """(sdk.version, sdk.rollForward) ham metin olarak; BOM, yorum ve sonda virgule dayanikli. Yoksa None."""
    text = _strip_json_comments(read_text_any(path))
    version = roll = None
    try:
        data = json.loads(text)
        sdk = next((v for k, v in data.items() if k.lower() == "sdk"), None) if isinstance(data, dict) else None
        if isinstance(sdk, dict):
            for k, v in sdk.items():
                if isinstance(v, str) and k.lower() == "version":
                    version = v
                elif isinstance(v, str) and k.lower() == "rollforward":
                    roll = v
            return version, roll
    except ValueError:
        pass
    m = re.search(r'"version"\s*:\s*"([^"]*)"', text, re.IGNORECASE)
    r = re.search(r'"rollForward"\s*:\s*"([^"]*)"', text, re.IGNORECASE)
    return (m.group(1) if m else None), (r.group(1) if r else None)


def find_global_json(repo_dir: Path, project: Optional[Path] = None) -> Optional[Path]:
    """dotnet'in yaptigi gibi proje klasorunden yukari dogru ilk global.json (repo koku dahil, dusmez)."""
    root = repo_dir.resolve()
    d = (project.resolve() if project else root)
    d = d if d.is_dir() else d.parent
    while True:
        gj = d / "global.json"
        if gj.is_file():
            return gj
        if d == root or root not in d.parents:
            return None
        d = d.parent


def _tfm_major(repo_dir: Path) -> Optional[int]:
    """csproj/fsproj ve Directory.Build.props/targets icindeki en buyuk netN.0 (Fix #153 kural C: props)."""
    files = list(iter_repo_files(repo_dir, (".csproj", ".fsproj"), max_files=200))
    files += [f for f in iter_repo_files(repo_dir, (".props", ".targets"), max_files=400)
              if f.name.lower() in _BUILD_PROPS]
    majors = [int(n) for f in files for tfm in _TFM.findall(read_text_any(f)) for n in _NET_MAJOR.findall(tfm)]
    return max(majors) if majors else None


def sdk_requirement(repo_dir: Path, project: Optional[Path] = None) -> tuple[Optional[int], Optional[str], Optional[str]]:
    """(ana surum, global.json tam surumu, rollForward). Tam surum yalniz global.json ana surumu belirleyiciyse."""
    gj_major = version = roll = None
    gj = find_global_json(repo_dir, project)
    if gj:
        raw, roll = read_global_json(gj)
        m = re.match(r"\s*(\d+)\.", raw or "")
        if m:
            gj_major, version = int(m.group(1)), raw.strip()
    tfm = _tfm_major(repo_dir)
    if tfm is not None and (gj_major is None or tfm > gj_major):
        return tfm, None, roll  # TFM kurulu SDK'dan yeniyse global.json ne derse desin yerelde derlenmez
    return gj_major if gj_major is not None else tfm, version, roll


def required_sdk_major(repo_dir: Path, project: Optional[Path] = None) -> Optional[int]:
    """global.json sdk.version ana surumu ile csproj/props TargetFramework(s) icindeki en buyuk netN.0'in enbuyugu."""
    return sdk_requirement(repo_dir, project)[0]


def _sdk_image(major: int, version: Optional[str], have_majors: tuple, have_versions: tuple) -> Optional[str]:
    """None: yerel yol yeter. Aksi halde kullanilacak SDK imaji."""
    if not have_majors or major > max(have_majors):
        return SDK_IMAGE.format(major=major)
    want = _version_key(version) if version else None
    if want is None or not have_versions:
        return None  # gecersiz surum ya da tam liste yok: kural A devre disi
    if any((k := _version_key(v)) is not None and k >= want for v in have_versions):
        return None  # kurulu biri esit ya da yeni (ust ana surum dahil): rollForward gevsetmesi yeter
    if _VERSION.fullmatch(version.strip()) and want[3] == 1:  # kararli: tam etiket
        return SDK_IMAGE_EXACT.format(version=version.strip())
    return SDK_IMAGE.format(major=major)  # onizleme: sabitlenecek kararli etiket yok


def _project_closure(repo_dir: Path, project: Path) -> set[Path]:
    """Proje + dolayli/dolaysiz ProjectReference hedefleri (cozumlenmis, repo icinde, var olan dosyalar)."""
    root = repo_dir.resolve()
    seen: set[Path] = set()
    todo = [project.resolve()]
    while todo and len(seen) < 200:
        cur = todo.pop()
        if cur in seen or not cur.is_file() or (cur != root and root not in cur.parents):
            continue
        seen.add(cur)
        for ref in _PROJECT_REF.findall(read_text_any(cur)):
            todo.append((cur.parent / ref.replace("\\", "/")).resolve())
    return seen


def shares_project_reference(repo_dir: Path, projects: list[str]) -> bool:
    """Fix #311: en az iki servis projesi ayni projeyi (kendileri dahil) ProjectReference zincirinde paylasiyor mu."""
    owners: dict[Path, int] = {}
    for rel in dict.fromkeys(projects):
        for f in _project_closure(repo_dir, repo_dir / rel):
            owners[f] = owners.get(f, 0) + 1
    return any(n >= 2 for n in owners.values())


def nuget_audit_is_error(repo_dir: Path) -> bool:
    """Fix #537: bir MSBuild dosyasi uyarilari hata sayiyor ve hicbiri NuGet denetimini ele almiyor mu."""
    warn = False
    for f in iter_repo_files(repo_dir, _MSBUILD_EXTS, max_files=_MSBUILD_MAX_FILES):
        text = _XML_COMMENT.sub("", read_text_any(f))
        if _AUDIT_HANDLED.search(text):
            return False
        warn = warn or bool(_WARN_AS_ERROR.search(text))
    return warn


def container_env(repo_dir: Path) -> tuple[str, ...]:
    return DOTNET_CONTAINER_ENV + (NUGET_AUDIT_ENV if nuget_audit_is_error(repo_dir) else ())


def _with_aspire(info: StackInfo, repo_dir: Path) -> StackInfo:
    """Fix #428: yerel `dotnet run` komutuna AppHost'taki yan servislerin adresleri eklenir; AppHost yoksa info aynen doner."""
    services, changed = [], False
    for svc in info.services or []:
        m = _RUN.match(svc.get("run_command") or "") if svc.get("framework") == "dotnet" else None
        args = aspire_apphost.app_args(repo_dir, m.group(1)) if m else []
        changed = changed or bool(args)
        services.append({**svc, "run_command": " ".join([svc["run_command"], *args])} if args else svc)
    if not changed:
        return info
    primary = next((s["run_command"] for s in services if s.get("framework") == "dotnet"), info.run_command)
    return replace(info, services=services, run_command=primary, detected_files=list(info.detected_files or []) + [aspire_apphost.NOTE])


def maybe_containerize(info: StackInfo, repo_dir: Path) -> StackInfo:
    if info.framework != "dotnet" or not shutil.which("docker"):
        return info
    info = _with_aspire(info, repo_dir)
    have = installed_sdk_majors()
    have_versions = installed_sdk_versions()
    plans = []  # (servis, port, proje, imaj|None, ana surum); dotnet olmayan servis: (servis, None, None, None, None)
    for svc in info.services or []:
        # Fix #223: dotnet olmayan servis (Node/SPA arayuzu) yerelde kalir; eskiden tek bu servis butun konteyner
        # yolunu kapatiyordu (avenvail/avenvail: global.json 10.0.404 + Nuxt `frontend/`).
        if svc.get("framework") != "dotnet":
            plans.append((svc, None, None, None, None))
            continue
        m = _RUN.match(svc.get("run_command") or "")
        port = svc.get("port")
        if not m or not port:
            return info  # beklenmeyen bicim: dokunma
        need, version, _roll = sdk_requirement(repo_dir, repo_dir / m.group(1))
        image = None if need is None else _sdk_image(need, version, have, have_versions)
        plans.append((svc, port, m.group(1), image, need))
    if not any(p[3] for p in plans):
        return info
    from backend.services.polyglot import _containerize
    top = max(p[4] for p in plans if p[3] and p[4] is not None)
    # Fix #311: ortak ProjectReference'i olan servisler ayni bagli klasorde esanli `dotnet run` ile ortak projeyi
    # birlikte derler (yaris: "Could not load file or assembly"). Ortak durumda her servis once SIRAYLA
    # (kurulum adimi) kendi `dotnet build`ini yapar, calistirma `--no-build` olur. Aksi halde komutlar eskisi gibi.
    # Fix #334: csproj npm/yarn cagiriyorsa (SDK imajinda Node yok) derlemeden once konteynerde Node kurulur.
    node_notes: list[str] = []
    env = container_env(repo_dir)  # Fix #537
    if env != DOTNET_CONTAINER_ENV:
        node_notes.append("Fix #537: TreatWarningsAsErrors=true ve NuGet denetimi ele alınmamış; konteynerde NuGetAudit=false verildi")
    shared = shares_project_reference(repo_dir, [p[2] for p in plans if p[2]])
    services, images = [], []
    for svc, port, project, image, _need in plans:
        if project is None:  # Fix #223: dotnet olmayan servis aynen kalir
            services.append(svc)
            continue
        image = image or SDK_IMAGE.format(major=top)  # baska servis konteynerde: hepsi ayni modda calisir
        images.append(image)
        cmd = f"dotnet run --project {project} --urls http://0.0.0.0:{port}"
        install = None
        pre = ""
        sig = dotnet_node_signal(repo_dir, repo_dir / project)
        if sig:
            ver = node_version_for(repo_dir)
            pre = node_prelude(ver, sig[1])
            node_notes.append(f"Fix #334: {sig[0]} npm/yarn çağırıyor; konteynerde Node {ver} kurulur")
        aspire = "".join(f" {a}" for a in aspire_apphost.app_args(repo_dir, project))  # Fix #428
        cmd += aspire
        if shared:
            cmd = f"dotnet run --no-build --project {project} --urls http://0.0.0.0:{port}{aspire}"
            install = _containerize(repo_dir, port, image, None, f"dotnet build {project}",
                                    extra_env=env, app_port=port, **({"pre": pre} if pre else {}))
        services.append({**svc, "framework": "dotnet_docker", "install_command": install,
                         "run_command": _containerize(repo_dir, port, image, None, cmd, extra_env=env,
                                                      app_port=port, **({"pre": pre} if pre else {}))})
    if not services:
        return info
    note = (f"Fix #135/Fix #153: .NET SDK gereksinimi kurulu SDK'larla ({', '.join(map(str, have_versions)) or 'yok'}) "
            f"karşılanmıyor; resmî SDK imajı ({', '.join(dict.fromkeys(images))}) ve DOTNET_ROLL_FORWARD=Major kullanıldı")
    primary = services[0]
    return replace(info, framework="dotnet_docker", install_command=None, run_command=primary["run_command"],
                   entrypoint=None, services=services, detected_files=list(info.detected_files or []) + [note] + list(dict.fromkeys(node_notes)))
