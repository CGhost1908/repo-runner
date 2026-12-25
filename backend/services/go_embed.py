"""Fix #157: `//go:embed` deseni hicbir dosyayla eslesmiyorsa (`pattern web/dist: no matching files found`) Go derlenmez.

opsre/go-ldap-admin (public/static/static.go: `//go:embed all:dist`) ve ppxb/miyabi (embed.go: `//go:embed web/dist`):
gomulen arayuz dizini depoda yok (derleme ciktisi). Plan analizi yan etkisizdir: yalniz dosyalari okur ve konteynerde
calisacak kabuk parcasi (`docker_pre`) uretir. Repoda build script'li bir package.json'in cikti dizini eksik hedefi
kapsiyorsa once o arayuz derlenir; derlenecek arayuz yoksa (ya da derleme basarisiz olursa) yalniz eksik hedefe kucuk
bir yer tutucu dosya konur. Var olan dosya ezilmez, repo disina cikan/sembolik baglantili yola yazilmaz.
"""
import fnmatch
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

_EMBED_LINE = re.compile(r"^[ \t]*//go:embed[ \t]+(.+?)[ \t]*$", re.M)
_EMBED_TOKEN = re.compile(r'"([^"\\]*)"|`([^`]*)`|(\S+)')
_GLOB_CHARS = re.compile(r"[*?\[]")
# Kabuk komutuna konacak adlar: tek tirnak/cift tirnak/dolar/ters egik cizgi/satir sonu yok (_containerize " -> ' cevirir)
_SAFE_PATH = re.compile(r"^[\w.@%+=:,/ *?\[\]\-]+$")
# Fix #216: 300 gercek bir main paketi kapanisini kesiyordu (482 dosya, ~0.6 sn); sinir yalniz kaçak tarama icin
_MAX_FILES = 3000
_MAX_PKGS = 100
_MAX_BYTES = 300_000
_MAX_TARGETS = 8
_MAX_FE_DEPTH = 3
_PLACEHOLDER_TEXT = "Repo Runner yer tutucu: arayuz derlenmedi, //go:embed hedefi eksikti"
_APT_NODE = ("(apt-get update && apt-get install -y --no-install-recommends curl ca-certificates nodejs npm"
             " || echo 'UYARI: Node kurulamadi, arayuz derlenemeyebilir')")


def _embed_patterns(text: str) -> list[tuple[str, bool]]:
    """Dosyadaki //go:embed desenleri: [(desen, all_oneki_var)]. Tirnaklilar, cogul desenler ve `all:` desteklenir."""
    out = []
    for m in _EMBED_LINE.finditer(text):
        for dq, bq, bare in _EMBED_TOKEN.findall(m.group(1)):
            pat = dq or bq or bare
            if bare and bare.startswith("//"):
                break  # satir sonu yorumu
            allp = pat.startswith("all:")
            if allp:
                pat = pat[4:]
            if pat:
                out.append((pat, allp))
    return out


def missing_packages(repo_dir: Path) -> list[str]:
    """Fix #690: calistirilacak main paketinin istedigi, modulun kendi yolunda olup klasoru bulunmayan paketler."""
    missing: list[str] = []
    return sorted(missing) if _closure_patterns(repo_dir, missing.append) is not None else []


def _closure_patterns(repo_dir: Path, on_missing: Callable[[str], None] = lambda _rel: None
                      ) -> Optional[list[tuple[str, str, bool]]]:
    """Calistirilacak main paketinin ve ayni modul icindeki yerel paketlerinin (gecisli) derlemeye giren .go
    dosyalarindaki embed desenleri: [(paket_dizini (repo'ya gore), desen, all)]. Cozulemezse None."""
    from backend.services.polyglot import (_go_imports, _go_main_target, _go_module_path, _go_pkg_files,
                                           _go_split_source)
    mod = _go_module_path(repo_dir)
    if not mod:
        return None
    target = _go_main_target(repo_dir)
    start = "." if target == "." else target[2:].strip("/")
    queue, seen, found, files_read = [start], {start}, [], 0
    while queue:
        rel = queue.pop()
        pkg_dir = repo_dir if rel == "." else repo_dir.joinpath(*rel.split("/"))
        files = _go_pkg_files(pkg_dir)
        if not files:
            if not os.path.lexists(pkg_dir):
                on_missing(rel)
            continue
        for f in files:
            files_read += 1
            if files_read > _MAX_FILES:
                return None
            try:
                if f.stat().st_size > _MAX_BYTES:
                    continue
                text = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for pat, allp in _embed_patterns(text):
                found.append((rel, pat, allp))
            nocomment, _code = _go_split_source(text)
            for imp in _go_imports(nocomment):
                if not (imp == mod or imp.startswith(mod + "/")):
                    continue
                sub = "." if imp == mod else imp[len(mod) + 1:].strip("/")
                parts = [] if sub == "." else sub.split("/")
                if sub in seen or any(p in ("vendor", "testdata", "..") for p in parts):
                    continue
                if any((repo_dir.joinpath(*parts[:i]) / "go.mod").is_file() for i in range(1, len(parts) + 1)):
                    continue  # alt modul: ayri modul, bu kapsamda degil
                seen.add(sub)
                if len(seen) > _MAX_PKGS:
                    return None
                queue.append(sub)
    return found


def _has_embeddable(directory: Path, allp: bool) -> bool:
    """Go dizin gomme kurali: `.`/`_` ile baslayan ad (all: yoksa) sayilmaz; en az bir normal dosya gerekir."""
    count = 0
    for root, dirs, files in os.walk(directory, followlinks=False):
        if not allp:
            dirs[:] = [d for d in dirs if not d.startswith((".", "_"))]
        for fn in files:
            count += 1
            if count > 5000:
                return True
            if not allp and fn.startswith((".", "_")):
                continue
            p = Path(root) / fn
            if p.is_file() and not p.is_symlink():
                return True
    return False


def _expand(base: Path, comps: list[str], depth: int = 0):
    if not comps:
        yield base
        return
    if depth > 12:
        return
    c, rest = comps[0], comps[1:]
    if _GLOB_CHARS.search(c):
        try:
            names = sorted(os.listdir(base))
        except OSError:
            return
        for n in names:
            if fnmatch.fnmatchcase(n, c):
                yield from _expand(base / n, rest, depth + 1)
    else:
        p = base / c
        if os.path.lexists(p):
            yield from _expand(p, rest, depth + 1)


def pattern_matches(pkg_dir: Path, pattern: str, allp: bool) -> bool:
    """Desen paket dizinine gore en az bir gomulebilir dosyayla eslesiyor mu."""
    comps = [c for c in pattern.split("/") if c]
    for p in _expand(pkg_dir, comps):
        if p.is_symlink():
            continue
        if p.is_file() or (p.is_dir() and _has_embeddable(p, allp)):
            return True
    return False


def _safe_rel(repo_dir: Path, rel: str) -> bool:
    """Repo icinde, `..`/mutlak yol/sembolik baglanti/.git icermeyen, kabukta guvenle tirnaklanabilir goreli yol."""
    if not rel or rel.startswith("/") or "\\" in rel or not _SAFE_PATH.match(rel):
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..", ".git") for p in parts):
        return False
    cur = repo_dir
    for p in parts:
        cur = cur / p
        if os.path.islink(cur):
            return False
        if not os.path.lexists(cur):
            break
    try:
        cur.resolve().relative_to(repo_dir.resolve())
    except (ValueError, OSError):
        return False
    return True


def _q(s: str) -> str:
    return "'" + s + "'"


def _join(a: str, b: str) -> str:
    return b if a in ("", ".") else f"{a}/{b}"


def _glob_name(glob: str) -> Optional[str]:
    """Glob'la gercekten eslesen, `.`/`_` ile baslamayan ornek dosya adi."""
    for cand in (glob.replace("*", "placeholder").replace("?", "x"), "index.html", "placeholder.txt", "placeholder"):
        if (fnmatch.fnmatchcase(cand, glob) and cand and "[" not in cand and "]" not in cand
                and not cand.startswith((".", "_"))):
            return cand
    return None


def _placeholder_cmd(repo_dir: Path, pkg_rel: str, pattern: str, allp: bool) -> Optional[tuple[str, str]]:
    """(repo'ya gore hedef dizin/yol, kabuk komutu) ya da desteklenmiyorsa None. Yalniz komut dizesi uretir."""
    comps = [c for c in pattern.split("/") if c]
    k = next((i for i, c in enumerate(comps) if _GLOB_CHARS.search(c)), None)
    text = _q(_PLACEHOLDER_TEXT)
    if k is None:
        rel = _join(pkg_rel, "/".join(comps))
        if not _safe_rel(repo_dir, rel):
            return None
        full = repo_dir.joinpath(*rel.split("/"))
        name = comps[-1]
        if os.path.lexists(full) and not full.is_dir():
            return None  # var olan dosya/baglanti: dokunma
        ext = os.path.splitext(name)[1]
        if ext and not os.path.isdir(full):  # uzantili ad: dosya gomuluyor
            parent = rel.rsplit("/", 1)[0] if "/" in rel else "."
            mk = f"mkdir -p {_q(parent)} && " if parent != "." else ""
            return rel, f"[ -e {_q(rel)} ] || {{ {mk}echo {text} > {_q(rel)}; }}"
        flt = "" if allp else " ! -name '.*' ! -name '_*'"
        guard = f"find {_q(rel)} -type f{flt} 2>/dev/null | grep -q ."
        return rel, f"{guard} || {{ mkdir -p {_q(rel)} && echo {text} > {_q(_join(rel, 'index.html'))}; }}"
    if k != len(comps) - 1:
        return None  # dizin bileseninde glob: tutarli yer tutucu uretilemez
    glob = comps[-1]
    name = _glob_name(glob)
    dir_rel = _join(pkg_rel, "/".join(comps[:-1])) if comps[:-1] else (pkg_rel or ".")
    if not name:
        return None
    full_rel = _join(dir_rel, name)
    if not _safe_rel(repo_dir, full_rel) or (dir_rel != "." and not _safe_rel(repo_dir, dir_rel)):
        return None
    if os.path.lexists(repo_dir.joinpath(*full_rel.split("/"))):
        return None
    mk = f"mkdir -p {_q(dir_rel)} && " if dir_rel != "." else ""
    guard = f"find {_q(dir_rel)} -maxdepth 1 -name {_q(glob)} 2>/dev/null | grep -q ."
    return dir_rel, f"{guard} || {{ {mk}echo {text} > {_q(full_rel)}; }}"


def _frontends(repo_dir: Path) -> list[dict]:
    """build script'li package.json'lar: [{dir, outs: {cikti dizinleri (repo'ya gore)}}]."""
    out = []
    for root, dirs, files in os.walk(repo_dir, followlinks=False):
        rel = Path(root).relative_to(repo_dir).as_posix()
        depth = 0 if rel == "." else rel.count("/") + 1
        dirs[:] = sorted(d for d in dirs if d not in ("node_modules", "vendor", "testdata") and not d.startswith("."))
        if depth >= _MAX_FE_DEPTH:
            dirs[:] = []
        if "package.json" not in files:
            continue
        try:
            data = json.loads((Path(root) / "package.json").read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            continue
        scripts = data.get("scripts") if isinstance(data, dict) else None
        if not isinstance(scripts, dict) or not isinstance(scripts.get("build"), str):
            continue
        outs = {"dist", "build", "out"}
        extra = []
        for cfg in ("vite.config.ts", "vite.config.js", "vite.config.mjs", "vue.config.js", "vue.config.ts"):
            try:
                extra.append((Path(root) / cfg).read_text(encoding="utf-8", errors="ignore")[:100_000])
            except OSError:
                pass
        extra.append(scripts["build"])
        for text in extra:
            for m in re.finditer(r"(?:outDir|outputDir|--outDir|--dist-dir|--output-path)[\s:=]+['\"]?([\w./@-]+)", text):
                outs.add(m.group(1))
        norm = set()
        for o in outs:
            joined = os.path.normpath(os.path.join(rel if rel != "." else "", o)).replace("\\", "/")
            if joined and not joined.startswith(("..", "/")) and joined != ".":
                norm.add(joined)
        out.append({"dir": rel, "outs": norm})
    return out


def _frontend_cmd(repo_dir: Path, fe_dir: str) -> Optional[str]:
    from backend.services.node_pm import detect_package_manager
    if not _safe_rel(repo_dir, fe_dir) and fe_dir != ".":
        return None
    pkg_dir = repo_dir if fe_dir == "." else repo_dir.joinpath(*fe_dir.split("/"))
    pm = detect_package_manager(pkg_dir)
    if pm == "npm":
        prep, install = "", ("npm ci" if (pkg_dir / "package-lock.json").is_file() else "npm install")
    else:
        prep, install = f"npm install -g {pm} && ", f"{pm} install"
    cd = "" if fe_dir == "." else f"cd {_q(fe_dir)} && "
    return f"({cd}{prep}{install} && {pm} run build) || echo 'UYARI: arayuz derlenemedi, yer tutucu kullanilacak'"


def go_embed_plan(repo_dir: Path) -> dict:
    """Eslesmeyen //go:embed desenleri icin plan parcasi: {} (sorun yok/desteklenmiyor) ya da
    {docker_pre, docker_only, note}. Dosya sistemine yazmaz."""
    try:
        patterns = _closure_patterns(repo_dir)
    except OSError:
        return {}
    if not patterns:
        return {}
    missing, seen_pat = [], set()
    for pkg_rel, pat, allp in patterns:
        if (pkg_rel, pat) in seen_pat or ".." in pat.split("/") or pat.startswith("/"):
            continue
        seen_pat.add((pkg_rel, pat))
        pkg_dir = repo_dir if pkg_rel == "." else repo_dir.joinpath(*pkg_rel.split("/"))
        if not pattern_matches(pkg_dir, pat, allp):
            missing.append((pkg_rel, pat, allp))
    if not missing:
        return {}
    cmds, targets, label = [], [], []
    for pkg_rel, pat, allp in missing[:_MAX_TARGETS]:
        res = _placeholder_cmd(repo_dir, pkg_rel, pat, allp)
        if res:
            targets.append(res[0])
            cmds.append(res[1])
            label.append(_join(pkg_rel, pat))
    if not cmds:
        return {}
    fes, used = [], []
    for fe in _frontends(repo_dir):
        if any(t == o or t.startswith(o + "/") for t in targets for o in fe["outs"]):
            cmd = _frontend_cmd(repo_dir, fe["dir"])
            if cmd:
                fes.append(cmd)
                used.append(fe["dir"])
    pre = []
    if fes:
        pre.append(_APT_NODE)
        pre.extend(fes)
    pre.extend(cmds)
    names = ", ".join(label)
    if used:
        note = (f"Fix #157: //go:embed hedefi eksik ({names}) → önce arayüz derlenecek ({', '.join(used)}; konteynerde "
                "apt ile Node kurulur); derleme başarısız olursa yer tutucu dosya konur ve arayüz eksik kalır, tam başarı değildir")
    else:
        note = (f"Fix #157: //go:embed hedefi eksik ({names}) ve repoda derlenecek arayüz yok → yer tutucu dosya "
                "konulacak; arayüz eksik, tam başarı değil")
    return {"docker_pre": "; ".join(pre), "docker_only": True, "note": note}
