"""Fix #856: #652 yonlendirmesi promisify(execFile) sonucunu bozmamali (openwaka/openwaka 0162659)."""
import json
import os
import shutil
import subprocess

import pytest

from backend.services import spawn_shim_retry

pytestmark = pytest.mark.skipif(os.name != "nt" or not shutil.which("node"), reason="Windows + node")
_CODE = """
import {execFile, execFileSync} from 'node:child_process'; import {promisify} from 'node:util';
const run = promisify(execFile);
const plain = await run(process.execPath, ['-p', '1+1']);
const tool = await run('npm', ['--version']);
let failed; try { await run(process.execPath, ['-e', 'console.log("x");process.exit(3)']) } catch (e) { failed = [e.code, e.stdout.trim()] }
const callback = await new Promise(r => execFile(process.execPath, ['-p', '7'], (e, out) => r(out.trim())));
console.log(JSON.stringify([plain.stdout.trim(), plain.stderr, /^\\d+\\./.test(tool.stdout), failed, callback,
  execFileSync(process.execPath, ['-p', '5']).toString().trim()]));
"""


def test_promisified_exec_file_keeps_its_result_shape(tmp_path):
    shim = spawn_shim_retry.write_script(tmp_path)
    (tmp_path / "a.mjs").write_text(_CODE, encoding="utf-8")
    out = subprocess.run(["node", "--require", str(shim), str(tmp_path / "a.mjs")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == ["2", "", True, [3, "x"], "7", "5"]
