"""Fix #327: yapilandirma dosyasinin ice aktardigi, .gitignore'daki uretilmis JSON dosyasi, betigi baslatmadan once calisir.

Neden: uretilmis veri dosyasi (`fixtures/register.json`) surume girmez; kurulum da uretmez. `nuxt.config.js` ilk satirlarda
`import register from './fixtures/register.json'` yapar ve dev sunucusu `Error: Cannot find module './fixtures/register.json'`
ile daha yapilandirma okunurken duser (OpenLightingProject/open-fixture-library, log satir 120; kaynak: `nuxt.config.js:3`,
`.gitignore:19`, `package.json` `build:register` = `node cli/build-register.js`). #218 yalniz cikti DIZINI isaretleyen
`--outDir` bayrakli betikleri kapsar; burada hedef tek bir dosya ve betik onu adiyla uretir.

Kural yalniz kesin sinyalde calisir; belirsizlikte komut ayni kalir:
  * paket kokunde bir arac yapilandirmasi (nuxt/next/vite/svelte/astro/vue/webpack) goreli bir `.json` yolunu ice aktariyor;
  * o dosya diskte yok, ust dizini var ve .gitignore onu (ya da ust yolunu) disliyor (ilgili olumsuzlama satiri yok);
  * adi `build|generate|gen|make|create|update` ile baslayip dosyanin govde adini (`register`) iceren TEK betik var ve govdesi
    yalniz tek basit yerel dosya calistiriyor (`node|tsx|ts-node|bun <yol>.js|mjs|cjs|ts`, dosya diskte var; zincir/boru yok);
  * yasam dongusu betikleri ve calistirilan betik o betigi zaten cagirmiyor.
Komut `(<pm> run <betik> || echo WARNING...) && <komut>`: uretim basarisiz olsa da baslatma denenir (eskisinden kotu degil).
Yalniz komut dizesi uretilir; dosya sistemine yazilmaz, sistem programi kurulmaz.
"""
import re
from pathlib import Path
from typing import Optional

from backend.services.node_codegen import _BAD_CHARS, _gitignored, _read, _scripts

_CONFIG_STEMS = ("nuxt.config", "next.config", "vite.config", "svelte.config", "astro.config", "vue.config", "webpack.config")
_CONFIG_EXT = (".js", ".mjs", ".cjs", ".ts", ".mts")
_JSON_IMPORT = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)['"](\.{1,2}/[\w@./-]+\.json)['"]""")
_VERBS = {"build", "generate", "gen", "make", "create", "update"}
_LOCAL_RUN = re.compile(r"^(?:node|tsx|ts-node|bun)(?:\s+-{1,2}[\w-]+)*\s+((?:\./)?[\w][\w./-]*\.(?:js|mjs|cjs|ts))(?:\s+[\w./=-]+)*$")
_LIFECYCLE = ("preinstall", "install", "postinstall", "prepare", "predev", "prestart", "prebuild")
_PM_OK = ("npm", "yarn", "pnpm")


def _missing_ignored_json(pkg_dir: Path) -> list[str]:
    """Yapilandirmanin ice aktardigi, diskte olmayan, ust dizini olan ve .gitignore'lu `.json` yollari (paket köküne göre)."""
    root = pkg_dir.resolve()
    text = _read(pkg_dir / ".gitignore")
    out: list[str] = []
    if not text:
        return out
    for stem in _CONFIG_STEMS:
        for ext in _CONFIG_EXT:
            cfg = pkg_dir / f"{stem}{ext}"
            if not cfg.is_file():
                continue
            for raw in _JSON_IMPORT.findall(_read(cfg)):
                target = (pkg_dir / raw).resolve()
                try:
                    rel = target.relative_to(root).as_posix()
                except ValueError:
                    continue
                if "node_modules" in rel.split("/") or target.exists() or not target.parent.is_dir() or rel in out:
                    continue
                if _gitignored(rel, text):
                    out.append(rel)
    return out


def _generator_candidates(pkg_dir: Path, scripts: dict, rel: str) -> list[str]:
    """Adi dosya govde adini iceren ve tek basit yerel dosya calistiran betikler."""
    base = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    out = []
    for name, body in scripts.items():
        if not isinstance(name, str) or not isinstance(body, str) or not re.fullmatch(r"[\w:.-]+", name):
            continue
        tokens = [t for t in re.split(r"[:_.-]", name.lower()) if t]
        if len(tokens) < 2 or tokens[0] not in _VERBS or base not in tokens[1:]:
            continue
        body = body.strip()
        if _BAD_CHARS.search(body):
            continue
        m = _LOCAL_RUN.match(body)
        if not m or not (pkg_dir / m.group(1)).is_file():
            continue
        out.append(name)
    return out


def generated_json_script(pkg_dir: Path) -> Optional[str]:
    """Eksik uretilmis JSON'u yazan tek betigin adi; belirsizse None."""
    scripts = _scripts(pkg_dir)
    if not scripts:
        return None
    found = {s for rel in _missing_ignored_json(pkg_dir) for s in _generator_candidates(pkg_dir, scripts, rel)}
    return next(iter(found)) if len(found) == 1 else None


def with_generated_json_script(pkg_path: Path, pm: str, run_cmd: Optional[str]) -> Optional[str]:
    """Fix #327: uretilmemis .gitignore'lu JSON icin uretici betigi komutun basina ekler; belirsizse ayni kalir."""
    from backend.services.detector_node import _ENV_PREFIX_RE, _PM_RUN_RE
    if not run_cmd or pm not in _PM_OK:
        return run_cmd
    pkg_dir = pkg_path.parent
    name = generated_json_script(pkg_dir)
    if name is None or name in run_cmd.replace("&&", " ").split():
        return run_cmd
    scripts = _scripts(pkg_dir)
    env = _ENV_PREFIX_RE.match(run_cmd)
    rest = run_cmd[env.end():] if env else run_cmd
    m = _PM_RUN_RE.match(rest)
    own = re.compile(rf"(?<![\w:-]){re.escape(name)}(?![\w:-])")
    for k in (*_LIFECYCLE, *([f"pre{m.group(1)}", m.group(1)] if m else [])):
        body = scripts.get(k)
        if isinstance(body, str) and k != name and own.search(body):
            return run_cmd
    gen = f"({pm} run {name} || echo WARNING: generator script {name} failed)"
    return f"{gen} && {env.group(0) if env else ''}{rest}"
