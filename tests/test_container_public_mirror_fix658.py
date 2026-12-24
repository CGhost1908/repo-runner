"""Fix #658: #406'nin npm aynasi yeniden denemesi konteyner kurulumunda da calisir (Crossmint/crossmint-sdk 9bcc522)."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from backend.services.node_pm import containerize_node_service

NPMRC = "engine-strict=true\nregistry=https://libraries.cgr.dev/javascript/\n@crossmint:registry=https://registry.npmjs.org/\n"
# 9bcc522.log satir 559-561 (aynen)
LOG = """ ERR_PNPM_FETCH_401  GET https://libraries.cgr.dev/javascript-upstream/next/-/next-15.5.27.tgz: Unauthorized - 401

No authorization header was set for the request."""
PRIVATE = LOG.replace("https://libraries.cgr.dev/javascript-upstream/", "https://npm.sirket.example/")


def _script(root: Path, npmrc: str = NPMRC, install: str = "pnpm install") -> str:
    app = root / "apps" / "web"
    app.mkdir(parents=True, exist_ok=True)
    (root / ".npmrc").write_text(npmrc, encoding="utf-8")
    (app / "package.json").write_text('{"name": "web", "scripts": {"start": "node s.js"}}', encoding="utf-8")
    svc = {"port": 3005, "working_dir": "apps/web", "install_command": install, "run_command": "pnpm start"}
    return re.search(r'sh -c "(.*)"$', containerize_node_service(svc, root, 24)["run_command"]).group(1)


def _run(root: Path, log: str, retry_code: int = 0, install: str = "pnpm install") -> subprocess.CompletedProcess:
    """Uretilen kurulum parcasi gercek `sh` ile, sahte pnpm uzerinde calisir: `--registry` olmadan 401 yazar."""
    sh = shutil.which("sh")
    if not sh:
        pytest.skip("sh yok")
    part = re.search(r"rm -rf node_modules && (.*) && touch node_modules/\.rr_linux\)", _script(root, install=install)).group(1)
    (root / "out.txt").write_text(log + "\n", encoding="utf-8")
    code = (f"pnpm() {{ echo CALL $*; case $* in *--registry*) return {retry_code};; esac; cat out.txt; return 1; }}\n"
            f"{part.replace('/tmp/', './')} && echo STARTED")
    return subprocess.run([sh, "-c", code], capture_output=True, text=True, timeout=30, cwd=root)


@pytest.mark.parametrize("install", ["pnpm install", "pnpm install --frozen-lockfile"])
def test_mirror_401_is_retried_once_from_npm(tmp_path, install):
    done = _run(tmp_path, LOG, install=install)
    calls = [line for line in done.stdout.splitlines() if line.startswith("CALL")]
    assert done.returncode == 0 and "STARTED" in done.stdout and "WARN npm aynasi" in done.stdout
    assert calls == [install.replace("pnpm", "CALL"), "CALL install --no-lockfile --registry=https://registry.npmjs.org/"]


@pytest.mark.parametrize(("log", "code", "count"), [
    (PRIVATE, 0, 1), (PRIVATE + "\n" + LOG, 0, 1), ("ERR_PNPM_NO_MATCHING_VERSION", 0, 1), (LOG, 1, 2),
], ids=["ozel-depo", "once-ozel-depo", "baska-hata", "ikinci-kez-duserse"])
def test_other_failures_stay_failures(tmp_path, log, code, count):
    done = _run(tmp_path, log, code)
    assert done.returncode != 0 and "STARTED" not in done.stdout and done.stdout.count("CALL") == count


def test_script_has_no_quotes_and_other_repos_are_unchanged(tmp_path):
    script = _script(tmp_path)
    assert "--no-lockfile" in script and "$" not in script and '"' not in script and "'" not in script
    assert "--no-lockfile" not in _script(tmp_path, npmrc="registry=https://registry.npmjs.org/\n")
