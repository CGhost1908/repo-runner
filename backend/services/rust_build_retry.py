"""Derlemesi BAGIMLILIK surumu/derleyici uyumsuzluguyla dusen Rust uygulamasi, nedeni gideren tek degisiklikle yeniden denenir.

Fix #525 (mCaptcha/mCaptcha 4dde2e7): `the trait bound `!: FromRedisValue` is not satisfied` (redis 0.23.3). Rust 1.100.0
surum notu: "The never type fallback was changed to `!` on all editions"; eski crate'ler yalniz onceki derleyiciyle derlenir.
Derleyici iletisi degisikligi kendisi soyler (issue #148922). Ayni komut bir kez `rust:1.99` imajinda calisir.
Fix #526 (duyet/glossary-rs 6c868ad): `unresolved import `actix_rt::net`` + `the item is gated behind the `net` feature`:
Cargo.lock'taki actix-server 2.7.0, bagimliliginin yeni surumunun ozellik arkasina aldigi modulu istemeden kullaniyor.
Kusur kayit defterindeki crate'te oldugundan yalniz O crate `cargo update -p ad@surum` ile uyumlu surume cikarilir.
Fix #572 (duyet/glossary-rs 4c206d0): `actix-server` guncellendi ama kilitteki tokio 1.51'in altinda kaldigi icin yalniz 2.8.0'a
cikti; `net` ozelligini isteyen ilk surum 2.10.0, o da tokio ^1.51 istiyor. `--recursive` crate'in kendi bagimliliklarinin
kilidini de acar. Kilit dosyasi calisma klasorunde kaldigindan ikinci kosuda `ad@eskisurum` eslesmez: bu, derlemeyi durdurmaz.
Fix #578 (rust-ui/ui 4c206d0): `failed to build archive ...: Cannot allocate memory (os error 12)`. Derlenen paketler calisma
klasorundeki target'ta kaldigindan ayni komut bir kez CARGO_BUILD_JOBS=1 ile kaldigi yerden surer.
Fix #578 (mCaptcha c73f255): #525'in imzasi yazildigi halde cargo oteki isleri bitirirken saglik suresi doldu, surec olmedigi icin
yeniden deneme hic calismadi. `doomed`: bagimlilik artik derlenemez, surecin cikmasi beklenmez.
Fix #650 (rust-ui/ui e7d2f80): cekirdek derlemeyi hata satiri birakmadan oldurur (`Exit code: 137`, son satirlar `Compiled [n/m]`);
derleme surerken 137 ayni bellek yetersizligidir. Uygulama acildiktan sonraki 137 bu kurala girmez.
Fix #852 (intelligentwolf/WolfStack 9265f66): cargo nedeni alt satira yazar (`Caused by:` / `process didn't exit successfully:
`.../rustc ...` (signal: 9, SIGKILL: kill)`); `error:` satirinda sinyal yoktur. Yalniz rustc'nin oldurulmesi sayilir.
Depo kodundaki hata bu kurallara girmez. Yerel (Windows) derleme de resmi Linux imajinda yeniden denenir.
"""
import re
import shutil
from pathlib import Path
from typing import Optional

RETRY_KEY = "rust_build_retry"
MAX_TRIES = 3
PREVIOUS_RUST = "1.99"  # `!` geri dususu degismeden onceki son surum
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_NEVER_BOUND = re.compile(r"the trait bound `!: [^`]+` is not satisfied")
_NEVER_NOTE = re.compile(r"changes to Rust's type-inference algorithm \(see issue #148922")
_GATED = re.compile(r"the item is gated behind the `[\w-]+` feature")
_UNRESOLVED = re.compile(r"^error\[E043[23]\]: ")
_REGISTRY_SRC = re.compile(r"-->\s.*[\\/]registry[\\/]src[\\/][^\\/]+[\\/]([A-Za-z0-9_-]+?)-(\d+\.\d+\.\d+[\w.+-]*)[\\/]")
_FAILED = re.compile(r"^error: could not compile `([\w-]+)` \(lib\)")
_IMAGE = re.compile(r"(?<![\w./-])rust:1(?=\s)")
_NO_MEMORY = re.compile(r"\berror: .*(?:Cannot allocate memory \(os error 12\)|\(signal: 9, SIGKILL)"
                        r"|^\s*process didn't exit successfully: `\S*rustc .*\(signal: 9, SIGKILL")
_EXIT_137 = re.compile(r"^\[ERROR\] .*\(Exit code: 137\)")
_COMPILING = re.compile(r"^\s*(?:Compiling|Building) \S|\bINFO Compiled \[\s*\d+/\d+\]")
_BUILT = re.compile(r"^\s*(?:Finished|Running) [`\w]|build completed successfully.*server", re.IGNORECASE)
_JOBS = re.compile(r"(?<!\S)-e CARGO_BUILD_JOBS=\d+(?=\s)")
_CARGO = re.compile(r"\bcargo (?:build|run)\b")


def _last_attempt(lines) -> list[str]:
    items = [_ANSI.sub("", str(x)).rstrip() for x in (lines or ())]
    start = max((i for i, x in enumerate(items) if x.startswith("$ ")), default=-1) + 1
    return items[start:]


def never_type_signature(lines) -> bool:
    text = "\n".join(_last_attempt(lines))
    return bool(_NEVER_BOUND.search(text) and _NEVER_NOTE.search(text))


def gated_crate(lines) -> Optional[str]:
    """Kapali ozellige takilan KAYIT DEFTERI crate'i (`ad@surum`); depo kodu ise None."""
    items = _last_attempt(lines)
    failed = {m.group(1) for x in items if (m := _FAILED.match(x))}
    if not failed or not any(_GATED.search(x) for x in items):
        return None
    for i, line in enumerate(items):
        if _UNRESOLVED.match(line):
            m = next((m for x in items[i + 1:i + 3] if (m := _REGISTRY_SRC.search(x))), None)
            if m and m.group(1) in failed:
                return f"{m.group(1)}@{m.group(2)}"
    return None


def doomed(run: dict, lines) -> bool:
    """Fix #578: surec yasasa da derleme basarisiz ve bu modulun denenmemis bir caresi var."""
    items = _last_attempt(lines)
    if not any(x.startswith("error: could not compile ") for x in items):
        return False
    key = PREVIOUS_RUST if never_type_signature(items) else gated_crate(items)
    return key is not None and key not in (run.get(RETRY_KEY) or [])


def _killed_while_compiling(lines) -> bool:
    items = _last_attempt(lines)
    if not any(_EXIT_137.match(x) for x in items[-5:]):
        return False
    last = max((i for i, x in enumerate(items) if _COMPILING.search(x)), default=-1)
    return last >= 0 and not any(_BUILT.search(x) for x in items[last:])


def _single_job(tried: list, lines, svc: dict) -> Optional[dict]:
    cmd = str(svc.get("run_command") or "")
    if "memory" in tried or not cmd.startswith("docker run ") or "CARGO_BUILD_JOBS=1 " in cmd:
        return None
    if not any(_NO_MEMORY.search(x) for x in _last_attempt(lines)) and not _killed_while_compiling(lines):
        return None
    new = _JOBS.sub("-e CARGO_BUILD_JOBS=1", cmd, count=1)
    if new == cmd:
        new = cmd.replace("docker run ", "docker run -e CARGO_BUILD_JOBS=1 ", 1)
    return {**svc, "install_command": None, "run_command": new}


def _in_container(svc: dict, repo_dir: Path) -> Optional[dict]:
    if str(svc.get("run_command") or "").startswith("docker run "):
        return svc
    if not shutil.which("docker") or svc.get("working_dir") not in (".", "", None):
        return None
    from backend.services import polyglot
    info = polyglot.analyze_polyglot(repo_dir, int(svc.get("port") or 0), [], [], force_container=True)
    if info is None or not str(info.framework).endswith("_docker") or not info.services or not info.run_command:
        return None
    return {**svc, **info.services[0]}


def _published_app(tried: list, lines, svc: dict, repo_dir: Path) -> Optional[dict]:
    from backend.services import node_pm, published_cli_app
    if "npm" in tried or not shutil.which("docker"):
        return None
    app = published_cli_app.plan(_last_attempt(lines), repo_dir, int(svc.get("port") or 0))
    if app is None:
        return None
    pkg_dir = app.pop("package_dir")
    major = node_pm.declared_node_major(pkg_dir) or node_pm.native_node_major()
    return node_pm.containerize_node_service(app, repo_dir, major) if major else None


def plan_retry(run: dict, lines, svc: dict, repo_dir: Path) -> Optional[tuple[dict, str]]:
    """(yeni servis, gunluk aciklamasi) ya da None. Ayni duzeltme iki kez uygulanmaz, en cok MAX_TRIES deneme."""
    tried = list(run.get(RETRY_KEY) or [])
    if len(tried) >= MAX_TRIES or not str(svc.get("framework") or "").startswith("rust"):
        return None
    if site := _published_app(tried, lines, svc, repo_dir):  # Fix #529
        run[RETRY_KEY] = [*tried, "npm"]
        return site, ("Rust kaynağı depoda olmayan üretilmiş dosyayı istiyor; deponun talimatındaki uygulama aracın npm'de "
                      "yayımlanan hazır sürümüyle çalıştırılıyor (Fix #529)")
    if calm := _single_job(tried, lines, svc):  # Fix #578
        run[RETRY_KEY] = [*tried, "memory"]
        return calm, "derlerken bellek yetmedi; derlenenler korunarak tek işle sürdürülüyor (Fix #578/#650)"
    crate = None if never_type_signature(lines) else gated_crate(lines)
    key = crate or (PREVIOUS_RUST if never_type_signature(lines) else None)
    if key is None or key in tried:
        return None
    base = _in_container(svc, repo_dir)
    if base is None:
        return None
    cmd = base["run_command"]
    if crate:
        new = _CARGO.sub(lambda m: f"(cargo update -p {crate} --recursive || true) && {m.group(0)}", cmd, count=1)
        note = (f"{crate} kendi bağımlılığıyla uyumsuz; `cargo update -p {crate} --recursive` ile uyumlu sürüme "
                "çıkarılıyor (Fix #526/#572)")
    else:
        new = _IMAGE.sub(f"rust:{PREVIOUS_RUST}", cmd, count=1)
        if new != cmd and any((repo_dir / f).is_file() for f in ("rust-toolchain.toml", "rust-toolchain")):
            new = new.replace("docker run ", f"docker run -e RUSTUP_TOOLCHAIN={PREVIOUS_RUST} ", 1)
        note = f"bağımlılık Rust 1.100'ün `!` değişikliğiyle derlenmiyor; rust:{PREVIOUS_RUST} imajı kullanılıyor (Fix #525)"
    if new == cmd:
        return None
    run[RETRY_KEY] = [*tried, key]
    return {**base, "install_command": None, "run_command": new}, note
