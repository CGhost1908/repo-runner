"""Fix #218: depoda bulunmayan, .gitignore'daki bir dizine yazan kod uretim betigi (`proto:gen` vb.) baslatmadan once calisir.

Neden: uretilmis kaynak (`src/generated`) surume girmez; kurulum da uretmez. Uygulama `ERR_MODULE_NOT_FOUND Cannot find
package '@src/generated'` ile duser (Nerimity/nerimity-server: `proto:gen` = `proto-loader-gen-types --outDir=src/generated`).

Kural yalniz kesin sinyalde calisir; belirsizlikte komut ayni kalir:
  * calistirilan paketin package.json'unda adi gen/generate/codegen/proto ile iliskili TEK betik var ve govdesi yalniz tek
    basit komut (zincir/boru/degisken yok) + acik cikti bayragi (`--outDir`, `--out-dir`, `--output-dir`, `--out`, `--output`,
    `-o`) ile paket icinde goreli bir dizine isaret ediyor;
  * o dizin .gitignore tarafindan dislaniyor (olumsuzlama satiri yok) ve diskte yok ya da bos;
  * yasam dongusu betikleri (pre/postinstall, prepare, predev, prestart, prebuild ve calistirilan betigin kendisi) o betigi
    cagirmiyor.
Komut `(<pm> run <betik> || echo WARNING...) && <komut>`: uretim basarisiz olsa da baslatma denenir (eskisinden kotu degil).
Fix #858 (paoloviviani/Cerea): govdesi `paraglide-js compile` olan betik adindan bagimsiz adaydir; cikti dizini bayrakta ya da
proje klasorundeki `paraglide.config.*` icinde yazar. Vite eklentisi ayni 9500 dosyayi izleyici acikken saniyede ~16 dosyayla
yaziyordu ve port acilmiyordu; deponun kendi betigi 26 sn'de bitiyor, eklenti hazir ciktiyi kullaniyor.
Yalniz komut dizesi uretilir; dosya sistemine yazilmaz, sistem programi kurulmaz.
"""
import fnmatch
import json
import re
from pathlib import Path
from typing import Optional

_NAME = re.compile(r"^(?:(?:gen|generate|codegen|proto|protos|protobuf)(?:[:_-][\w:-]+)?|[\w-]+[:_-](?:gen|generate|codegen))$")
_OUT_FLAG = re.compile(r"(?:^|\s)(?:--outDir|--outdir|--out-dir|--output-dir|--out|--output|-o)(?:=|\s+)([\w@./-]+)(?=\s|$)")
_PARAGLIDE = re.compile(r"(?:npx\s+)?paraglide-js compile\b")
_PROJECT_FLAG = re.compile(r"\s--project(?:=|\s+)([\w@./-]+)")
_CONFIG_OUTDIR = re.compile(r"^\s*outdir\s*:\s*['\"]([\w@./-]+)['\"]", re.MULTILINE)
_BAD_CHARS = re.compile(r"[&|;<>`$()\n\"'\\]|^[A-Za-z_]\w*=")
_LIFECYCLE = ("preinstall", "install", "postinstall", "prepare", "predev", "prestart", "prebuild")
_PM_OK = ("npm", "yarn", "pnpm")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _scripts(pkg_dir: Path) -> dict:
    try:
        data = json.loads(_read(pkg_dir / "package.json"))
    except ValueError:
        return {}
    s = data.get("scripts") if isinstance(data, dict) else None
    return s if isinstance(s, dict) else {}


def _paraglide_outdir(pkg_dir: Path, body: str) -> list[str]:
    """Fix #858: `paraglide-js compile` betiginin yapilandirmadaki cikti dizini ([] = yazmiyor)."""
    project = _PROJECT_FLAG.search(body)
    folder = pkg_dir / (project[1] if project else "project.inlang")
    texts = (_read(folder / f"paraglide.config.{ext}") for ext in ("ts", "js", "mjs"))
    return next((found for found in map(_CONFIG_OUTDIR.findall, texts) if found), [])


def _codegen_candidates(scripts: dict, pkg_dir: Path) -> list[tuple[str, str]]:
    """[(betik adi, goreli cikti dizini)] -- adi uyan, tek basit komut ve acik cikti dizini olan betikler."""
    out = []
    for name, body in scripts.items():
        if not isinstance(name, str) or not isinstance(body, str):
            continue
        paraglide = bool(_PARAGLIDE.match(body.strip()))
        if not paraglide and not _NAME.match(name):
            continue
        if _BAD_CHARS.search(body.strip()):
            continue
        flags = _OUT_FLAG.findall(body) or (_paraglide_outdir(pkg_dir, body) if paraglide else [])
        if len(flags) != 1:
            continue
        rel = flags[0]
        while rel.startswith("./"):
            rel = rel[2:]
        rel = rel.rstrip("/")
        if not rel or rel.startswith(("/", "~")) or ".." in rel.split("/") or "." in rel.split("/"):
            continue
        out.append((name, rel))
    return out


def _gitignored(rel: str, text: str) -> bool:
    """rel (posix, paket kokune gore) .gitignore'da dizin/yol olarak dislaniyor mu. Olumsuzlama satiri varsa belirsiz -> False."""
    hit = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            if line.rsplit("/", 1)[-1] in ("!.keep", ".keep", ".gitkeep", "!.gitkeep"):
                continue  # Rails/Node'un bos dizin isaretcisi: dizin icerigi yine dislanir
            # Fix #248: yalniz rel'i (ya da altini/ustunu) yeniden dahil edebilen olumsuzlama belirsizlik yaratir; ilgisiz
            # olanlar (`!/.env.test`, `!/tmp/pids/`: Rails varsayilan .gitignore'u) karari bozmaz.
            neg = line[1:].strip().lstrip("/").rstrip("/")
            if neg.endswith("/*"):
                neg = neg[:-2]
            if (not neg or rel == neg or rel.startswith(neg + "/") or neg.startswith(rel + "/")
                    or (any(c in neg for c in "*?[") and fnmatch.fnmatchcase(rel, neg))):
                return False
            continue
        pat = line.lstrip("/").rstrip("/")
        if pat.endswith("/*"):
            pat = pat[:-2]
        if not pat:
            continue
        if rel == pat or rel.startswith(pat + "/") or (any(c in pat for c in "*?[") and fnmatch.fnmatchcase(rel, pat)):
            hit = True
    return hit


def _dir_has_files(d: Path) -> bool:
    try:
        return d.is_dir() and any(p.name != ".keep" for p in d.rglob("*") if p.is_file())
    except OSError:
        return False


def with_codegen_script(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #218: uretilmemis .gitignore'lu cikti dizini icin kod uretim betigini komutun basina ekler; belirsizse ayni kalir."""
    from backend.services.detector_node import _ENV_PREFIX_RE, _PM_RUN_RE
    if not run_cmd or pm not in _PM_OK:
        return run_cmd
    pkg_dir = pkg_path.parent
    scripts = _scripts(pkg_dir)
    cands = _codegen_candidates(scripts, pkg_dir)
    if len(cands) != 1:
        return run_cmd
    name, rel = cands[0]
    if not re.fullmatch(r"[\w:.-]+", name) or name in run_cmd:
        return run_cmd
    ignore_roots = [pkg_dir, *list(pkg_dir.parents)[:3]]
    ignored = False
    for i, base in enumerate(ignore_roots):
        sub = rel if i == 0 else (pkg_dir.relative_to(base) / rel).as_posix()
        if _gitignored(sub, _read(base / ".gitignore")):
            ignored = True
        if (base / ".git").exists():
            break
    if not ignored or _dir_has_files(pkg_dir / rel):
        return run_cmd
    env = _ENV_PREFIX_RE.match(run_cmd)
    rest = run_cmd[env.end():] if env else run_cmd
    m = _PM_RUN_RE.match(rest)
    hooks = [name, *(k for k in _LIFECYCLE), *( [f"pre{m.group(1)}", m.group(1)] if m else [])]
    for k in hooks:
        body = scripts.get(k)
        if isinstance(body, str) and k != name and re.search(rf"(?<![\w:-]){re.escape(name)}(?![\w:-])", body):
            return run_cmd
    gen = f"({pm} run {name} || echo WARNING: codegen script {name} failed)"
    return f"{gen} && {env.group(0) if env else ''}{rest}"  # ortam atamasi alt kabuktan once gecersiz: komuta tasinir
