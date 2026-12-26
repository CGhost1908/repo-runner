"""Fix #652: Windows'ta kabuksuz `spawn("pnpm")` yapan betik, konteynere gecmeden once yerelde calisir hale getirilir.

Kanit (openwaka/openwaka e7d2f80): `node scripts/with-root-env.mjs pnpm --filter @waka/web build` -> `Error: spawn pnpm ENOENT`.
Windows kabuksuz cagrida yalniz .exe arar, pnpm/npm/yarn ise .cmd'dir. Yerel kurulum (5 dk) bitmis oldugu halde kosu Linux
konteynerinde bastan kuruluyordu; 4c206d0'da 1085 paketi indirirken sure bitti, e7d2f80'de kurulumda bellekten durduruldu (137).
Cozum: `NODE_OPTIONS=--require` ile yuklenen kucuk bir dosya bu adlari `node <arac>.js` cagrisina cevirir. Kabuk kullanilmaz,
argumanlar aynen gecer, baska komuta ve depo dosyasina dokunulmaz. Kosu basina bir kez; yine duserse konteyner yolu surer.
Fix #856 (openwaka 0162659): sarmalayici `util.promisify.custom` ozelligini dusuruyordu; `promisify(execFile)` nesne yerine metin
dondurdu, eve derlemesi `JSON.parse(undefined)` ile dustu (`"undefined" is not valid JSON`).
"""
import os
import re
from pathlib import Path
from typing import Optional

RETRY_KEY = "spawn_shim_retry"
TAIL_LINES = 80
_SIGNATURE = re.compile(r"\bspawn(?:Sync)? (?:pnpm|npm|yarn|npx) ENOENT\b")
_SCRIPT = """'use strict';
// Repo Runner Fix #652: Windows'ta kabuksuz spawn('pnpm'|'yarn'|'npm'|'npx') -> node <arac>.js
if (process.platform === 'win32') {
  const cp = require('child_process'), fs = require('fs'), path = require('path'), util = require('util');
  const modules = path.join(path.dirname(process.execPath), 'node_modules');
  const tools = {
    pnpm: ['corepack', 'dist', 'pnpm.js'], yarn: ['corepack', 'dist', 'yarn.js'],
    npm: ['npm', 'bin', 'npm-cli.js'], npx: ['npm', 'bin', 'npx-cli.js'],
  };
  for (const name of ['spawn', 'spawnSync', 'execFile', 'execFileSync']) {
    const original = cp[name];
    const redirect = (file, args, ...rest) => {
      const list = Array.isArray(args) ? args : [];
      const options = Array.isArray(args) ? rest[0] : args;
      const tool = Object.hasOwn(tools, file) && !(options && options.shell) ? path.join(modules, ...tools[file]) : '';
      if (!tool || !fs.existsSync(tool)) return [file, args, ...rest];
      const tail = Array.isArray(args) || args === undefined || args === null ? rest : [args, ...rest];
      return [process.execPath, [tool, ...list], ...tail];
    };
    cp[name] = function (...given) { return original.apply(this, given.length ? redirect(...given) : given); };
    // Fix #856: promisify(execFile) {stdout, stderr} dondurur; bu ozellik tasinmazsa yalniz metin doner
    const promised = original[util.promisify.custom];
    if (promised) Object.defineProperty(cp[name], util.promisify.custom, { value: (...given) => promised(...redirect(...given)) });
  }
  require('module').syncBuiltinESMExports();
}
"""


def write_script(folder: Optional[Path] = None) -> Path:
    path = (folder or Path.home() / ".repo-runner" / "shims") / "spawn-shim.cjs"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_text(encoding="utf-8") != _SCRIPT:
        path.write_text(_SCRIPT, encoding="utf-8", newline="")
    return path


def plan_retry(run: dict, lines, svc: dict) -> Optional[dict]:
    """Ayni komutlu servis ya da None; donerse `run[RETRY_KEY]` ve NODE_OPTIONS (`run["retry_env"]`) yazilir."""
    from backend.services.named_env_retry import ENV_KEY
    cmd = str(svc.get("run_command") or "")
    if os.name != "nt" or run.get(RETRY_KEY) or not cmd or cmd.startswith("docker "):
        return None
    if not any(_SIGNATURE.search(str(x)) for x in list(lines or [])[-TAIL_LINES:]):
        return None
    try:
        script = write_script()
    except OSError:
        return None
    given = run.get(ENV_KEY) or {}
    before = given.get("NODE_OPTIONS") or os.environ.get("NODE_OPTIONS") or ""
    run[RETRY_KEY] = True
    run[ENV_KEY] = {**given, "NODE_OPTIONS": f'{before} --require "{script.as_posix()}"'.strip()}
    return {**svc, "install_command": None}
