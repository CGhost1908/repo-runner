"""Fix #872: `start` = `node <main>` ve main kaynagi sunucu acmiyorsa paket kitaplik (kapsam disi); sunuculu Express uygulamasi korunur."""
import json

import pytest

from backend.services.detector import StackDetector

LIB_SRC = {
    "src/index.ts": "export { logger } from './adapters/express';\n",
    "src/adapters/express.ts": "/**\n * app.use(logger());\n * app.listen(3000);\n */\nimport express from 'express';\n"
                               "export const logger = () => express.Router();\n",
}


def _analyze(tmp_path, pkg, files):
    (tmp_path / "package.json").write_text(json.dumps(pkg), encoding="utf-8")
    for rel, text in files.items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return StackDetector().analyze(tmp_path, port=8302)


def _pkg(**extra):
    return {"name": "x", "main": "dist/index.js", "exports": {".": "./dist/index.js"}, "dependencies": {"express": "^4"},
            "scripts": {"build": "tsc", "start": "node dist/index.js"}, **extra}


def test_library_start_that_opens_no_server_is_out_of_scope(tmp_path):
    info = _analyze(tmp_path, _pkg(), LIB_SRC)
    assert info.framework == "library" and info.run_command is None
    assert any("Fix #872" in n and "src/index.ts" in n for n in info.detected_files)


def test_comment_only_listen_does_not_count_as_server(tmp_path):
    files = {"src/index.ts": "// app.listen(3000) goes in your own app\nexport const x = 1;\n"}
    assert _analyze(tmp_path, _pkg(), files).framework == "library"


@pytest.mark.parametrize("server", [
    "import express from 'express';\nconst app = express();\napp.listen(3000);\n",
    "import http from 'http';\nhttp.createServer((q, r) => r.end()).listen(3000);\n",
])
def test_express_app_with_main_that_listens_keeps_running(tmp_path, server):
    info = _analyze(tmp_path, _pkg(), {"src/index.ts": server})
    assert info.framework == "node" and "npm" in (info.run_command or "")


def test_listen_in_imported_module_keeps_running(tmp_path):
    files = {"src/index.ts": "import './boot';\n", "src/boot.ts": "import e from 'express';\ne().listen(3000);\n"}
    assert _analyze(tmp_path, _pkg(), files).framework == "node"


def test_built_main_that_listens_keeps_running(tmp_path):
    files = {"dist/index.js": "require('express')().listen(3000);\n"}
    assert _analyze(tmp_path, _pkg(), files).framework == "node"


@pytest.mark.parametrize("change", [
    {"scripts": {"build": "tsc", "start": "node dist/other.js"}},
    {"scripts": {"build": "tsc", "start": "node dist/index.js", "dev": "ts-node src/index.ts"}},
    {"exports": None},
])
def test_no_signal_changes_nothing(tmp_path, change):
    pkg = {**_pkg(), **change}
    pkg = {k: v for k, v in pkg.items() if v is not None}
    assert _analyze(tmp_path, pkg, LIB_SRC).framework == "node"


def test_missing_entry_source_is_not_decided(tmp_path):
    assert _analyze(tmp_path, _pkg(), {"README.md": "x"}).framework == "node"
