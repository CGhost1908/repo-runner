"""Fix #798: deponun kendi `node <kosucu>` dev betigine `--host` eklenmez (mx-space/core: `unknown option '--host'`)."""
import json

from backend.services import node_pm


def _svc(run="pnpm run dev --port 8308", wd="."):
    return {"framework": "node", "install_command": "pnpm install", "run_command": run, "port": 8308, "working_dir": wd}


def _repo(tmp_path, root_dev, core_dev, runner_text):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"dev": root_dev}}), encoding="utf-8")
    core = tmp_path / "apps" / "core"
    (core / "scripts").mkdir(parents=True)
    (core / "package.json").write_text(json.dumps({"scripts": {"dev": core_dev}}), encoding="utf-8")
    (core / "scripts" / "dev-runner.mjs").write_text(runner_text, encoding="utf-8")
    return tmp_path


def _cmd(repo, svc):
    return node_pm.containerize_node_service(svc, repo, 26)["run_command"]


def test_local_runner_without_host_gets_no_host_flag(tmp_path):
    repo = _repo(tmp_path, 'pnpm -C "apps/core" run dev',
                 "cross-env NODE_ENV=development node scripts/dev-runner.mjs", "const a = process.argv.slice(2)\n")
    assert "--host" not in _cmd(repo, _svc())
    assert "--host" not in _cmd(repo, _svc('pnpm -C "apps/core" run dev --port 8308'))
    assert "run dev --port 8308" in _cmd(repo, _svc())


def test_runner_that_knows_host_still_gets_the_flag(tmp_path):
    repo = _repo(tmp_path, 'pnpm -C "apps/core" run dev',
                 "node scripts/dev-runner.mjs", "const host = process.argv.includes('--host')\n")
    assert "--host 0.0.0.0" in _cmd(repo, _svc())


def test_known_dev_server_and_missing_runner_keep_the_flag(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts":{"dev":"vite"}}', encoding="utf-8")
    assert "--host 0.0.0.0" in _cmd(tmp_path, _svc("npm run dev"))
    (tmp_path / "package.json").write_text('{"scripts":{"dev":"node scripts/missing.mjs"}}', encoding="utf-8")
    assert "--host 0.0.0.0" in _cmd(tmp_path, _svc("npm run dev"))


def test_traversal_and_loops_are_not_followed(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts":{"dev":"node ../x.mjs"}}', encoding="utf-8")
    assert not node_pm.host_flag_unsupported("npm run dev", tmp_path)
    (tmp_path / "package.json").write_text('{"scripts":{"dev":"npm run dev"}}', encoding="utf-8")
    assert not node_pm.host_flag_unsupported("npm run dev", tmp_path)
