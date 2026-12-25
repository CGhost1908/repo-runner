"""Fix #797: Turkce/Azerice Windows'ta yerel .NET sureci varsayilan olarak en-US kulturuyle calisir.

Gercek gunluk (Deali-Axy/StarBlog a76bebd): `SQL logic error: AUTOINCREMENT is only allowed on an INTEGER PRIMARY KEY`.
Neden: FreeSql 3.5.305 sutun turunu `DbType.ToUpper()` ile buyutuyor (UtilsExpressionTree.cs:222); tr-TR'de `integer`
`İNTEGER` olur ve SQLite bunu INTEGER saymaz. Kitaplik 3.5.312'de `ToUpperInvariant` ile duzeltti; ayni hata sinifi
kulturu belirtmeyen her `ToUpper/ToLower` cagrisinda var.

Neden baslangic kancasi: Windows'ta .NET kulturu kullanicinin bolge ayarindan alir, ortam degiskeni yoktur (LANG okunmaz).
`DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` fazla genis: `new CultureInfo("pt")` hata verir, SqlClient calismayi reddeder.
Kanca yalniz VARSAYILAN is parcacigi kulturunu degistirir: uygulamanin kendi sectigi kultur, istek basina yerellestirme
ve arayuz dili (CurrentUICulture) aynen kalir.

Yuklenemeyen kanca sureci acilista oldurur; bu yuzden dosya en eski calisma zamaninin yukleyebilecegi basvuruyla
derlenir, bu saglanamiyorsa ya da derleme olmazsa kanca hic verilmez.
"""
import hashlib
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Callable, Optional

HOOKS = "DOTNET_STARTUP_HOOKS"
DOTTED_I_LANGUAGES = frozenset({"tr", "az"})  # i -> İ, I -> ı
COMPILE_TIMEOUT_S = 60
_SOURCE = """using System.Globalization;
internal class StartupHook
{
    public static void Initialize()
    {
        try { CultureInfo.DefaultThreadCurrentCulture = new CultureInfo("en-US"); }
        catch (CultureNotFoundException) { }
    }
}
"""
_LOCK = threading.Lock()


def system_culture() -> str:
    """Windows kullanici bolgesi (`tr-TR`); baska sistemde bos: orada .NET, LANG ortam degiskenini okur."""
    if os.name != "nt":
        return ""
    import ctypes
    buf = ctypes.create_unicode_buffer(85)
    return buf.value if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, len(buf)) else ""


def _versions(folder: Path) -> list[tuple[tuple[int, ...], Path]]:
    """Kararli surum klasorleri, eskiden yeniye."""
    try:
        names = [p for p in folder.iterdir() if p.is_dir() and all(x.isdigit() for x in p.name.split("."))]
    except OSError:
        return []
    return sorted((tuple(int(x) for x in p.name.split(".")), p) for p in names)


def _compile_command(root: Path, out: Path, source: Path) -> Optional[list[str]]:
    runtimes = _versions(root / "shared" / "Microsoft.NETCore.App")
    packs = _versions(root / "packs" / "Microsoft.NETCore.App.Ref")
    compilers = [c for _, sdk in _versions(root / "sdk") if (c := sdk / "Roslyn" / "bincore" / "csc.dll").is_file()]
    if not runtimes or not packs or not compilers or packs[0][0][0] > runtimes[0][0][0]:
        return None
    refs = sorted((packs[0][1] / "ref").glob("net*/System.Runtime.dll"))
    if not refs:
        return None
    return [str(root / ("dotnet.exe" if os.name == "nt" else "dotnet")), "exec", str(compilers[-1]), "-nologo", "-noconfig",
            "-nostdlib", "-target:library", "-deterministic", f"-r:{refs[0]}", f"-out:{out}", str(source)]


def ensure_hook(base: Optional[Path] = None) -> Optional[Path]:
    """Kanca dosyasi; Repo Runner'in klasorunde bir kez derlenir. Hazirlanamazsa None."""
    exe = shutil.which("dotnet")
    if exe is None:
        return None
    root = Path(exe).resolve().parent
    folder = base or Path.home() / ".repo-runner" / "tools" / "dotnet-culture"
    key = hashlib.sha256(f"{_SOURCE}{root}{[v for v, _ in _versions(root / 'shared' / 'Microsoft.NETCore.App')]}".encode())
    hook = folder / key.hexdigest()[:12] / "RepoRunnerCultureHook.dll"
    with _LOCK:
        if hook.is_file():
            return hook
        try:
            work = hook.parent / "build"
            work.mkdir(parents=True, exist_ok=True)
            source, built = work / "StartupHook.cs", work / hook.name
            source.write_text(_SOURCE, encoding="utf-8")
            command = _compile_command(root, built, source)
            if command is None:
                return None
            done = subprocess.run(command, cwd=str(work), capture_output=True, stdin=subprocess.DEVNULL,
                                  timeout=COMPILE_TIMEOUT_S, check=False)
            if done.returncode != 0 or not built.is_file():
                return None
            os.replace(built, hook)
        except (OSError, subprocess.SubprocessError):
            return None
    return hook


def with_neutral_culture(cmd: list[str], env: dict[str, str], log: Optional[Callable[[str], None]] = None) -> dict[str, str]:
    """Yerel `dotnet` komutunun ortami; kosul yoksa `env` aynen doner."""
    if not cmd or Path(str(cmd[0])).stem.lower() != "dotnet":
        return env
    culture = system_culture()
    if culture.split("-")[0].lower() not in DOTTED_I_LANGUAGES:
        return env
    hook = ensure_hook()
    if hook is None:
        if log:
            log(f"[WARNING] Fix #797: .NET kültür kancası hazırlanamadı; uygulama {culture} kültürüyle çalışıyor.")
        return env
    if log:
        log(f"[INFO] Fix #797: Windows bölgesi {culture}; .NET uygulaması varsayılan en-US kültürüyle çalışıyor (i/İ dönüşümü).")
    return {**env, HOOKS: os.pathsep.join(x for x in (env.get(HOOKS), str(hook)) if x)}
